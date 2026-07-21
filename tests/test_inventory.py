from datetime import UTC, datetime, timedelta

import pytest

from adyield.common.models import AdSlotCreate, InventoryType
from adyield.inventory import repository as repo

AIR = datetime(2026, 8, 1, 20, 0, tzinfo=UTC)


def make(**overrides) -> AdSlotCreate:
    base = dict(
        show_id="show-stranger",
        air_date=AIR,
        break_number=1,
        device_type="ctv",
        region="us-east",
        total_impressions=1000,
        guaranteed_share=0.6,
    )
    base.update(overrides)
    return AdSlotCreate(**base)


def test_create_splits_inventory_and_holds_invariant(dynamo):
    slot = repo.create_slot(make())

    assert slot.impressions_reserved_guaranteed == 600
    assert slot.impressions_available_programmatic == 400
    assert slot.segment == "ctv|us-east|general"
    assert slot.fill_rate == 0.0


def test_reserve_moves_impressions_to_sold(dynamo):
    slot = repo.create_slot(make())

    updated = repo.reserve(slot.slot_id, 250, InventoryType.GUARANTEED)

    assert updated.impressions_sold_guaranteed == 250
    assert updated.guaranteed_remaining == 350
    assert updated.programmatic_remaining == 400
    assert updated.fill_rate == 0.25


def test_reserve_beyond_capacity_is_rejected(dynamo):
    slot = repo.create_slot(make())
    repo.reserve(slot.slot_id, 600, InventoryType.GUARANTEED)

    with pytest.raises(repo.OversoldError):
        repo.reserve(slot.slot_id, 1, InventoryType.GUARANTEED)

    # The programmatic bucket is unaffected by a full guaranteed bucket.
    assert repo.reserve(slot.slot_id, 400, InventoryType.PROGRAMMATIC).fill_rate == 1.0


def test_reserve_does_not_borrow_across_buckets(dynamo):
    slot = repo.create_slot(make())

    with pytest.raises(repo.OversoldError):
        repo.reserve(slot.slot_id, 700, InventoryType.GUARANTEED)

    assert repo.get_slot(slot.slot_id).impressions_sold_guaranteed == 0


def test_release_returns_impressions(dynamo):
    slot = repo.create_slot(make())
    repo.reserve(slot.slot_id, 300, InventoryType.PROGRAMMATIC)

    updated = repo.release(slot.slot_id, 300, InventoryType.PROGRAMMATIC)

    assert updated.impressions_sold_programmatic == 0


def test_set_allocation_moves_the_boundary(dynamo):
    slot = repo.create_slot(make())

    updated = repo.set_allocation(slot.slot_id, 300)

    assert updated.impressions_reserved_guaranteed == 300
    assert updated.impressions_available_programmatic == 700


def test_set_allocation_cannot_cut_below_sold(dynamo):
    slot = repo.create_slot(make())
    repo.reserve(slot.slot_id, 500, InventoryType.GUARANTEED)

    # Optimizer wants only 100 guaranteed, but 500 are already sold there.
    updated = repo.set_allocation(slot.slot_id, 100)

    assert updated.impressions_reserved_guaranteed == 500
    assert updated.impressions_available_programmatic == 500


def test_set_allocation_respects_programmatic_sales(dynamo):
    slot = repo.create_slot(make())
    repo.reserve(slot.slot_id, 400, InventoryType.PROGRAMMATIC)

    updated = repo.set_allocation(slot.slot_id, 900)

    assert updated.impressions_reserved_guaranteed == 600
    assert updated.impressions_available_programmatic == 400


def test_list_slots_filters_by_show(dynamo):
    repo.create_slot(make(show_id="show-a"))
    repo.create_slot(make(show_id="show-b"))
    repo.create_slot(make(show_id="show-a", break_number=2))

    assert len(repo.list_slots(show_id="show-a")) == 2
    assert len(repo.list_slots()) == 3


def test_list_slots_filters_by_segment_and_date(dynamo):
    repo.create_slot(make(device_type="ctv", region="us-east"))
    repo.create_slot(make(device_type="mobile", region="us-east"))
    repo.create_slot(make(device_type="ctv", region="us-east", air_date=AIR + timedelta(days=30)))

    ctv = repo.list_slots(device_type="ctv", region="us-east")
    assert len(ctv) == 2

    window = repo.list_slots(
        device_type="ctv",
        region="us-east",
        start_date=AIR - timedelta(days=1),
        end_date=AIR + timedelta(days=1),
    )
    assert len(window) == 1


def test_availability_reports_hours_to_air(dynamo):
    future = datetime.now(UTC) + timedelta(hours=48)
    slot = repo.create_slot(make(air_date=future))

    snapshot = repo.availability(slot)

    assert 47 < snapshot["hours_to_air"] < 49
    assert snapshot["guaranteed_remaining"] == 600
