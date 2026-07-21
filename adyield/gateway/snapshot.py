"""Assembling the dashboard snapshot.

Pure assembly: takes the raw responses from each upstream service and folds
them into the single shape the dashboard renders. Kept separate from the
service so the shaping logic is testable without any HTTP.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# Rolling history kept for the fill-rate / revenue trend charts.
MAX_HISTORY_POINTS = 120


def build_snapshot(
    *,
    inventory: dict[str, Any],
    utilization: list[dict],
    segments: list[dict],
    packages: list[dict],
    revenue: dict[str, Any],
    decisions: list[dict],
    optimizer_stats: dict[str, Any],
    events: dict[str, int],
    history: list[dict],
    generated_at: datetime,
) -> dict[str, Any]:
    total = inventory.get("total_impressions", 0) or 0
    sold = inventory.get("sold_impressions", 0) or 0

    return {
        "generated_at": generated_at.isoformat(),
        "inventory": {
            "slot_count": inventory.get("slot_count", 0),
            "total_impressions": total,
            "sold_impressions": sold,
            "fill_rate": round(sold / total, 4) if total else 0.0,
            "guaranteed_capacity": inventory.get("guaranteed_capacity", 0),
            "programmatic_capacity": inventory.get("programmatic_capacity", 0),
            "sold_guaranteed": inventory.get("sold_guaranteed", 0),
            "sold_programmatic": inventory.get("sold_programmatic", 0),
        },
        "revenue": {
            "guaranteed": revenue.get("revenue_guaranteed", 0.0),
            "programmatic": revenue.get("revenue_programmatic", 0.0),
            "total": revenue.get("revenue_total", 0.0),
            "orders_confirmed": revenue.get("orders_confirmed", 0),
            "orders_rejected": revenue.get("orders_rejected", 0),
            "impressions_booked": revenue.get("impressions_booked", 0),
        },
        "heatmap": build_heatmap(utilization),
        "segments": segments,
        "packages": packages,
        "decisions": decisions,
        "optimizer": optimizer_stats,
        "events": events,
        "history": history[-MAX_HISTORY_POINTS:],
    }


def build_heatmap(utilization: list[dict]) -> dict[str, Any]:
    """Turn flat (show, date) cells into the axes plus a lookup the grid needs."""
    shows = sorted({cell["show_id"] for cell in utilization})
    dates = sorted({cell["date"] for cell in utilization})
    return {
        "shows": shows,
        "dates": dates,
        "cells": utilization,
    }


def history_point(
    generated_at: datetime, inventory: dict[str, Any], revenue: dict[str, Any]
) -> dict[str, Any]:
    total = inventory.get("total_impressions", 0) or 0
    sold = inventory.get("sold_impressions", 0) or 0
    return {
        "t": generated_at.isoformat(),
        "fill_rate": round(sold / total, 4) if total else 0.0,
        "revenue_guaranteed": revenue.get("revenue_guaranteed", 0.0),
        "revenue_programmatic": revenue.get("revenue_programmatic", 0.0),
    }


def append_history(history: list[dict], point: dict[str, Any]) -> list[dict]:
    history.append(point)
    if len(history) > MAX_HISTORY_POINTS:
        del history[: len(history) - MAX_HISTORY_POINTS]
    return history
