"""Tests for the yield allocation policy.

These encode the business behaviour, so read them as the spec: what the
optimizer must do as demand and time-to-air change.
"""

from datetime import UTC, datetime

import pytest

from adyield.common.models import AdSlot
from adyield.optimizer import policy

AIR = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)

GUARANTEED_CPM = 34.0
PROGRAMMATIC_CPM = 45.0


def slot(
    *,
    guaranteed=600,
    programmatic=400,
    sold_guaranteed=0,
    sold_programmatic=0,
) -> AdSlot:
    return AdSlot(
        slot_id="slot-1",
        show_id="show-a",
        air_date=AIR,
        break_number=1,
        duration_seconds=30,
        device_type="ctv",
        region="us-east",
        total_impressions=guaranteed + programmatic,
        impressions_reserved_guaranteed=guaranteed,
        impressions_available_programmatic=programmatic,
        impressions_sold_guaranteed=sold_guaranteed,
        impressions_sold_programmatic=sold_programmatic,
    )


def run(target=None, *, velocity=20.0, hours=240.0, open_slots=1, **slot_kwargs):
    return policy.optimize_slot(
        target or slot(**slot_kwargs),
        guaranteed_cpm=GUARANTEED_CPM,
        programmatic_cpm=PROGRAMMATIC_CPM,
        segment_impressions_per_hour=velocity,
        hours_to_air=hours,
        open_slots_in_segment=open_slots,
    )


# --- urgency ----------------------------------------------------------------


def test_urgency_is_zero_at_the_planning_horizon():
    assert policy.urgency(policy.PLANNING_HORIZON_HOURS) == pytest.approx(0.0)


def test_urgency_is_one_at_air_time():
    assert policy.urgency(0.0) == 1.0
    assert policy.urgency(-5.0) == 1.0


def test_urgency_rises_as_air_date_approaches():
    assert policy.urgency(600) < policy.urgency(300) < policy.urgency(24)


def test_urgency_saturates_beyond_the_horizon():
    assert policy.urgency(10_000) == pytest.approx(0.0)


# --- fill probability -------------------------------------------------------


def test_fill_probability_caps_at_one_when_demand_exceeds_supply():
    assert policy.fill_probability(5000, 1000) == 1.0


def test_fill_probability_is_proportional_below_supply():
    assert policy.fill_probability(250, 1000) == pytest.approx(0.25)


def test_nothing_left_to_sell_is_certain():
    assert policy.fill_probability(0, 0) == 1.0


def test_demand_is_shared_across_competing_slots():
    alone = policy.expected_slot_demand(100.0, 10.0, open_slots_in_segment=1)
    crowded = policy.expected_slot_demand(100.0, 10.0, open_slots_in_segment=4)

    assert alone == pytest.approx(1000.0)
    assert crowded == pytest.approx(250.0)


# --- direction of travel ----------------------------------------------------


def test_strong_programmatic_demand_releases_guaranteed_inventory():
    allocation = run(velocity=20.0, hours=240.0)

    assert allocation.direction == "to_programmatic"
    assert allocation.new_guaranteed < allocation.previous_guaranteed


def test_scarce_guaranteed_inventory_pulls_impressions_back():
    # Only 100 guaranteed left against 900 programmatic: the small guaranteed
    # bucket is near-certain to fill, the large programmatic one is not.
    allocation = run(guaranteed=100, programmatic=900, velocity=0.5, hours=200.0)

    assert allocation.direction == "to_guaranteed"
    assert allocation.new_guaranteed > allocation.previous_guaranteed


def test_evenly_matched_expected_value_holds_the_boundary():
    # Both sides certain to fill, and CPMs set equal, so there is no edge.
    allocation = policy.optimize_slot(
        slot(),
        guaranteed_cpm=40.0,
        programmatic_cpm=40.0,
        segment_impressions_per_hour=100.0,
        hours_to_air=240.0,
    )

    assert allocation.direction == "hold"
    assert allocation.delta == 0


def test_no_demand_signal_means_no_move():
    allocation = run(velocity=0.0, hours=240.0)

    assert allocation.direction == "hold"
    assert allocation.delta == 0


# --- urgency scaling --------------------------------------------------------


def test_moves_get_larger_closer_to_air():
    far = run(velocity=20.0, hours=600.0)
    near = run(velocity=20.0, hours=48.0)

    assert far.direction == near.direction == "to_programmatic"
    assert abs(near.delta) > abs(far.delta)


def test_a_single_pass_never_moves_the_whole_bucket():
    allocation = run(velocity=1000.0, hours=12.0)

    assert abs(allocation.delta) <= 600 * policy.MAX_SHIFT_FRACTION


# --- late window ------------------------------------------------------------


def test_unsold_guaranteed_is_dumped_to_market_just_before_air():
    allocation = run(hours=2.0, guaranteed=600, programmatic=400, sold_guaranteed=150)

    assert allocation.direction == "to_programmatic"
    # Everything unsold on the guaranteed side is released.
    assert allocation.new_guaranteed == 150


def test_fire_sale_does_not_touch_already_sold_inventory():
    allocation = run(hours=1.0, guaranteed=600, programmatic=400, sold_guaranteed=600)

    assert allocation.new_guaranteed == 600
    assert allocation.delta == 0


# --- invariants -------------------------------------------------------------


def test_boundary_never_cuts_below_sold_guaranteed():
    allocation = run(
        velocity=500.0, hours=240.0, guaranteed=600, programmatic=400, sold_guaranteed=550
    )

    assert allocation.new_guaranteed >= 550


def test_boundary_never_strands_sold_programmatic():
    allocation = run(
        velocity=0.5,
        hours=200.0,
        guaranteed=100,
        programmatic=900,
        sold_programmatic=880,
    )

    assert allocation.new_guaranteed <= 1000 - 880


def test_allocation_reports_both_sides_of_the_comparison():
    allocation = run(velocity=20.0, hours=240.0)

    assert allocation.expected_revenue_guaranteed > 0
    assert allocation.expected_revenue_programmatic > 0
    assert 0.0 <= allocation.fill_probability <= 1.0
    assert 0.0 <= allocation.urgency <= 1.0


def test_repeated_passes_converge_rather_than_oscillate():
    """Applying the policy repeatedly must settle, not flip back and forth."""
    current = slot()
    deltas = []

    for _ in range(12):
        allocation = run(current, velocity=20.0, hours=240.0)
        deltas.append(allocation.delta)
        if allocation.delta == 0:
            break
        current = AdSlot(
            **{
                **current.model_dump(),
                "impressions_reserved_guaranteed": allocation.new_guaranteed,
                "impressions_available_programmatic": current.total_impressions
                - allocation.new_guaranteed,
            }
        )

    # Every step pushed the same way; none reversed direction.
    assert all(d <= 0 for d in deltas)
    assert abs(deltas[-1]) < abs(deltas[0])
