from datetime import UTC, datetime

import pytest

from adyield.common.models import AdSlot, RateCard
from adyield.pricing import engine
from adyield.pricing.velocity import DemandTracker

# 2026-08-01 is a Saturday; 20:00 is inside prime time.
WEEKEND_PRIME = datetime(2026, 8, 1, 20, 0, tzinfo=UTC)
WEEKDAY_DAYTIME = datetime(2026, 8, 5, 11, 0, tzinfo=UTC)


def slot(air_date=WEEKDAY_DAYTIME, **overrides) -> AdSlot:
    base = dict(
        slot_id="slot-1",
        show_id="show-a",
        air_date=air_date,
        break_number=1,
        duration_seconds=30,
        device_type="ctv",
        region="us-east",
        total_impressions=1000,
        impressions_reserved_guaranteed=600,
        impressions_available_programmatic=400,
    )
    base.update(overrides)
    return AdSlot(**base)


def card(**overrides) -> RateCard:
    base = dict(segment="ctv|us-east|general", base_cpm=40.0, floor_cpm=1.0, ceiling_cpm=500.0)
    base.update(overrides)
    return RateCard(**base)


# --- demand multiplier ------------------------------------------------------


def test_cold_demand_discounts_ten_percent():
    assert engine.demand_multiplier(0.30) == pytest.approx(0.90)


def test_hot_demand_adds_fifteen_percent():
    assert engine.demand_multiplier(0.95) == pytest.approx(1.15)


def test_demand_multiplier_interpolates_between_thresholds():
    midpoint = engine.demand_multiplier(0.70)

    assert 0.90 < midpoint < 1.15
    # Monotonic, so a hotter segment is never cheaper than a colder one.
    assert engine.demand_multiplier(0.60) < midpoint < engine.demand_multiplier(0.80)


def test_demand_multiplier_clamps_out_of_range_input():
    assert engine.demand_multiplier(-1.0) == pytest.approx(0.90)
    assert engine.demand_multiplier(4.2) == pytest.approx(1.15)


# --- daypart ----------------------------------------------------------------


def test_weekend_prime_time_stacks_both_multipliers():
    applied = engine.daypart_multipliers(WEEKEND_PRIME, card())

    assert [name for name, _ in applied] == ["prime_time", "weekend"]


def test_weekday_daytime_applies_no_daypart_premium():
    assert engine.daypart_multipliers(WEEKDAY_DAYTIME, card()) == []


# --- quotes -----------------------------------------------------------------


def test_baseline_quote_applies_only_the_guaranteed_discount():
    quote = engine.quote_cpm(slot(), card(), fill_rate=0.70)

    assert quote.guaranteed_cpm == pytest.approx(40.0 * 0.85, abs=0.01)
    assert quote.base_cpm == 40.0


def test_prime_time_weekend_raises_the_programmatic_cpm():
    daytime = engine.quote_cpm(slot(), card(), fill_rate=0.70)
    prime = engine.quote_cpm(slot(air_date=WEEKEND_PRIME), card(), fill_rate=0.70)

    assert prime.programmatic_cpm > daytime.programmatic_cpm
    assert "prime_time" in prime.applied and "weekend" in prime.applied


def test_hot_demand_prices_programmatic_above_guaranteed():
    quote = engine.quote_cpm(slot(), card(), fill_rate=0.95)

    assert quote.programmatic_cpm > quote.guaranteed_cpm
    assert "demand_premium" in quote.applied


def test_guaranteed_cpm_ignores_demand_swings():
    cold = engine.quote_cpm(slot(), card(), fill_rate=0.10)
    hot = engine.quote_cpm(slot(), card(), fill_rate=0.99)

    assert cold.guaranteed_cpm == hot.guaranteed_cpm
    assert cold.programmatic_cpm < hot.programmatic_cpm


def test_quote_respects_floor_and_ceiling():
    tight = card(base_cpm=100.0, floor_cpm=20.0, ceiling_cpm=30.0)

    quote = engine.quote_cpm(slot(air_date=WEEKEND_PRIME), tight, fill_rate=0.99)

    assert quote.programmatic_cpm == 30.0
    assert quote.guaranteed_cpm == 30.0


def test_default_card_prices_ctv_above_web():
    assert (
        engine.default_card("ctv|us-east|general").base_cpm
        > engine.default_card("web|us-east|general").base_cpm
    )


# --- demand tracker ---------------------------------------------------------


def test_velocity_counts_impressions_inside_the_window():
    tracker = DemandTracker(window_seconds=3600)

    tracker.record_booking("seg", 1000, now=1000.0)
    tracker.record_booking("seg", 500, now=1200.0)

    assert tracker.impressions_per_hour("seg", now=1300.0) == pytest.approx(1500.0)


def test_velocity_evicts_bookings_older_than_the_window():
    tracker = DemandTracker(window_seconds=3600)

    tracker.record_booking("seg", 1000, now=0.0)
    tracker.record_booking("seg", 200, now=4000.0)

    assert tracker.impressions_per_hour("seg", now=4100.0) == pytest.approx(200.0)


def test_unknown_segment_reports_no_demand():
    tracker = DemandTracker()

    assert tracker.fill_rate("nope") == 0.0
    assert tracker.impressions_per_hour("nope", now=1.0) == 0.0


def test_blended_fill_rate_moves_gradually():
    tracker = DemandTracker()
    tracker.set_fill_rate("seg", 0.50)

    tracker.blend_fill_rate("seg", 1.0, weight=0.2)

    # One hot slot must not reprice the whole segment.
    assert tracker.fill_rate("seg") == pytest.approx(0.60)


def test_blend_seeds_directly_when_segment_is_unknown():
    tracker = DemandTracker()

    tracker.blend_fill_rate("seg", 0.8)

    assert tracker.fill_rate("seg") == pytest.approx(0.8)
