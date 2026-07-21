"""Pricing Engine — rate cards plus a demand-responsive CPM.

Static rate cards live in DynamoDB. The dynamic half of the price comes from
the Kafka event stream: booking.created and inventory.updated keep a live
per-segment demand picture without polling the Inventory Service.
"""

from __future__ import annotations

import logging
import threading
import time

from fastapi import HTTPException, Query

from adyield.common import bus, config, db
from adyield.common.clients import InventoryClient
from adyield.common.models import AdSlot, Quote, RateCard
from adyield.common.service import create_app
from adyield.pricing import engine
from adyield.pricing.velocity import tracker

log = logging.getLogger(__name__)
inventory = InventoryClient()

SUMMARY_REFRESH_SECONDS = 60


def _load_card(segment: str) -> RateCard:
    item = db.table(db.RATE_CARDS).get_item(Key={"segment": segment}).get("Item")
    if item:
        return RateCard(**db.from_item(item))
    return engine.default_card(segment)


def _handle_event(topic: str, event: dict) -> None:
    segment = event.get("segment")
    if not segment:
        return

    if topic == config.TOPIC_BOOKING_CREATED:
        tracker.record_booking(segment, int(event.get("impressions", 0)))
    if "fill_rate" in event:
        tracker.blend_fill_rate(segment, float(event["fill_rate"]))


def _seed_from_inventory() -> None:
    """Prime segment fill rates so the first quotes are not priced off zero."""
    try:
        summary = inventory.summary()
    except Exception as exc:  # noqa: BLE001 - inventory may still be booting
        log.warning("could not seed fill rates: %s", exc)
        return
    for entry in summary.get("segments", []):
        tracker.set_fill_rate(entry["segment"], entry.get("fill_rate", 0.0))
    log.info("seeded fill rates for %d segments", len(summary.get("segments", [])))


def _refresh_loop() -> None:
    """Periodic reconciliation.

    Event-derived fill rates drift, because they are a smoothed view of
    per-slot events rather than a true aggregate. This pulls them back to
    ground truth on an interval.
    """
    while True:
        time.sleep(SUMMARY_REFRESH_SECONDS)
        _seed_from_inventory()


def _startup() -> None:
    bus.start_consumer(
        [config.TOPIC_BOOKING_CREATED, config.TOPIC_INVENTORY_UPDATED],
        group_id="pricing-demand",
        handler=_handle_event,
    )
    _seed_from_inventory()
    threading.Thread(target=_refresh_loop, name="fill-rate-refresh", daemon=True).start()


app = create_app("pricing", on_startup=_startup)


@app.get("/pricing/quote", response_model=Quote, tags=["pricing"])
def quote(slot_id: str) -> Quote:
    try:
        slot = AdSlot(**inventory.get_slot(slot_id))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(404, f"slot {slot_id} unavailable: {exc}") from None

    card = _load_card(slot.segment)
    return engine.quote_cpm(slot, card, tracker.fill_rate(slot.segment))


@app.get("/pricing/demand", tags=["pricing"])
def demand(segment: str) -> dict:
    return {
        "segment": segment,
        "fill_rate": round(tracker.fill_rate(segment), 4),
        "impressions_per_hour": round(tracker.impressions_per_hour(segment), 1),
        "window_seconds": tracker.window,
    }


@app.get("/pricing/demand/all", tags=["pricing"])
def demand_all() -> list[dict]:
    return tracker.snapshot()


@app.get("/pricing/segments", tags=["pricing"])
def segment_pricing() -> list[dict]:
    """Indicative CPM per segment, for the dashboard's pricing view.

    These are *baseline* rates: the rate card and the live demand multiplier,
    without the per-slot daypart adjustment, since a segment spans many
    dayparts. Booking always prices against a specific slot via /pricing/quote.
    """
    rows = []
    for card in (RateCard(**item) for item in db.scan_all(db.RATE_CARDS)):
        fill_rate = tracker.fill_rate(card.segment)
        multiplier = engine.demand_multiplier(fill_rate)
        device_type, region, category = (card.segment.split("|") + ["", ""])[:3]

        rows.append(
            {
                "segment": card.segment,
                "device_type": device_type,
                "region": region,
                "content_category": category,
                "base_cpm": card.base_cpm,
                "guaranteed_cpm": round(card.base_cpm * card.guaranteed_discount, 2),
                "programmatic_cpm": round(card.base_cpm * multiplier, 2),
                "demand_multiplier": round(multiplier, 4),
                "fill_rate": round(fill_rate, 4),
                "impressions_per_hour": round(tracker.impressions_per_hour(card.segment), 1),
                "floor_cpm": card.floor_cpm,
                "ceiling_cpm": card.ceiling_cpm,
            }
        )

    return sorted(rows, key=lambda r: r["segment"])


@app.get("/rate-cards", response_model=list[RateCard], tags=["rate-cards"])
def list_rate_cards() -> list[RateCard]:
    return [RateCard(**item) for item in db.scan_all(db.RATE_CARDS)]


@app.get("/rate-cards/{segment:path}", response_model=RateCard, tags=["rate-cards"])
def get_rate_card(segment: str) -> RateCard:
    return _load_card(segment)


@app.put("/rate-cards", response_model=RateCard, status_code=201, tags=["rate-cards"])
def put_rate_card(card: RateCard) -> RateCard:
    if card.floor_cpm > card.ceiling_cpm:
        raise HTTPException(422, "floor_cpm must not exceed ceiling_cpm")
    db.table(db.RATE_CARDS).put_item(Item=db.to_item(card.model_dump(mode="json")))
    return card


@app.get("/pricing/quotes", tags=["pricing"])
def quote_many(
    show_id: str | None = None,
    device_type: str | None = None,
    region: str | None = None,
    limit: int = Query(default=50, ge=1, le=5000),
) -> list[Quote]:
    """Batch quoting, so callers price many slots in one round trip.

    Used by the Yield Optimizer's sweep, which would otherwise issue two
    requests per slot. A production API would return a cursor rather than
    letting the caller pick a large limit.
    """
    slots = inventory.list_slots(
        show_id=show_id, device_type=device_type, region=region, limit=limit
    )
    quotes = []
    for raw in slots:
        slot = AdSlot(**raw)
        card = _load_card(slot.segment)
        quotes.append(engine.quote_cpm(slot, card, tracker.fill_rate(slot.segment)))
    return quotes
