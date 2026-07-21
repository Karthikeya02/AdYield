"""Slot persistence.

All mutation goes through conditional DynamoDB updates so that two concurrent
bookings for the last impressions of a slot cannot both succeed. The Inventory
Service is the only writer of slot records in the system.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from adyield.common import db
from adyield.common.models import (
    AdSlot,
    AdSlotCreate,
    InventoryType,
    segment_key,
)

log = logging.getLogger(__name__)


class OversoldError(RuntimeError):
    """Raised when a reserve would exceed the remaining impressions."""


class SlotNotFound(LookupError):
    pass


def _slot_id(payload: AdSlotCreate) -> str:
    return f"slot-{uuid.uuid4().hex[:12]}"


def create_slot(payload: AdSlotCreate) -> AdSlot:
    guaranteed = int(payload.total_impressions * payload.guaranteed_share)
    slot = AdSlot(
        slot_id=_slot_id(payload),
        show_id=payload.show_id,
        content_category=payload.content_category,
        air_date=payload.air_date,
        break_number=payload.break_number,
        duration_seconds=payload.duration_seconds,
        device_type=payload.device_type,
        region=payload.region,
        total_impressions=payload.total_impressions,
        impressions_reserved_guaranteed=guaranteed,
        impressions_available_programmatic=payload.total_impressions - guaranteed,
        segment=segment_key(payload.device_type, payload.region, payload.content_category),
    )
    db.table(db.SLOTS).put_item(Item=db.to_item(slot.model_dump(mode="json")))
    return slot


def get_slot(slot_id: str) -> AdSlot:
    item = db.table(db.SLOTS).get_item(Key={"slot_id": slot_id}).get("Item")
    if not item:
        raise SlotNotFound(slot_id)
    return AdSlot(**db.from_item(item))


def list_slots(
    *,
    show_id: str | None = None,
    device_type: str | None = None,
    region: str | None = None,
    content_category: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    limit: int | None = None,
) -> list[AdSlot]:
    """Query a GSI when the filters allow it, otherwise fall back to a scan."""
    items: list[dict]

    if show_id:
        items = _query_index("show_id-air_date-index", "show_id", show_id, start_date, end_date)
    elif device_type and region:
        segment = segment_key(device_type, region, content_category or "general")
        items = _query_index("segment-air_date-index", "segment", segment, start_date, end_date)
    else:
        items = db.scan_all(db.SLOTS)

    slots = [AdSlot(**item) for item in items]

    def matches(slot: AdSlot) -> bool:
        if show_id and slot.show_id != show_id:
            return False
        if device_type and slot.device_type != device_type:
            return False
        if region and slot.region != region:
            return False
        if content_category and slot.content_category != content_category:
            return False
        if start_date and slot.air_date < start_date:
            return False
        if end_date and slot.air_date > end_date:
            return False
        return True

    slots = [s for s in slots if matches(s)]
    slots.sort(key=lambda s: (s.air_date, s.break_number))
    return slots[:limit] if limit else slots


def _query_index(
    index: str,
    key_name: str,
    key_value: str,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[dict]:
    condition = Key(key_name).eq(key_value)
    if start_date and end_date:
        condition = condition & Key("air_date").between(
            start_date.isoformat(), end_date.isoformat()
        )
    elif start_date:
        condition = condition & Key("air_date").gte(start_date.isoformat())
    elif end_date:
        condition = condition & Key("air_date").lte(end_date.isoformat())

    table = db.table(db.SLOTS)
    response = table.query(IndexName=index, KeyConditionExpression=condition)
    items = response.get("Items", [])
    while "LastEvaluatedKey" in response:
        response = table.query(
            IndexName=index,
            KeyConditionExpression=condition,
            ExclusiveStartKey=response["LastEvaluatedKey"],
        )
        items.extend(response.get("Items", []))
    return db.from_item(items)


RESERVE_ATTEMPTS = 5


def reserve(slot_id: str, impressions: int, inventory_type: InventoryType) -> AdSlot:
    """Atomically move impressions from available to sold.

    DynamoDB condition expressions cannot do arithmetic on attributes, so
    `sold + n <= capacity` is not directly expressible. Instead the current
    capacity is read, the bound is precomputed, and the write is conditioned on
    *both* the sold ceiling and the capacity being unchanged. If the optimizer
    moved the boundary in between, the condition fails and we retry against
    fresh state rather than overselling.
    """
    if inventory_type is InventoryType.GUARANTEED:
        sold_attr, capacity_attr = (
            "impressions_sold_guaranteed",
            "impressions_reserved_guaranteed",
        )
    else:
        sold_attr, capacity_attr = (
            "impressions_sold_programmatic",
            "impressions_available_programmatic",
        )

    for attempt in range(RESERVE_ATTEMPTS):
        slot = get_slot(slot_id)
        capacity = getattr(slot, capacity_attr)
        max_sold_before = capacity - impressions
        if getattr(slot, sold_attr) > max_sold_before:
            raise OversoldError(
                f"{slot_id}: only {capacity - getattr(slot, sold_attr)} "
                f"{inventory_type} impressions remain, requested {impressions}"
            )

        try:
            result = db.table(db.SLOTS).update_item(
                Key={"slot_id": slot_id},
                UpdateExpression=f"SET {sold_attr} = {sold_attr} + :n",
                ConditionExpression=Attr(sold_attr).lte(max_sold_before)
                & Attr(capacity_attr).eq(capacity),
                ExpressionAttributeValues={":n": impressions},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            log.info("reserve contention on %s (attempt %d)", slot_id, attempt + 1)
            continue

        return AdSlot(**db.from_item(result["Attributes"]))

    raise OversoldError(f"{slot_id}: too much contention, giving up")


def release(slot_id: str, impressions: int, inventory_type: InventoryType) -> AdSlot:
    """Undo a reservation (order rejected downstream)."""
    sold_attr = (
        "impressions_sold_guaranteed"
        if inventory_type is InventoryType.GUARANTEED
        else "impressions_sold_programmatic"
    )
    result = db.table(db.SLOTS).update_item(
        Key={"slot_id": slot_id},
        UpdateExpression=f"SET {sold_attr} = {sold_attr} - :n",
        ConditionExpression=Attr(sold_attr).gte(impressions),
        ExpressionAttributeValues={":n": impressions},
        ReturnValues="ALL_NEW",
    )
    return AdSlot(**db.from_item(result["Attributes"]))


def set_allocation(slot_id: str, new_guaranteed: int) -> AdSlot:
    """Move the guaranteed/programmatic boundary (Yield Optimizer only).

    Guarded so the boundary can never cut below what is already sold on either
    side, whatever the optimizer computed from a slightly stale read.
    """
    slot = get_slot(slot_id)
    lower = slot.impressions_sold_guaranteed
    upper = slot.total_impressions - slot.impressions_sold_programmatic
    clamped = max(lower, min(new_guaranteed, upper))

    result = db.table(db.SLOTS).update_item(
        Key={"slot_id": slot_id},
        UpdateExpression=(
            "SET impressions_reserved_guaranteed = :g, " "impressions_available_programmatic = :p"
        ),
        ConditionExpression=Attr("impressions_sold_guaranteed").lte(clamped)
        & Attr("impressions_sold_programmatic").lte(slot.total_impressions - clamped),
        ExpressionAttributeValues={
            ":g": clamped,
            ":p": slot.total_impressions - clamped,
        },
        ReturnValues="ALL_NEW",
    )
    return AdSlot(**db.from_item(result["Attributes"]))


def availability(slot: AdSlot) -> dict:
    now = datetime.now(UTC)
    air = slot.air_date if slot.air_date.tzinfo else slot.air_date.replace(tzinfo=UTC)
    return {
        "slot_id": slot.slot_id,
        "segment": slot.segment,
        "air_date": slot.air_date,
        "hours_to_air": max(0.0, (air - now).total_seconds() / 3600),
        "total_impressions": slot.total_impressions,
        "guaranteed_capacity": slot.impressions_reserved_guaranteed,
        "guaranteed_remaining": slot.guaranteed_remaining,
        "programmatic_capacity": slot.impressions_available_programmatic,
        "programmatic_remaining": slot.programmatic_remaining,
        "sold_total": slot.sold_total,
        "fill_rate": round(slot.fill_rate, 4),
    }
