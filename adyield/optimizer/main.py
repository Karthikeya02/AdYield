"""Yield Optimizer — continuously rebalances guaranteed vs programmatic.

Runs two triggers against the same policy:

* a **periodic sweep** over the whole catalogue, so slots drifting toward air
  get re-evaluated even in a quiet market;
* **event reaction** to booking.created / inventory.updated, so a burst of
  demand repriced the allocation immediately rather than up to a sweep later.

Writes go through the Inventory Service rather than straight to DynamoDB —
Inventory owns the invariant that the boundary can never cut below what is
already sold.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime

from adyield.common import bus, config
from adyield.common.clients import InventoryClient, PricingClient
from adyield.common.models import AdSlot, Allocation, Quote
from adyield.common.service import create_app
from adyield.optimizer import policy

log = logging.getLogger(__name__)
inventory = InventoryClient()
pricing = PricingClient()

# Last decision per slot, for the dashboard and for /optimizer/decisions.
_decisions: dict[str, dict] = {}
_decisions_lock = threading.Lock()
_stats = {"sweeps": 0, "moves_applied": 0, "impressions_shifted": 0}


def _hours_to_air(slot: AdSlot) -> float:
    air = slot.air_date
    if air.tzinfo is None:
        air = air.replace(tzinfo=UTC)
    return max(0.0, (air - datetime.now(UTC)).total_seconds() / 3600)


def _open_slot_counts(slots: list[AdSlot]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for slot in slots:
        if slot.guaranteed_remaining + slot.programmatic_remaining > 0:
            counts[slot.segment] += 1
    return counts


def evaluate(
    slot: AdSlot, open_slots: int, quote: Quote, impressions_per_hour: float
) -> Allocation:
    """Run the policy for one slot against prices the caller already fetched."""
    return policy.optimize_slot(
        slot,
        guaranteed_cpm=quote.guaranteed_cpm,
        programmatic_cpm=quote.programmatic_cpm,
        segment_impressions_per_hour=impressions_per_hour,
        hours_to_air=_hours_to_air(slot),
        open_slots_in_segment=open_slots,
    )


def evaluate_one(slot: AdSlot, open_slots: int) -> Allocation | None:
    """Fetch this slot's price and demand, then evaluate. None if unpriceable."""
    try:
        quote = Quote(**pricing.quote(slot.slot_id))
        demand = pricing.demand(slot.segment)
    except Exception as exc:  # noqa: BLE001 - pricing may be restarting
        log.warning("skipping %s, pricing unavailable: %s", slot.slot_id, exc)
        return None

    return evaluate(slot, open_slots, quote, demand.get("impressions_per_hour", 0.0))


def apply(allocation: Allocation) -> bool:
    if allocation.delta == 0:
        _record(allocation, applied=False)
        return False
    try:
        inventory.set_allocation(allocation.slot_id, allocation.new_guaranteed)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not apply allocation for %s: %s", allocation.slot_id, exc)
        _record(allocation, applied=False)
        return False

    _stats["moves_applied"] += 1
    _stats["impressions_shifted"] += abs(allocation.delta)
    _record(allocation, applied=True)
    log.info(
        "%s %s %d impressions (urgency %.2f, fill_p %.2f)",
        allocation.slot_id,
        allocation.direction,
        abs(allocation.delta),
        allocation.urgency,
        allocation.fill_probability,
    )
    bus.publish(
        config.TOPIC_ALLOCATION_UPDATED,
        key=allocation.slot_id,
        value={"event": "allocation.updated", **allocation.model_dump(mode="json")},
    )
    return True


def _record(allocation: Allocation, applied: bool) -> None:
    with _decisions_lock:
        _decisions[allocation.slot_id] = {
            **allocation.model_dump(mode="json"),
            "applied": applied,
            "decided_at": datetime.now(UTC).isoformat(),
        }


def optimize_one(slot_id: str) -> Allocation | None:
    try:
        slot = AdSlot(**inventory.get_slot(slot_id))
    except Exception as exc:  # noqa: BLE001
        log.warning("cannot read slot %s: %s", slot_id, exc)
        return None

    siblings = _open_slot_counts(
        [AdSlot(**raw) for raw in inventory.list_slots(show_id=slot.show_id)]
    )
    allocation = evaluate_one(slot, siblings.get(slot.segment, 1))
    if allocation:
        apply(allocation)
    return allocation


# Matches the cap on Pricing's /pricing/quotes endpoint. One show over a
# 30-day schedule stays well inside this.
QUOTE_PAGE_SIZE = 5000


