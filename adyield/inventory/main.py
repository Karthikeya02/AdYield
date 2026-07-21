"""Inventory Service — owns the ad slot catalogue and its availability.

This is the only writer of slot records. Booking reserves synchronously
(strong consistency, no oversell) and *then* publishes booking.created for
downstream consumers; see README for why the decrement is not itself driven
off the event stream.
"""

from datetime import datetime

from fastapi import HTTPException, Query

from adyield.common import bus, config
from adyield.common.models import AdSlot, AdSlotCreate, ReserveRequest
from adyield.common.service import create_app
from adyield.inventory import repository as repo

app = create_app("inventory")


@app.post("/slots", response_model=AdSlot, status_code=201, tags=["slots"])
def create_slot(payload: AdSlotCreate) -> AdSlot:
    slot = repo.create_slot(payload)
    bus.publish(
        config.TOPIC_INVENTORY_UPDATED,
        key=slot.slot_id,
        value={"event": "slot.created", **repo.availability(slot)},
    )
    return slot


@app.get("/slots", response_model=list[AdSlot], tags=["slots"])
def list_slots(
    show_id: str | None = None,
    device_type: str | None = None,
    region: str | None = None,
    content_category: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    # Kept in step with Pricing's /pricing/quotes cap: that endpoint fans out to
    # this one, so a lower cap here turns a large batch quote into a 500.
    limit: int | None = Query(default=None, ge=1, le=5000),
) -> list[AdSlot]:
    return repo.list_slots(
        show_id=show_id,
        device_type=device_type,
        region=region,
        content_category=content_category,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )


@app.get("/slots/{slot_id}", response_model=AdSlot, tags=["slots"])
def get_slot(slot_id: str) -> AdSlot:
    try:
        return repo.get_slot(slot_id)
    except repo.SlotNotFound:
        raise HTTPException(404, f"slot {slot_id} not found") from None


@app.get("/slots/{slot_id}/availability", tags=["slots"])
def availability(slot_id: str) -> dict:
    try:
        return repo.availability(repo.get_slot(slot_id))
    except repo.SlotNotFound:
        raise HTTPException(404, f"slot {slot_id} not found") from None


@app.patch("/slots/{slot_id}/reserve", response_model=AdSlot, tags=["slots"])
def reserve(slot_id: str, payload: ReserveRequest) -> AdSlot:
    try:
        slot = repo.reserve(slot_id, payload.impressions, payload.inventory_type)
    except repo.SlotNotFound:
        raise HTTPException(404, f"slot {slot_id} not found") from None
    except repo.OversoldError as exc:
        raise HTTPException(409, str(exc)) from None

    bus.publish(
        config.TOPIC_INVENTORY_UPDATED,
        key=slot_id,
        value={
            "event": "slot.reserved",
            "order_id": payload.order_id,
            "impressions": payload.impressions,
            "inventory_type": payload.inventory_type,
            **repo.availability(slot),
        },
    )
    return slot


@app.patch("/slots/{slot_id}/release", response_model=AdSlot, tags=["slots"])
def release(slot_id: str, payload: ReserveRequest) -> AdSlot:
    """Compensating action for a booking that failed after a partial reserve."""
    try:
        slot = repo.release(slot_id, payload.impressions, payload.inventory_type)
    except repo.SlotNotFound:
        raise HTTPException(404, f"slot {slot_id} not found") from None

    bus.publish(
        config.TOPIC_INVENTORY_UPDATED,
        key=slot_id,
        value={
            "event": "slot.released",
            "order_id": payload.order_id,
            "impressions": payload.impressions,
            **repo.availability(slot),
        },
    )
    return slot


@app.patch("/slots/{slot_id}/allocation", response_model=AdSlot, tags=["yield"])
def set_allocation(slot_id: str, guaranteed_impressions: int = Query(ge=0)) -> AdSlot:
    """Move the guaranteed/programmatic boundary. Called by the Yield Optimizer."""
    try:
        slot = repo.set_allocation(slot_id, guaranteed_impressions)
    except repo.SlotNotFound:
        raise HTTPException(404, f"slot {slot_id} not found") from None
    return slot


@app.get("/inventory/summary", tags=["ops"])
def summary() -> dict:
    """Fill rate and capacity split, aggregated by segment."""
    slots = repo.list_slots()
    by_segment: dict[str, dict] = {}
    for slot in slots:
        entry = by_segment.setdefault(
            slot.segment,
            {
                "segment": slot.segment,
                "slots": 0,
                "total_impressions": 0,
                "sold_guaranteed": 0,
                "sold_programmatic": 0,
                "guaranteed_capacity": 0,
                "programmatic_capacity": 0,
            },
        )
        entry["slots"] += 1
        entry["total_impressions"] += slot.total_impressions
        entry["sold_guaranteed"] += slot.impressions_sold_guaranteed
        entry["sold_programmatic"] += slot.impressions_sold_programmatic
        entry["guaranteed_capacity"] += slot.impressions_reserved_guaranteed
        entry["programmatic_capacity"] += slot.impressions_available_programmatic

    for entry in by_segment.values():
        total = entry["total_impressions"]
        sold = entry["sold_guaranteed"] + entry["sold_programmatic"]
        entry["fill_rate"] = round(sold / total, 4) if total else 0.0

    return {
        "slot_count": len(slots),
        "total_impressions": sum(s.total_impressions for s in slots),
        "sold_impressions": sum(s.sold_total for s in slots),
        "guaranteed_capacity": sum(s.impressions_reserved_guaranteed for s in slots),
        "programmatic_capacity": sum(s.impressions_available_programmatic for s in slots),
        "sold_guaranteed": sum(s.impressions_sold_guaranteed for s in slots),
        "sold_programmatic": sum(s.impressions_sold_programmatic for s in slots),
        "segments": sorted(by_segment.values(), key=lambda e: e["segment"]),
    }


@app.get("/inventory/utilization", tags=["ops"])
def utilization() -> list[dict]:
    """Fill rate per show per air date — the dashboard's heatmap grid.

    Aggregated here rather than in the browser: a two-week schedule is a few
    thousand slots, and shipping all of them to a client that only renders a
    grid of averages would be wasteful.
    """
    cells: dict[tuple[str, str], dict] = {}

    for slot in repo.list_slots():
        key = (slot.show_id, slot.air_date.date().isoformat())
        cell = cells.setdefault(
            key,
            {
                "show_id": slot.show_id,
                "date": key[1],
                "slots": 0,
                "total_impressions": 0,
                "sold_impressions": 0,
                "sold_guaranteed": 0,
                "sold_programmatic": 0,
            },
        )
        cell["slots"] += 1
        cell["total_impressions"] += slot.total_impressions
        cell["sold_impressions"] += slot.sold_total
        cell["sold_guaranteed"] += slot.impressions_sold_guaranteed
        cell["sold_programmatic"] += slot.impressions_sold_programmatic

    for cell in cells.values():
        total = cell["total_impressions"]
        cell["fill_rate"] = round(cell["sold_impressions"] / total, 4) if total else 0.0

    return sorted(cells.values(), key=lambda c: (c["date"], c["show_id"]))
