"""Booking/Order Service — advertisers buying inventory.

Ordering of operations matters here:

1. Price and plan the order against a fresh read of inventory.
2. Reserve each slot **synchronously** against the Inventory Service. Each
   reserve is a conditional write, so a losing racer is rejected rather than
   overselling.
3. If any leg fails, release the legs already taken (compensating transaction)
   and reject the whole order.
4. Only once the reservation is durable, publish booking.created.

Step 2 is deliberately not driven off Kafka. Availability is a hard constraint
that two advertisers can contend for in the same millisecond; an
eventually-consistent decrement would let both win and oversell the slot. The
event stream carries the *consequences* of a booking (demand signal, yield
re-optimisation), which genuinely tolerate being a moment behind.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException

from adyield.common import bus, config, db
from adyield.common.allocation import price_lines, select_inventory
from adyield.common.clients import InventoryClient, PackagingClient, PricingClient
from adyield.common.models import (
    AdSlot,
    InventoryType,
    Order,
    OrderCreate,
    OrderLine,
    OrderStatus,
    Quote,
)
from adyield.common.service import create_app

log = logging.getLogger(__name__)
inventory = InventoryClient()
pricing = PricingClient()
packaging = PackagingClient()

app = create_app("booking")


def _resolve_slot_ids(payload: OrderCreate) -> tuple[list[str], InventoryType]:
    if payload.package_id:
        try:
            package = packaging.get(payload.package_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(404, f"package {payload.package_id} not found: {exc}") from None
        return package["slot_ids"], InventoryType(package["inventory_type"])
    return payload.slot_ids, payload.inventory_type


def _load_slots(slot_ids: list[str]) -> list[AdSlot]:
    slots = []
    for slot_id in slot_ids:
        try:
            slots.append(AdSlot(**inventory.get_slot(slot_id)))
        except Exception as exc:  # noqa: BLE001
            log.warning("skipping unreadable slot %s: %s", slot_id, exc)
    if not slots:
        raise HTTPException(404, "none of the requested slots are available")
    return slots


def _quotes_for(slots: list[AdSlot]) -> dict[str, Quote]:
    quotes: dict[str, Quote] = {}
    for slot in slots:
        try:
            quotes[slot.slot_id] = Quote(**pricing.quote(slot.slot_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("no quote for %s: %s", slot.slot_id, exc)
    if not quotes:
        raise HTTPException(503, "pricing unavailable, cannot lock a price")
    return quotes


def _persist(order: Order) -> Order:
    db.table(db.ORDERS).put_item(Item=db.to_item(order.model_dump(mode="json")))
    return order


def _rejected(payload: OrderCreate, order_id: str, reason: str) -> Order:
    return _persist(
        Order(
            order_id=order_id,
            advertiser=payload.advertiser,
            package_id=payload.package_id,
            lines=[],
            booked_impressions=0,
            price_locked=0.0,
            inventory_type=payload.inventory_type,
            status=OrderStatus.REJECTED,
            created_at=datetime.now(UTC),
            reason=reason,
        )
    )


@app.post("/orders", response_model=Order, status_code=201, tags=["orders"])
def create_order(payload: OrderCreate) -> Order:
    order_id = f"ord-{uuid.uuid4().hex[:10]}"
    slot_ids, inventory_type = _resolve_slot_ids(payload)

    slots = _load_slots(slot_ids)
    quotes = _quotes_for(slots)
    plan = select_inventory(slots, quotes, inventory_type, payload.requested_impressions)

    if not plan:
        return _rejected(payload, order_id, "no impressions available at booking time")

    segments = {slot.slot_id: slot.segment for slot in slots}
    reserved: list[tuple[str, int]] = []

    for slot_id, impressions, _cpm in plan:
        try:
            inventory.reserve(slot_id, impressions, inventory_type, order_id)
            reserved.append((slot_id, impressions))
        except Exception as exc:  # noqa: BLE001 - includes 409 oversell
            log.warning("reserve failed for %s, unwinding order %s: %s", slot_id, order_id, exc)
            _unwind(reserved, inventory_type, order_id)
            return _rejected(payload, order_id, f"inventory contention on {slot_id}")

    booked_impressions, price_locked, _blended = price_lines(plan)

    order = _persist(
        Order(
            order_id=order_id,
            advertiser=payload.advertiser,
            package_id=payload.package_id,
            lines=[
                OrderLine(slot_id=slot_id, impressions=impressions, cpm=cpm)
                for slot_id, impressions, cpm in plan
            ],
            booked_impressions=booked_impressions,
            price_locked=price_locked,
            inventory_type=inventory_type,
            status=OrderStatus.CONFIRMED,
            created_at=datetime.now(UTC),
        )
    )

    # One event per line, keyed by slot, so the demand signal lands on the
    # right segment even when an order spans several.
    for slot_id, impressions, cpm in plan:
        bus.publish(
            config.TOPIC_BOOKING_CREATED,
            key=slot_id,
            value={
                "event": "booking.created",
                "order_id": order_id,
                "advertiser": payload.advertiser,
                "slot_id": slot_id,
                "segment": segments.get(slot_id, ""),
                "impressions": impressions,
                "cpm": cpm,
                "inventory_type": inventory_type,
                "created_at": order.created_at.isoformat(),
            },
        )

    return order


def _unwind(reserved: list[tuple[str, int]], inventory_type: InventoryType, order_id: str) -> None:
    for slot_id, impressions in reversed(reserved):
        try:
            inventory.release(slot_id, impressions, inventory_type, order_id)
        except Exception:  # noqa: BLE001
            # Logged loudly: this is the one path that can leak inventory, and
            # it needs a reconciliation sweep rather than a silent retry.
            log.exception(
                "COMPENSATION FAILED: %s impressions stranded on %s", impressions, slot_id
            )


@app.get("/orders", response_model=list[Order], tags=["orders"])
def list_orders(advertiser: str | None = None, limit: int = 100) -> list[Order]:
    orders = [Order(**item) for item in db.scan_all(db.ORDERS)]
    if advertiser:
        orders = [o for o in orders if o.advertiser == advertiser]
    orders.sort(key=lambda o: o.created_at, reverse=True)
    return orders[:limit]


@app.get("/orders/{order_id}", response_model=Order, tags=["orders"])
def get_order(order_id: str) -> Order:
    item = db.table(db.ORDERS).get_item(Key={"order_id": order_id}).get("Item")
    if not item:
        raise HTTPException(404, f"order {order_id} not found")
    return Order(**db.from_item(item))


@app.get("/orders/stats/revenue", tags=["ops"])
def revenue() -> dict:
    """Revenue split by inventory type — the headline yield-management metric."""
    orders = [Order(**item) for item in db.scan_all(db.ORDERS)]
    confirmed = [o for o in orders if o.status == OrderStatus.CONFIRMED]

    def total(inventory_type: InventoryType) -> float:
        return round(
            sum(o.price_locked for o in confirmed if o.inventory_type == inventory_type), 2
        )

    guaranteed = total(InventoryType.GUARANTEED)
    programmatic = total(InventoryType.PROGRAMMATIC)

    return {
        "orders_total": len(orders),
        "orders_confirmed": len(confirmed),
        "orders_rejected": sum(1 for o in orders if o.status == OrderStatus.REJECTED),
        "impressions_booked": sum(o.booked_impressions for o in confirmed),
        "revenue_guaranteed": guaranteed,
        "revenue_programmatic": programmatic,
        "revenue_total": round(guaranteed + programmatic, 2),
    }
