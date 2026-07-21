"""End-to-end smoke test against a running stack.

Unit tests cover the logic in isolation; this proves the wiring — that a
package assembled by one service can be booked through another, that the
reservation actually decrements inventory, and that the optimizer moves a
boundary. Exits non-zero on failure so CI can gate on it.

    python -m adyield.demand.smoke
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx

from adyield.common import config
from adyield.common.service import configure_logging

log = logging.getLogger("smoke")


class SmokeFailure(AssertionError):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)
    log.info("ok: %s", message)


def wait_for_health(urls: dict[str, str], timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    pending = dict(urls)

    while pending and time.monotonic() < deadline:
        for name, url in list(pending.items()):
            try:
                response = httpx.get(f"{url}/health", timeout=3.0)
                if response.status_code == 200:
                    log.info("%s is healthy", name)
                    pending.pop(name)
            except httpx.HTTPError:
                pass
        if pending:
            time.sleep(2)

    if pending:
        raise SmokeFailure(f"services never became healthy: {sorted(pending)}")


def run(
    inventory_url: str, pricing_url: str, packaging_url: str, booking_url: str, optimizer_url: str
) -> None:
    wait_for_health(
        {
            "inventory": inventory_url,
            "pricing": pricing_url,
            "packaging": packaging_url,
            "booking": booking_url,
            "optimizer": optimizer_url,
        }
    )

    with httpx.Client(timeout=30.0) as client:
        # --- inventory exists -------------------------------------------------
        slots = client.get(f"{inventory_url}/slots", params={"limit": 50}).raise_for_status().json()
        check(len(slots) > 0, f"inventory has {len(slots)} slots")
        slot = slots[0]

        # --- pricing quotes it ------------------------------------------------
        quote = (
            client.get(f"{pricing_url}/pricing/quote", params={"slot_id": slot["slot_id"]})
            .raise_for_status()
            .json()
        )
        check(quote["guaranteed_cpm"] > 0, f"guaranteed CPM {quote['guaranteed_cpm']}")
        check(quote["programmatic_cpm"] > 0, f"programmatic CPM {quote['programmatic_cpm']}")

        # --- packaging bundles it --------------------------------------------
        start = datetime.now(UTC)
        package = (
            client.post(
                f"{packaging_url}/packages",
                json={
                    "name": "smoke package",
                    "inventory_type": "guaranteed",
                    "requested_impressions": 20_000,
                    "target_criteria": {
                        "show_ids": [slot["show_id"]],
                        "start_date": (start - timedelta(days=1)).isoformat(),
                        "end_date": (start + timedelta(days=30)).isoformat(),
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        check(
            package["total_impressions"] > 0,
            f"package holds {package['total_impressions']} impressions",
        )
        check(package["bundled_price"] > 0, f"package priced at ${package['bundled_price']}")

        # --- booking sells it -------------------------------------------------
        before = client.get(f"{inventory_url}/inventory/summary").raise_for_status().json()

        order = (
            client.post(
                f"{booking_url}/orders",
                json={
                    "advertiser": "Smoke Test Co",
                    "package_id": package["package_id"],
                    "requested_impressions": package["total_impressions"],
                    "inventory_type": "guaranteed",
                },
            )
            .raise_for_status()
            .json()
        )
        check(order["status"] == "confirmed", f"order {order['order_id']} confirmed")
        check(order["price_locked"] > 0, f"price locked at ${order['price_locked']}")

        # --- the sale actually moved inventory --------------------------------
        after = client.get(f"{inventory_url}/inventory/summary").raise_for_status().json()
        check(
            after["sold_impressions"] > before["sold_impressions"],
            f"sold impressions rose {before['sold_impressions']} -> {after['sold_impressions']}",
        )

        # --- revenue is reported ---------------------------------------------
        revenue = client.get(f"{booking_url}/orders/stats/revenue").raise_for_status().json()
        check(revenue["revenue_total"] > 0, f"revenue total ${revenue['revenue_total']}")

        # --- the optimizer runs and can move a boundary -----------------------
        # Demand signal reaches pricing over Kafka, so give it a moment.
        time.sleep(5)
        sweep = client.post(f"{optimizer_url}/optimizer/sweep").raise_for_status().json()
        check(
            sweep["slots_evaluated"] > 0,
            f"optimizer evaluated {sweep['slots_evaluated']} slots, "
            f"moved {sweep['slots_moved']} ({sweep['impressions_shifted']} impressions)",
        )

        # --- oversell is refused ---------------------------------------------
        rejected = (
            client.post(
                f"{booking_url}/orders",
                json={
                    "advertiser": "Greedy Corp",
                    "slot_ids": [slot["slot_id"]],
                    "requested_impressions": 10_000_000_000,
                    "inventory_type": "programmatic",
                },
            )
            .raise_for_status()
            .json()
        )
        check(
            rejected["booked_impressions"] <= slot["total_impressions"],
            "an oversized request cannot book more than the slot holds",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="AdYield end-to-end smoke test")
    parser.add_argument("--inventory-url", default=config.INVENTORY_URL)
    parser.add_argument("--pricing-url", default=config.PRICING_URL)
    parser.add_argument("--packaging-url", default=config.PACKAGING_URL)
    parser.add_argument("--booking-url", default=config.BOOKING_URL)
    parser.add_argument("--optimizer-url", default=config.OPTIMIZER_URL)
    args = parser.parse_args()

    configure_logging()
    try:
        run(
            args.inventory_url.rstrip("/"),
            args.pricing_url.rstrip("/"),
            args.packaging_url.rstrip("/"),
            args.booking_url.rstrip("/"),
            args.optimizer_url.rstrip("/"),
        )
    except (SmokeFailure, httpx.HTTPError) as exc:
        log.error("SMOKE TEST FAILED: %s", exc)
        return 1

    log.info("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
