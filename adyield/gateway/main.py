"""Gateway — a backend-for-frontend for the dashboard.

The dashboard needs one coherent cross-service picture. Assembling it in the
browser would mean five origins, five polling loops, and a view that tears when
one service is slow. Instead this service fans out once per refresh, folds the
results into a single snapshot, and pushes it to every connected client.

Kafka is consumed here purely for the live event counters — the "something is
happening right now" signal that polling alone cannot convey.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from adyield.common import bus, config
from adyield.common.clients import (
    BookingClient,
    InventoryClient,
    OptimizerClient,
    PackagingClient,
    PricingClient,
)
from adyield.common.service import create_app
from adyield.gateway import snapshot as shape

log = logging.getLogger(__name__)

REFRESH_SECONDS = 3.0

inventory = InventoryClient()
pricing = PricingClient()
packaging = PackagingClient()
booking = BookingClient()
optimizer = OptimizerClient()

_events: Counter[str] = Counter()
_events_lock = threading.Lock()

_state: dict[str, Any] = {"snapshot": None}
_history: list[dict] = []
_clients: set[WebSocket] = set()
_clients_lock = asyncio.Lock()


def _safe(fn, default):
    """Upstream failures degrade one panel, they do not blank the dashboard."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        log.warning("upstream call failed (%s), using fallback", exc)
        return default


def _collect() -> dict[str, Any]:
    """Fan out to every service. Blocking; called from a worker thread."""
    now = datetime.now(UTC)

    inventory_summary = _safe(inventory.summary, {})
    utilization = _safe(inventory.utilization, [])
    segments = _safe(pricing.segments, [])
    packages = _safe(_package_performance, [])
    revenue = _safe(booking.revenue, {})
    decisions = _safe(optimizer.decisions, [])
    optimizer_stats = _safe(optimizer.stats, {})

    shape.append_history(_history, shape.history_point(now, inventory_summary, revenue))

    with _events_lock:
        events = dict(_events)

    return shape.build_snapshot(
        inventory=inventory_summary,
        utilization=utilization,
        segments=segments,
        packages=packages,
        revenue=revenue,
        decisions=decisions,
        optimizer_stats=optimizer_stats,
        events=events,
        history=_history,
        generated_at=now,
    )


def _package_performance() -> list[dict]:
    """Packages plus their live sell-through."""
    rows = []
    for package in packaging.list()[:25]:
        try:
            rows.append(packaging.availability(package["package_id"]))
        except Exception:  # noqa: BLE001 - a stale package must not break the list
            rows.append(
                {
                    "package_id": package["package_id"],
                    "name": package["name"],
                    "inventory_type": package["inventory_type"],
                    "packaged_impressions": package["total_impressions"],
                    "sellable_impressions": 0,
                    "sold_through": 0.0,
                    "blended_cpm": package["blended_cpm"],
                    "bundled_price": package["bundled_price"],
                }
            )
    return rows


def _handle_event(topic: str, _event: dict) -> None:
    with _events_lock:
        _events[topic] += 1
        _events["total"] += 1


async def _broadcast(payload: dict[str, Any]) -> None:
    async with _clients_lock:
        targets = list(_clients)

    dead: list[WebSocket] = []
    for client in targets:
        try:
            await client.send_json(payload)
        except Exception:  # noqa: BLE001 - client vanished mid-send
            dead.append(client)

    if dead:
        async with _clients_lock:
            for client in dead:
                _clients.discard(client)


async def _refresh_loop() -> None:
    while True:
        try:
            # _collect blocks on HTTP; keep it off the event loop.
            payload = await asyncio.to_thread(_collect)
            _state["snapshot"] = payload
            await _broadcast(payload)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the loop must outlive any single failure
            log.exception("refresh failed")
        await asyncio.sleep(REFRESH_SECONDS)


def _startup() -> None:
    bus.start_consumer(config.ALL_TOPICS, group_id="gateway-events", handler=_handle_event)


app = create_app("gateway", on_startup=_startup, background=_refresh_loop)


@app.get("/api/snapshot", tags=["dashboard"])
async def get_snapshot() -> dict[str, Any]:
    """Current snapshot. Serves the dashboard's first paint before the socket opens."""
    if _state["snapshot"] is None:
        _state["snapshot"] = await asyncio.to_thread(_collect)
    return _state["snapshot"]


@app.websocket("/ws")
async def stream(websocket: WebSocket) -> None:
    await websocket.accept()
    async with _clients_lock:
        _clients.add(websocket)

    try:
        # Send the latest immediately so a new client is not blank until the
        # next refresh tick.
        if _state["snapshot"] is not None:
            await websocket.send_json(_state["snapshot"])
        while True:
            # No client-to-server protocol; this parks until disconnect.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.debug("websocket closed unexpectedly", exc_info=True)
    finally:
        async with _clients_lock:
            _clients.discard(websocket)


@app.get("/api/clients", tags=["ops"])
async def connected_clients() -> dict[str, int]:
    async with _clients_lock:
        return {"connected": len(_clients)}
