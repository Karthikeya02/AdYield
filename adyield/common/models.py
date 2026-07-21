"""Shared domain models.

The invariant that ties the whole system together lives on AdSlot:

    impressions_reserved_guaranteed + impressions_available_programmatic
        == total_impressions

The Yield Optimizer moves that boundary; nothing else may.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DeviceType(StrEnum):
    CTV = "ctv"
    MOBILE = "mobile"
    WEB = "web"


class InventoryType(StrEnum):
    GUARANTEED = "guaranteed"
    PROGRAMMATIC = "programmatic"


class OrderStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


def segment_key(device_type: str, region: str, content_category: str) -> str:
    """Canonical rate-card / velocity key. Order matters — never reformat."""
    return f"{device_type}|{region}|{content_category}"


class AdSlot(BaseModel):
    slot_id: str
    show_id: str
    content_category: str = "general"
    air_date: datetime
    break_number: int = Field(ge=1)
    duration_seconds: int = Field(ge=1)
    device_type: DeviceType
    region: str

    total_impressions: int = Field(ge=0)
    impressions_reserved_guaranteed: int = Field(ge=0)
    impressions_available_programmatic: int = Field(ge=0)
    impressions_sold_guaranteed: int = Field(default=0, ge=0)
    impressions_sold_programmatic: int = Field(default=0, ge=0)

    # Denormalised for the segment-air_date GSI.
    segment: str = ""

    @model_validator(mode="after")
    def _check(self) -> AdSlot:
        allocated = self.impressions_reserved_guaranteed + self.impressions_available_programmatic
        if allocated != self.total_impressions:
            raise ValueError(
                f"allocation {allocated} != total_impressions {self.total_impressions}"
            )
        if self.impressions_sold_guaranteed > self.impressions_reserved_guaranteed:
            raise ValueError("guaranteed oversold")
        if self.impressions_sold_programmatic > self.impressions_available_programmatic:
            raise ValueError("programmatic oversold")
        if not self.segment:
            self.segment = segment_key(self.device_type, self.region, self.content_category)
        return self

    @property
    def guaranteed_remaining(self) -> int:
        return self.impressions_reserved_guaranteed - self.impressions_sold_guaranteed

    @property
    def programmatic_remaining(self) -> int:
        return self.impressions_available_programmatic - self.impressions_sold_programmatic

    @property
    def sold_total(self) -> int:
        return self.impressions_sold_guaranteed + self.impressions_sold_programmatic

    @property
    def fill_rate(self) -> float:
        if self.total_impressions == 0:
            return 0.0
        return self.sold_total / self.total_impressions


class AdSlotCreate(BaseModel):
    show_id: str
    air_date: datetime
    break_number: int = Field(ge=1)
    duration_seconds: int = Field(ge=1, default=30)
    device_type: DeviceType
    region: str
    content_category: str = "general"
    total_impressions: int = Field(ge=0)
    # Fraction of the slot initially held back for guaranteed deals.
    guaranteed_share: float = Field(default=0.6, ge=0.0, le=1.0)


class ReserveRequest(BaseModel):
    impressions: int = Field(ge=1)
    inventory_type: InventoryType
    order_id: str


class RateCard(BaseModel):
    segment: str
    base_cpm: float = Field(gt=0)
    # Multipliers applied to base_cpm; see pricing.engine.quote_cpm.
    prime_time_multiplier: float = 1.20
    weekend_multiplier: float = 1.10
    guaranteed_discount: float = 0.85
    floor_cpm: float = Field(default=5.0, gt=0)
    ceiling_cpm: float = Field(default=120.0, gt=0)


class Quote(BaseModel):
    slot_id: str
    segment: str
    base_cpm: float
    guaranteed_cpm: float
    programmatic_cpm: float
    demand_multiplier: float
    applied: list[str]


class TargetCriteria(BaseModel):
    show_ids: list[str] = Field(default_factory=list)
    device_types: list[DeviceType] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    content_categories: list[str] = Field(default_factory=list)
    start_date: datetime | None = None
    end_date: datetime | None = None


class PackageCreate(BaseModel):
    name: str
    target_criteria: TargetCriteria
    inventory_type: InventoryType = InventoryType.GUARANTEED
    # Cap on how many matching impressions the package sells.
    requested_impressions: int | None = Field(default=None, ge=1)


class Package(BaseModel):
    package_id: str
    name: str
    target_criteria: TargetCriteria
    inventory_type: InventoryType
    slot_ids: list[str]
    total_impressions: int
    blended_cpm: float
    bundled_price: float
    created_at: datetime


class OrderCreate(BaseModel):
    advertiser: str
    package_id: str | None = None
    slot_ids: list[str] = Field(default_factory=list)
    requested_impressions: int = Field(ge=1)
    inventory_type: InventoryType = InventoryType.GUARANTEED

    @model_validator(mode="after")
    def _one_target(self) -> OrderCreate:
        if bool(self.package_id) == bool(self.slot_ids):
            raise ValueError("supply exactly one of package_id or slot_ids")
        return self


class OrderLine(BaseModel):
    slot_id: str
    impressions: int
    cpm: float


class Order(BaseModel):
    order_id: str
    advertiser: str
    package_id: str | None
    lines: list[OrderLine]
    booked_impressions: int
    price_locked: float
    inventory_type: InventoryType
    status: OrderStatus
    created_at: datetime
    reason: str | None = None


class Allocation(BaseModel):
    """Result of one optimizer pass over a single slot."""

    slot_id: str
    previous_guaranteed: int
    new_guaranteed: int
    delta: int
    direction: Literal["to_guaranteed", "to_programmatic", "hold"]
    expected_revenue_guaranteed: float
    expected_revenue_programmatic: float
    fill_probability: float
    urgency: float
