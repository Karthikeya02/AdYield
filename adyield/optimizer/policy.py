"""Yield allocation policy.

The classic perishable-inventory problem: an ad slot that airs unsold is worth
nothing, exactly like an empty airline seat at pushback. For each slot we
decide how much of the remaining inventory to hold in the *guaranteed* bucket
(lower CPM, near-certain revenue) versus release to *programmatic* (higher
potential CPM, uncertain fill).

The decision compares expected value **per impression** on each side:

    ev_guaranteed   = guaranteed_cpm   / 1000 x P(guaranteed side fills)
    ev_programmatic = programmatic_cpm / 1000 x P(programmatic side fills)

and shifts inventory toward the better side. Two things scale how hard it
shifts:

* **the size of the EV gap** — a near-tie should barely move the boundary;
* **urgency** — the closer to air, the less time remains to correct a bad
  call, so late moves are larger.

All pure. The service layer supplies prices, demand, and the clock.
"""

from __future__ import annotations

from adyield.common.models import AdSlot, Allocation

# Beyond this horizon, time-to-air carries no urgency signal.
PLANNING_HORIZON_HOURS = 720.0  # 30 days

# Never move more than this share of the movable pool in a single pass. The
# optimizer runs continuously, so it converges in steps rather than lurching.
MAX_SHIFT_FRACTION = 0.25

# Inside this window a guaranteed deal is no longer realistically closeable —
# a direct sale needs lead time — so unsold guaranteed inventory is dumped to
# the open market rather than expiring worthless.
FIRE_SALE_HOURS = 6.0

# Below this EV gap the two sides are treated as a tie and the boundary holds.
EV_DEADBAND = 0.02


def urgency(hours_to_air: float, horizon: float = PLANNING_HORIZON_HOURS) -> float:
    """0.0 far from air, 1.0 at air time."""
    if hours_to_air <= 0:
        return 1.0
    return 1.0 - min(hours_to_air, horizon) / horizon


def fill_probability(expected_demand_impressions: float, remaining_impressions: int) -> float:
    """Chance the remaining inventory on one side actually sells.

    A ratio rather than a distribution: if expected demand covers what is left,
    it fills; if it covers half, call it even odds. Crude, but it is the shape
    of the real curve and it is honest about being an estimate.
    """
    if remaining_impressions <= 0:
        return 1.0
    return min(1.0, max(0.0, expected_demand_impressions / remaining_impressions))


def expected_slot_demand(
    segment_impressions_per_hour: float,
    hours_to_air: float,
    open_slots_in_segment: int,
) -> float:
    """Share of the segment's projected demand this slot can expect to capture.

    Segment velocity is measured across every open slot competing for the same
    buyers, so it is divided among them rather than credited to each in full.
    """
    horizon = max(0.0, min(hours_to_air, PLANNING_HORIZON_HOURS))
    projected = segment_impressions_per_hour * horizon
    return projected / max(1, open_slots_in_segment)


def optimize_slot(
    slot: AdSlot,
    guaranteed_cpm: float,
    programmatic_cpm: float,
    segment_impressions_per_hour: float,
    hours_to_air: float,
    open_slots_in_segment: int = 1,
) -> Allocation:
    previous = slot.impressions_reserved_guaranteed
    demand = expected_slot_demand(segment_impressions_per_hour, hours_to_air, open_slots_in_segment)

    p_guaranteed = fill_probability(demand, slot.guaranteed_remaining)
    p_programmatic = fill_probability(demand, slot.programmatic_remaining)

    ev_guaranteed = guaranteed_cpm / 1000 * p_guaranteed
    ev_programmatic = programmatic_cpm / 1000 * p_programmatic

    urgency_now = urgency(hours_to_air)

    # Floor and ceiling: sold impressions on either side pin the boundary.
    lower_bound = slot.impressions_sold_guaranteed
    upper_bound = slot.total_impressions - slot.impressions_sold_programmatic

    def result(new_guaranteed: int, direction: str) -> Allocation:
        clamped = max(lower_bound, min(new_guaranteed, upper_bound))
        delta = clamped - previous
        return Allocation(
            slot_id=slot.slot_id,
            previous_guaranteed=previous,
            new_guaranteed=clamped,
            delta=delta,
            direction=direction if delta else "hold",
            expected_revenue_guaranteed=round(ev_guaranteed * slot.guaranteed_remaining, 2),
            expected_revenue_programmatic=round(ev_programmatic * slot.programmatic_remaining, 2),
            fill_probability=round(p_programmatic, 4),
            urgency=round(urgency_now, 4),
        )

    # Late-window release: hold nothing back that can no longer be sold direct.
    if hours_to_air <= FIRE_SALE_HOURS:
        return result(lower_bound, "to_programmatic")

    best = max(ev_guaranteed, ev_programmatic)
    if best <= 0:
        return result(previous, "hold")

    gap = (ev_programmatic - ev_guaranteed) / best
    if abs(gap) < EV_DEADBAND:
        return result(previous, "hold")

    # Later moves are bigger: less time remains to correct a wrong call.
    aggression = MAX_SHIFT_FRACTION * abs(gap) * (0.3 + 0.7 * urgency_now)

    if gap > 0:
        # Programmatic wins — release unsold guaranteed inventory to the market.
        movable = slot.guaranteed_remaining
        shift = int(movable * aggression)
        return result(previous - shift, "to_programmatic")

    # Guaranteed wins — pull unsold programmatic inventory back into the
    # direct-sales bucket while there is still time to sell it.
    movable = slot.programmatic_remaining
    shift = int(movable * aggression)
    return result(previous + shift, "to_guaranteed")
