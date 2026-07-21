"""Spreading a requested impression count across slots, and pricing the result.

Shared by Packaging (assembling a bundle) and Booking (filling an order), which
must agree exactly — a package priced one way and booked another is a revenue
leak that only shows up in reconciliation.
"""

from __future__ import annotations

from adyield.common.models import AdSlot, InventoryType, Quote


def available_in(slot: AdSlot, inventory_type: InventoryType) -> int:
    if inventory_type is InventoryType.GUARANTEED:
        return slot.guaranteed_remaining
    return slot.programmatic_remaining


def select_inventory(
    slots: list[AdSlot],
    quotes: dict[str, Quote],
    inventory_type: InventoryType,
    requested_impressions: int | None = None,
) -> list[tuple[str, int, float]]:
    """Choose which slots contribute impressions, and how many from each.

    Slots are consumed in air-date order so near-term inventory drains first —
    those impressions are the ones at risk of expiring unsold, and a booking is
    a committed sale.

    Returns (slot_id, impressions, cpm) triples.
    """
    remaining = requested_impressions
    lines: list[tuple[str, int, float]] = []

    for slot in sorted(slots, key=lambda s: (s.air_date, s.break_number)):
        if remaining is not None and remaining <= 0:
            break

        capacity = available_in(slot, inventory_type)
        if capacity <= 0:
            continue

        quote = quotes.get(slot.slot_id)
        if quote is None:
            continue

        take = capacity if remaining is None else min(capacity, remaining)
        cpm = (
            quote.guaranteed_cpm
            if inventory_type is InventoryType.GUARANTEED
            else quote.programmatic_cpm
        )
        lines.append((slot.slot_id, take, cpm))
        if remaining is not None:
            remaining -= take

    return lines


def price_lines(lines: list[tuple[str, int, float]]) -> tuple[int, float, float]:
    """Return (total_impressions, total_price, blended_cpm).

    CPM is cost per *mille*, so price is impressions/1000 x cpm. The blended
    CPM is impression-weighted, not a plain average — a bundle that is mostly
    cheap web inventory must not advertise a CTV-looking rate.
    """
    total_impressions = sum(impressions for _, impressions, _ in lines)
    total_price = sum(impressions / 1000 * cpm for _, impressions, cpm in lines)

    if total_impressions == 0:
        return 0, 0.0, 0.0

    blended_cpm = total_price / (total_impressions / 1000)
    return total_impressions, round(total_price, 2), round(blended_cpm, 2)
