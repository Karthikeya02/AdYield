"""CPM computation.

Pure functions only — no I/O, no clock reads beyond what is passed in. This is
the part of the pricing service that carries the business rules, so it is kept
independently testable.

    cpm = base_cpm
          x daypart multipliers (rate card)
          x demand multiplier   (live fill rate)
          x channel adjustment  (guaranteed discount / programmatic premium)
    clamped to [floor_cpm, ceiling_cpm]
"""

from __future__ import annotations

from datetime import datetime

from adyield.common.models import AdSlot, Quote, RateCard

PRIME_TIME_HOURS = range(18, 23)

# Brief thresholds: soft demand discounts, hot demand adds a premium.
COLD_FILL_RATE = 0.50
HOT_FILL_RATE = 0.90
COLD_MULTIPLIER = 0.90
HOT_MULTIPLIER = 1.15


def demand_multiplier(fill_rate: float) -> float:
    """Map a segment's recent fill rate onto a price multiplier.

    Interpolated rather than stepped so a segment hovering at the threshold
    does not oscillate between two prices on every booking.
    """
    fill_rate = max(0.0, min(1.0, fill_rate))
    if fill_rate <= COLD_FILL_RATE:
        return COLD_MULTIPLIER
    if fill_rate >= HOT_FILL_RATE:
        return HOT_MULTIPLIER
    span = HOT_FILL_RATE - COLD_FILL_RATE
    progress = (fill_rate - COLD_FILL_RATE) / span
    return COLD_MULTIPLIER + progress * (HOT_MULTIPLIER - COLD_MULTIPLIER)


def daypart_multipliers(air_date: datetime, card: RateCard) -> list[tuple[str, float]]:
    applied: list[tuple[str, float]] = []
    if air_date.hour in PRIME_TIME_HOURS:
        applied.append(("prime_time", card.prime_time_multiplier))
    if air_date.weekday() >= 5:
        applied.append(("weekend", card.weekend_multiplier))
    return applied


def _clamp(value: float, card: RateCard) -> float:
    return round(max(card.floor_cpm, min(value, card.ceiling_cpm)), 2)


def quote_cpm(slot: AdSlot, card: RateCard, fill_rate: float) -> Quote:
    parts = daypart_multipliers(slot.air_date, card)
    daypart = 1.0
    for _, multiplier in parts:
        daypart *= multiplier

    demand = demand_multiplier(fill_rate)
    applied = [name for name, _ in parts]

    # Guaranteed trades price for certainty: the advertiser locks a fixed CPM
    # well ahead of air, so it prices below the open market and is deliberately
    # insulated from short-term demand swings.
    guaranteed = _clamp(card.base_cpm * daypart * card.guaranteed_discount, card)
    programmatic = _clamp(card.base_cpm * daypart * demand, card)

    if demand > 1.0:
        applied.append("demand_premium")
    elif demand < 1.0:
        applied.append("demand_discount")

    return Quote(
        slot_id=slot.slot_id,
        segment=slot.segment,
        base_cpm=card.base_cpm,
        guaranteed_cpm=guaranteed,
        programmatic_cpm=programmatic,
        demand_multiplier=round(demand, 4),
        applied=applied,
    )


def default_card(segment: str) -> RateCard:
    """Fallback so a quote never fails on an unseeded segment.

    Base CPMs reflect the usual ordering in CTV advertising: connected TV
    commands a premium over web and mobile.
    """
    device_type = segment.split("|")[0]
    base = {"ctv": 42.0, "mobile": 18.0, "web": 14.0}.get(device_type, 20.0)
    return RateCard(segment=segment, base_cpm=base)
