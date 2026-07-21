"""Thin HTTP clients for service-to-service calls.

Deliberately minimal: a shared timeout, one retry on connect errors (services
come up in arbitrary order under Compose), and no response caching so callers
always reason about fresh inventory.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from adyield.common import config

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(5.0, connect=3.0)


def _request(method: str, url: str, **kwargs) -> Any:
    last: Exception | None = None
    for _ in range(2):
        try:
            with httpx.Client(timeout=TIMEOUT) as client:
                response = client.request(method, url, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError:
            raise
        except httpx.HTTPError as exc:
            last = exc
    raise RuntimeError(f"{method} {url} failed: {last}") from last


class InventoryClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or config.INVENTORY_URL).rstrip("/")

    def list_slots(self, **params) -> list[dict]:
        clean = {k: v for k, v in params.items() if v not in (None, [], "")}
        return _request("GET", f"{self.base}/slots", params=clean)

    def get_slot(self, slot_id: str) -> dict:
        return _request("GET", f"{self.base}/slots/{slot_id}")

    def availability(self, slot_id: str) -> dict:
        return _request("GET", f"{self.base}/slots/{slot_id}/availability")

    def summary(self) -> dict:
        return _request("GET", f"{self.base}/inventory/summary")

    def utilization(self) -> list[dict]:
        return _request("GET", f"{self.base}/inventory/utilization")

    def reserve(self, slot_id: str, impressions: int, inventory_type: str, order_id: str) -> dict:
        return _request(
            "PATCH",
            f"{self.base}/slots/{slot_id}/reserve",
            json={
                "impressions": impressions,
                "inventory_type": inventory_type,
                "order_id": order_id,
            },
        )

    def release(self, slot_id: str, impressions: int, inventory_type: str, order_id: str) -> dict:
        return _request(
            "PATCH",
            f"{self.base}/slots/{slot_id}/release",
            json={
                "impressions": impressions,
                "inventory_type": inventory_type,
                "order_id": order_id,
            },
        )

    def set_allocation(self, slot_id: str, guaranteed_impressions: int) -> dict:
        return _request(
            "PATCH",
            f"{self.base}/slots/{slot_id}/allocation",
            params={"guaranteed_impressions": guaranteed_impressions},
        )


class PricingClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or config.PRICING_URL).rstrip("/")

    def quote(self, slot_id: str) -> dict:
        return _request("GET", f"{self.base}/pricing/quote", params={"slot_id": slot_id})

    def demand(self, segment: str) -> dict:
        return _request("GET", f"{self.base}/pricing/demand", params={"segment": segment})

    def segments(self) -> list[dict]:
        return _request("GET", f"{self.base}/pricing/segments")

    def demand_all(self) -> list[dict]:
        """Every segment's demand signal in one call."""
        return _request("GET", f"{self.base}/pricing/demand/all")

    def quotes(self, **params) -> list[dict]:
        """Bulk quotes. Far cheaper than a quote call per slot on a sweep."""
        clean = {k: v for k, v in params.items() if v not in (None, "", [])}
        return _request("GET", f"{self.base}/pricing/quotes", params=clean)


class PackagingClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or config.PACKAGING_URL).rstrip("/")

    def create(self, payload: dict) -> dict:
        return _request("POST", f"{self.base}/packages", json=payload)

    def get(self, package_id: str) -> dict:
        return _request("GET", f"{self.base}/packages/{package_id}")

    def availability(self, package_id: str) -> dict:
        return _request("GET", f"{self.base}/packages/{package_id}/availability")

    def list(self) -> list[dict]:
        return _request("GET", f"{self.base}/packages")


class BookingClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or config.BOOKING_URL).rstrip("/")

    def create_order(self, payload: dict) -> dict:
        return _request("POST", f"{self.base}/orders", json=payload)

    def revenue(self) -> dict:
        return _request("GET", f"{self.base}/orders/stats/revenue")


class OptimizerClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or config.OPTIMIZER_URL).rstrip("/")

    def decisions(self, limit: int = 25) -> list[dict]:
        return _request("GET", f"{self.base}/optimizer/decisions", params={"limit": limit})

    def stats(self) -> dict:
        return _request("GET", f"{self.base}/optimizer/stats")
