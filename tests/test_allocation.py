from datetime import UTC, datetime, timedelta

import pytest

from adyield.common import allocation
from adyield.common.models import AdSlot, InventoryType, Quote, TargetCriteria
from adyield.packaging import builder

BASE = datetime(2026, 9, 1, 20, 0, tzinfo=UTC)


def slot(slot_id, *, guaranteed=600, programmatic=400, sold_g=0, sold_p=0, days=0, **kw):
    defaults = dict(
        show_id="show-a",
        device_type="ctv",
        region="us-east",
        content_category="general",
    )
    defaults.update(kw)
    return AdSlot(
        slot_id=slot_id,
        air_date=BASE + timedelta(days=days),
        break_number=1,
        duration_seconds=30,
        total_impressions=guaranteed + programmatic,
        impressions_reserved_guaranteed=guaranteed,
        impressions_available_programmatic=programmatic,
        impressions_sold_guaranteed=sold_g,
        impressions_sold_programmatic=sold_p,
        **defaults,
    )


def quote(slot_id, guaranteed_cpm=30.0, programmatic_cpm=40.0) -> Quote:
    return Quote(
        slot_id=slot_id,
        segment="ctv|us-east|general",
        base_cpm=35.0,
        guaranteed_cpm=guaranteed_cpm,
        programmatic_cpm=programmatic_cpm,
        demand_multiplier=1.0,
        applied=[],
    )


def quotes(*slot_ids, **kw) -> dict[str, Quote]:
    return {slot_id: quote(slot_id, **kw) for slot_id in slot_ids}


# --- selection --------------------------------------------------------------


def test_unbounded_request_takes_all_available_inventory():
    slots = [slot("a"), slot("b", days=1)]

    lines = allocation.select_inventory(slots, quotes("a", "b"), InventoryType.GUARANTEED)

    assert [(sid, imps) for sid, imps, _ in lines] == [("a", 600), ("b", 600)]


def test_request_is_capped_at_the_requested_impressions():
    slots = [slot("a"), slot("b", days=1)]

    lines = allocation.select_inventory(
        slots, quotes("a", "b"), InventoryType.GUARANTEED, requested_impressions=900
    )

    assert [(sid, imps) for sid, imps, _ in lines] == [("a", 600), ("b", 300)]


def test_near_term_slots_are_consumed_first():
    slots = [slot("later", days=10), slot("sooner", days=1)]

    lines = allocation.select_inventory(
        slots, quotes("later", "sooner"), InventoryType.GUARANTEED, requested_impressions=100
    )

    assert lines[0][0] == "sooner"


def test_sold_out_slots_are_skipped():
    slots = [slot("full", sold_g=600), slot("open", days=1)]

    lines = allocation.select_inventory(slots, quotes("full", "open"), InventoryType.GUARANTEED)

    assert [sid for sid, _, _ in lines] == ["open"]


def test_programmatic_request_uses_the_programmatic_bucket():
    lines = allocation.select_inventory([slot("a")], quotes("a"), InventoryType.PROGRAMMATIC)

    assert lines == [("a", 400, 40.0)]


def test_unpriceable_slots_are_excluded():
    slots = [slot("a"), slot("b", days=1)]

    lines = allocation.select_inventory(slots, quotes("a"), InventoryType.GUARANTEED)

    assert [sid for sid, _, _ in lines] == ["a"]


def test_demand_beyond_supply_returns_only_what_exists():
    lines = allocation.select_inventory(
        [slot("a")], quotes("a"), InventoryType.GUARANTEED, requested_impressions=10_000
    )

    assert lines == [("a", 600, 30.0)]


# --- pricing ----------------------------------------------------------------


def test_price_is_impressions_over_a_thousand_times_cpm():
    total, price, blended = allocation.price_lines([("a", 2000, 30.0)])

    assert total == 2000
    assert price == pytest.approx(60.0)
    assert blended == pytest.approx(30.0)


def test_blended_cpm_is_impression_weighted_not_averaged():
    # 9000 cheap impressions and 1000 expensive ones: the blend must sit near
    # the cheap rate, not at the midpoint of 10 and 100.
    total, price, blended = allocation.price_lines([("cheap", 9000, 10.0), ("pricey", 1000, 100.0)])

    assert total == 10_000
    assert price == pytest.approx(190.0)
    assert blended == pytest.approx(19.0)


def test_empty_selection_prices_to_zero():
    assert allocation.price_lines([]) == (0, 0.0, 0.0)


# --- targeting --------------------------------------------------------------


def test_empty_criteria_match_everything():
    assert builder.matches(slot("a"), TargetCriteria())


def test_criteria_are_combined_with_and():
    criteria = TargetCriteria(show_ids=["show-a"], regions=["us-west"])

    assert not builder.matches(slot("a", region="us-east"), criteria)


def test_device_and_category_filters_apply():
    criteria = TargetCriteria(device_types=["mobile"], content_categories=["sports"])

    assert builder.matches(slot("a", device_type="mobile", content_category="sports"), criteria)
    assert not builder.matches(slot("b", device_type="ctv", content_category="sports"), criteria)


def test_date_window_excludes_slots_outside_the_flight():
    criteria = TargetCriteria(
        start_date=BASE - timedelta(days=1), end_date=BASE + timedelta(days=2)
    )

    assert builder.matches(slot("inside", days=1), criteria)
    assert not builder.matches(slot("outside", days=30), criteria)
