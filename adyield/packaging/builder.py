"""Targeting-criteria matching for package assembly.

The impression-spreading and pricing half lives in adyield.common.allocation,
because Booking has to apply exactly the same rules.
"""

from __future__ import annotations

from adyield.common.allocation import available_in, price_lines, select_inventory
from adyield.common.models import AdSlot, TargetCriteria

__all__ = ["available_in", "matches", "price_lines", "select_inventory"]


def matches(slot: AdSlot, criteria: TargetCriteria) -> bool:
    """Every populated criterion must match; empty lists mean 'no constraint'."""
    if criteria.show_ids and slot.show_id not in criteria.show_ids:
        return False
    if criteria.device_types and slot.device_type not in criteria.device_types:
        return False
    if criteria.regions and slot.region not in criteria.regions:
        return False
    if criteria.content_categories and slot.content_category not in criteria.content_categories:
        return False
    if criteria.start_date and slot.air_date < criteria.start_date:
        return False
    if criteria.end_date and slot.air_date > criteria.end_date:
        return False
    return True
