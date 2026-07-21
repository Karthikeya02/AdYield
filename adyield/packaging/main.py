"""Packaging Service — bundles slots into sellable products.

A package is a *snapshot*: the slot set and price are fixed at creation time so
a sales conversation has something stable to quote. Live availability is
recomputed on demand, because the underlying slots keep selling underneath it.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException

from adyield.common import db
from adyield.common.clients import InventoryClient, PricingClient
from adyield.common.models import (
    AdSlot,
    InventoryType,
    Package,
    PackageCreate,
    Quote,
    TargetCriteria,
)
from adyield.common.service import create_app
from adyield.packaging import builder

log = logging.getLogger(__name__)
inventory = InventoryClient()
pricing = PricingClient()

app = create_app("packaging")


def _fetch_candidates(criteria: TargetCriteria) -> list[AdSlot]:
    """Pull matching slots, pushing what it can down to the Inventory GSIs."""
    raw: list[dict] = []

    if criteria.show_ids:
        for show_id in criteria.show_ids:
            raw.extend(
                inventory.list_slots(
                    show_id=show_id,
                    start_date=_iso(criteria.start_date),
                    end_date=_iso(criteria.end_date),
                )
            )
    elif len(criteria.device_types) == 1 and len(criteria.regions) == 1:
        raw = inventory.list_slots(
            device_type=criteria.device_types[0],
            region=criteria.regions[0],
            start_date=_iso(criteria.start_date),
            end_date=_iso(criteria.end_date),
        )
    else:
        raw = inventory.list_slots()

    # De-duplicate: overlapping show_id queries can return the same slot twice.
    by_id = {item["slot_id"]: AdSlot(**item) for item in raw}
    return [slot for slot in by_id.values() if builder.matches(slot, criteria)]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _quotes_for(slots: list[AdSlot]) -> dict[str, Quote]:
    quotes: dict[str, Quote] = {}
    for slot in slots:
        try:
            quotes[slot.slot_id] = Quote(**pricing.quote(slot.slot_id))
        except Exception as exc:  # noqa: BLE001 - skip unpriceable slots
            log.warning("no quote for %s: %s", slot.slot_id, exc)
    return quotes


@app.post("/packages", response_model=Package, status_code=201, tags=["packages"])
def create_package(payload: PackageCreate) -> Package:
    candidates = _fetch_candidates(payload.target_criteria)
    if not candidates:
        raise HTTPException(404, "no slots match the target criteria")

    quotes = _quotes_for(candidates)
    lines = builder.select_inventory(
        candidates,
        quotes,
        payload.inventory_type,
        payload.requested_impressions,
    )
    if not lines:
        raise HTTPException(
            409, f"no {payload.inventory_type} impressions available for these criteria"
        )

    total_impressions, bundled_price, blended_cpm = builder.price_lines(lines)

    package = Package(
        package_id=f"pkg-{uuid.uuid4().hex[:10]}",
        name=payload.name,
        target_criteria=payload.target_criteria,
        inventory_type=payload.inventory_type,
        slot_ids=[slot_id for slot_id, _, _ in lines],
        total_impressions=total_impressions,
        blended_cpm=blended_cpm,
        bundled_price=bundled_price,
        created_at=datetime.now(UTC),
    )
    db.table(db.PACKAGES).put_item(Item=db.to_item(package.model_dump(mode="json")))
    return package


@app.get("/packages", response_model=list[Package], tags=["packages"])
def list_packages() -> list[Package]:
    packages = [Package(**item) for item in db.scan_all(db.PACKAGES)]
    packages.sort(key=lambda p: p.created_at, reverse=True)
    return packages


@app.get("/packages/{package_id}", response_model=Package, tags=["packages"])
def get_package(package_id: str) -> Package:
    item = db.table(db.PACKAGES).get_item(Key={"package_id": package_id}).get("Item")
    if not item:
        raise HTTPException(404, f"package {package_id} not found")
    return Package(**db.from_item(item))


@app.get("/packages/{package_id}/availability", tags=["packages"])
def package_availability(package_id: str) -> dict:
    """Re-check the package against current inventory.

    `sellable_impressions` is what could still be booked right now, which drops
    as the underlying slots sell — including to other packages that overlap
    this one.
    """
    package = get_package(package_id)

    slots: list[AdSlot] = []
    missing: list[str] = []
    for slot_id in package.slot_ids:
        try:
            slots.append(AdSlot(**inventory.get_slot(slot_id)))
        except Exception:  # noqa: BLE001
            missing.append(slot_id)

    inventory_type = InventoryType(package.inventory_type)
    sellable = sum(builder.available_in(slot, inventory_type) for slot in slots)

    return {
        "package_id": package.package_id,
        "name": package.name,
        "inventory_type": package.inventory_type,
        "slots": len(package.slot_ids),
        "packaged_impressions": package.total_impressions,
        "sellable_impressions": sellable,
        "sold_through": round(1 - sellable / package.total_impressions, 4)
        if package.total_impressions
        else 0.0,
        "blended_cpm": package.blended_cpm,
        "bundled_price": package.bundled_price,
        "unavailable_slots": missing,
    }
