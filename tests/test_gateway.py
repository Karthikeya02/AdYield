from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from adyield.gateway import snapshot as shape

NOW = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)

INVENTORY = {
    "slot_count": 12,
    "total_impressions": 10_000,
    "sold_impressions": 2_500,
    "guaranteed_capacity": 6_000,
    "programmatic_capacity": 4_000,
    "sold_guaranteed": 1_500,
    "sold_programmatic": 1_000,
}

REVENUE = {
    "revenue_guaranteed": 300.0,
    "revenue_programmatic": 120.0,
    "revenue_total": 420.0,
    "orders_confirmed": 7,
    "orders_rejected": 2,
    "impressions_booked": 2_500,
}

UTILIZATION = [
    {"show_id": "show-a", "date": "2026-09-01", "total_impressions": 100, "sold_impressions": 50},
    {"show_id": "show-b", "date": "2026-09-01", "total_impressions": 100, "sold_impressions": 10},
    {"show_id": "show-a", "date": "2026-09-02", "total_impressions": 100, "sold_impressions": 0},
]


def build(**overrides):
    payload = dict(
        inventory=INVENTORY,
        utilization=UTILIZATION,
        segments=[],
        packages=[],
        revenue=REVENUE,
        decisions=[],
        optimizer_stats={"sweeps": 3},
        events={"booking.created": 5},
        history=[],
        generated_at=NOW,
    )
    payload.update(overrides)
    return shape.build_snapshot(**payload)


# --- snapshot shape ---------------------------------------------------------


def test_snapshot_computes_overall_fill_rate():
    snap = build()

    assert snap["inventory"]["fill_rate"] == pytest.approx(0.25)
    assert snap["inventory"]["slot_count"] == 12


def test_snapshot_carries_the_revenue_split():
    snap = build()

    assert snap["revenue"]["guaranteed"] == 300.0
    assert snap["revenue"]["programmatic"] == 120.0
    assert snap["revenue"]["total"] == 420.0


def test_empty_inventory_does_not_divide_by_zero():
    snap = build(inventory={})

    assert snap["inventory"]["fill_rate"] == 0.0
    assert snap["inventory"]["total_impressions"] == 0


def test_missing_upstream_data_still_produces_a_valid_snapshot():
    snap = build(inventory={}, revenue={}, utilization=[], segments=[], packages=[])

    for key in ("inventory", "revenue", "heatmap", "segments", "packages", "history"):
        assert key in snap
    assert snap["heatmap"]["shows"] == []


def test_generated_at_is_reported():
    assert build()["generated_at"] == NOW.isoformat()


# --- heatmap ----------------------------------------------------------------


def test_heatmap_axes_are_sorted_and_deduplicated():
    heatmap = shape.build_heatmap(UTILIZATION)

    assert heatmap["shows"] == ["show-a", "show-b"]
    assert heatmap["dates"] == ["2026-09-01", "2026-09-02"]
    assert len(heatmap["cells"]) == 3


def test_empty_utilization_yields_empty_axes():
    heatmap = shape.build_heatmap([])

    assert heatmap == {"shows": [], "dates": [], "cells": []}


# --- history ----------------------------------------------------------------


def test_history_point_captures_fill_rate_and_revenue():
    point = shape.history_point(NOW, INVENTORY, REVENUE)

    assert point["fill_rate"] == pytest.approx(0.25)
    assert point["revenue_guaranteed"] == 300.0
    assert point["t"] == NOW.isoformat()


def test_history_is_capped_to_the_retention_window():
    history: list[dict] = []

    for _ in range(shape.MAX_HISTORY_POINTS + 40):
        shape.append_history(history, shape.history_point(NOW, INVENTORY, REVENUE))

    assert len(history) == shape.MAX_HISTORY_POINTS


def test_snapshot_only_emits_the_retained_history_tail():
    history = [{"t": str(i)} for i in range(shape.MAX_HISTORY_POINTS + 10)]

    snap = build(history=history)

    assert len(snap["history"]) == shape.MAX_HISTORY_POINTS
    assert snap["history"][-1]["t"] == str(shape.MAX_HISTORY_POINTS + 9)


# --- live gateway -----------------------------------------------------------


@pytest.fixture
def gateway(monkeypatch):
    """The gateway app with infrastructure and upstream fan-out stubbed out."""
    from adyield.common import bus, db
    from adyield.gateway import main

    monkeypatch.setattr(db, "ensure_tables", lambda: None)
    monkeypatch.setattr(bus, "ensure_topics", lambda *a, **k: None)
    monkeypatch.setattr(bus, "start_consumer", lambda *a, **k: None)
    monkeypatch.setattr(main, "_collect", lambda: build())
    main._state["snapshot"] = build()
    return main


def test_snapshot_endpoint_serves_the_first_paint(gateway):
    with TestClient(gateway.app) as client:
        response = client.get("/api/snapshot")

    assert response.status_code == 200
    assert response.json()["revenue"]["total"] == 420.0


def test_websocket_pushes_a_snapshot_on_connect(gateway):
    with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
        payload = ws.receive_json()

    assert payload["inventory"]["fill_rate"] == pytest.approx(0.25)
    assert payload["heatmap"]["shows"] == ["show-a", "show-b"]


def test_disconnected_clients_are_forgotten(gateway):
    with TestClient(gateway.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
        # Connection closed on exit; the registry must not leak the socket.
        assert client.get("/api/clients").json()["connected"] == 0


def test_kafka_events_increment_the_live_counters(gateway):
    gateway._events.clear()

    gateway._handle_event("booking.created", {})
    gateway._handle_event("booking.created", {})
    gateway._handle_event("inventory.updated", {})

    assert gateway._events["booking.created"] == 2
    assert gateway._events["inventory.updated"] == 1
    assert gateway._events["total"] == 3


def test_upstream_failure_falls_back_instead_of_raising(gateway):
    def explode():
        raise RuntimeError("inventory is down")

    assert gateway._safe(explode, {"fallback": True}) == {"fallback": True}