def _bulk_prices(slots: list[AdSlot]) -> tuple[dict[str, Quote], dict[str, float]]:
    """Fetch every price and demand figure a sweep needs, in bulk.

    Quoting slot-by-slot cost two HTTP round trips *per slot*, which put a
    full-catalogue sweep into tens of seconds. Demand is per segment, so it is
    one call regardless of catalogue size; quotes are paged by show.
    """
    velocity: dict[str, float] = {}
    try:
        for entry in pricing.demand_all():
            velocity[entry["segment"]] = entry.get("impressions_per_hour", 0.0)
    except Exception as exc:  # noqa: BLE001 - pricing may be restarting
        log.warning("demand unavailable, treating as no demand signal: %s", exc)

    quotes: dict[str, Quote] = {}
    for show_id in sorted({slot.show_id for slot in slots}):
        try:
            page = pricing.quotes(show_id=show_id, limit=QUOTE_PAGE_SIZE)
        except Exception as exc:  # noqa: BLE001
            log.warning("quotes unavailable for %s: %s", show_id, exc)
            continue
        if len(page) >= QUOTE_PAGE_SIZE:
            # Silent truncation would leave slots permanently unoptimised.
            log.warning(
                "quote page for %s hit the %d cap; some slots went unpriced",
                show_id,
                QUOTE_PAGE_SIZE,
            )
        for raw in page:
            quotes[raw["slot_id"]] = Quote(**raw)

    return quotes, velocity


def sweep() -> list[Allocation]:
    """Re-evaluate every slot that has not yet aired."""
    try:
        slots = [AdSlot(**raw) for raw in inventory.list_slots()]
    except Exception as exc:  # noqa: BLE001
        log.warning("sweep skipped, inventory unavailable: %s", exc)
        return []

    open_counts = _open_slot_counts(slots)
    quotes, velocity = _bulk_prices(slots)
    allocations: list[Allocation] = []

    if slots and not quotes:
        # Degrading to a no-op is safe but must never be silent: without this
        # the optimizer looks healthy while allocating nothing at all.
        log.error(
            "sweep priced none of %d slots; pricing is unreachable or rejecting "
            "the batch request",
            len(slots),
        )

    for slot in slots:
        if _hours_to_air(slot) <= 0:
            continue  # already aired; nothing left to optimise
        quote = quotes.get(slot.slot_id)
        if quote is None:
            continue  # unpriceable this pass; the next sweep will retry
        allocation = evaluate(
            slot,
            open_counts.get(slot.segment, 1),
            quote,
            velocity.get(slot.segment, 0.0),
        )
        apply(allocation)
        allocations.append(allocation)

    _stats["sweeps"] += 1
    return allocations


def _sweep_loop() -> None:
    while True:
        time.sleep(config.OPTIMIZER_INTERVAL_SECONDS)
        try:
            moved = [a for a in sweep() if a.delta]
            if moved:
                log.info("sweep rebalanced %d slots", len(moved))
        except Exception:  # noqa: BLE001 - the loop must survive anything
            log.exception("sweep failed")


def _handle_event(topic: str, event: dict) -> None:
    slot_id = event.get("slot_id")
    if slot_id:
        optimize_one(slot_id)


def _startup() -> None:
    bus.start_consumer(
        [config.TOPIC_BOOKING_CREATED, config.TOPIC_INVENTORY_UPDATED],
        group_id="yield-optimizer",
        handler=_handle_event,
    )
    threading.Thread(target=_sweep_loop, name="optimizer-sweep", daemon=True).start()


app = create_app("optimizer", on_startup=_startup)


@app.post("/optimizer/sweep", tags=["yield"])
def trigger_sweep() -> dict:
    """Force a sweep now instead of waiting for the timer (used in demos)."""
    allocations = sweep()
    moved = [a for a in allocations if a.delta]
    return {
        "slots_evaluated": len(allocations),
        "slots_moved": len(moved),
        "impressions_shifted": sum(abs(a.delta) for a in moved),
        "allocations": [a.model_dump(mode="json") for a in moved],
    }


@app.post("/optimizer/slots/{slot_id}", tags=["yield"])
def optimize_slot(slot_id: str) -> dict:
    allocation = optimize_one(slot_id)
    if allocation is None:
        return {"slot_id": slot_id, "status": "skipped"}
    return allocation.model_dump(mode="json")


@app.get("/optimizer/decisions", tags=["yield"])
def decisions(limit: int = 50) -> list[dict]:
    with _decisions_lock:
        recent = sorted(_decisions.values(), key=lambda d: d["decided_at"], reverse=True)
    return recent[:limit]


@app.get("/optimizer/stats", tags=["ops"])
def stats() -> dict:
    return {**_stats, "interval_seconds": config.OPTIMIZER_INTERVAL_SECONDS}
