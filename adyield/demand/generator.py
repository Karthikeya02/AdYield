"""Simulated advertiser demand.

Fires randomized buying activity at the platform on a timer so the system has
live traffic to demo and the Yield Optimizer has a real signal to react to.

Two buying behaviours, mirroring how ad inventory is actually transacted:

* **Package buys** — an advertiser describes what they want (shows, devices,
  regions, flight dates), Packaging assembles and prices a bundle, and the
  advertiser books it. This is the guaranteed/upfront path.
* **Spot buys** — an advertiser grabs specific slots on short notice. This is
  the programmatic path, and it is what makes the programmatic bucket's fill
  probability move.

Demand is not uniform: a randomly chosen "hot" segment gets several times the
normal traffic, so the dynamic pricing and yield logic have something to
actually respond to.

    python -m adyield.demand.generator --rate 4
"""

from __future__ import annotations

import argparse
import logging
import random
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx

from adyield.common import config
from adyield.common.clients import BookingClient, InventoryClient, PackagingClient
from adyield.common.service import configure_logging
from adyield.demand import catalogue

log = logging.getLogger("demand")

PACKAGE_BUY_PROBABILITY = 0.35
HOT_SEGMENT_WEIGHT = 5


class DemandSimulator:
    def __init__(
        self,
        rate_per_minute: float,
        inventory_url: str,
        packaging_url: str,
        booking_url: str,
        seed: int | None = None,
    ) -> None:
        self.rate = rate_per_minute
        self.inventory = InventoryClient(inventory_url)
        self.packaging = PackagingClient(packaging_url)
        self.booking = BookingClient(booking_url)
        self.random = random.Random(seed)
        self.stats = {"attempted": 0, "confirmed": 0, "rejected": 0, "errors": 0}

        # The segment everybody wants this run. Rotated periodically so the
        # optimizer sees demand move, not just demand exist.
        self.hot_device = self.random.choice(["ctv", "mobile"])
        self.hot_region = self.random.choice([r for r, _ in catalogue.REGIONS])
        self.started = time.time()

    # --- buying behaviours --------------------------------------------------

    def package_buy(self) -> None:
        show = self._pick_show()
        device_type, region = self._pick_segment()
        start = datetime.now(UTC) + timedelta(days=self.random.randint(1, 5))
        end = start + timedelta(days=self.random.randint(3, 12))
        advertiser = self.random.choice(catalogue.ADVERTISERS)

        payload = {
            "name": f"{show.title} {device_type.upper()} {start:%b} flight",
            "inventory_type": "guaranteed",
            "requested_impressions": self.random.randrange(50_000, 400_000, 10_000),
            "target_criteria": {
                "show_ids": [show.show_id],
                "device_types": [device_type],
                "regions": [region],
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            },
        }

        try:
            package = self.packaging.create(payload)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (404, 409):
                return  # nothing matched; a real buyer would just move on
            self.stats["errors"] += 1
            return
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1
            return

        self._place_order(
            {
                "advertiser": advertiser,
                "package_id": package["package_id"],
                "requested_impressions": package["total_impressions"],
                "inventory_type": "guaranteed",
            }
        )

    def spot_buy(self) -> None:
        device_type, region = self._pick_segment()
        try:
            slots = self.inventory.list_slots(device_type=device_type, region=region, limit=40)
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1
            return

        open_slots = [s for s in slots if _programmatic_remaining(s) > 0]
        if not open_slots:
            return

        chosen = self.random.sample(open_slots, k=min(len(open_slots), self.random.randint(1, 4)))
        capacity = sum(_programmatic_remaining(s) for s in chosen)
        if capacity <= 0:
            return

        self._place_order(
            {
                "advertiser": self.random.choice(catalogue.ADVERTISERS),
                "slot_ids": [s["slot_id"] for s in chosen],
                # Buyers routinely ask for more than is left; the rejection
                # path matters as much as the happy path.
                "requested_impressions": max(1000, int(capacity * self.random.uniform(0.2, 1.3))),
                "inventory_type": "programmatic",
            }
        )

    # --- helpers ------------------------------------------------------------

    def _place_order(self, payload: dict) -> None:
        self.stats["attempted"] += 1
        try:
            order = self.booking.create_order(payload)
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1
            return

        if order["status"] == "confirmed":
            self.stats["confirmed"] += 1
            log.info(
                "%s booked %s impressions for $%s (%s)",
                order["advertiser"],
                f"{order['booked_impressions']:,}",
                f"{order['price_locked']:,.2f}",
                order["inventory_type"],
            )
        else:
            self.stats["rejected"] += 1
            log.info("order rejected: %s", order.get("reason"))

    def _pick_show(self) -> catalogue.Show:
        return self.random.choice(catalogue.SHOWS)

    def _pick_segment(self) -> tuple[str, str]:
        """Weighted pick, so one segment runs hot and the rest stay normal."""
        if self.random.randint(1, HOT_SEGMENT_WEIGHT) > 1:
            return self.hot_device, self.hot_region
        device_type = self.random.choice(["ctv", "mobile", "web"])
        region = self.random.choices(
            [r for r, _ in catalogue.REGIONS],
            weights=[w for _, w in catalogue.REGIONS],
        )[0]
        return device_type, region

    def _rotate_hot_segment(self) -> None:
        self.hot_device = self.random.choice(["ctv", "mobile", "web"])
        self.hot_region = self.random.choice([r for r, _ in catalogue.REGIONS])
        log.info("demand shifted to %s / %s", self.hot_device, self.hot_region)

    # --- loop ---------------------------------------------------------------

    def tick(self) -> None:
        if self.random.random() < PACKAGE_BUY_PROBABILITY:
            self.package_buy()
        else:
            self.spot_buy()

    def run(self, rotate_every: float = 300.0) -> None:
        log.info(
            "demand generator running at ~%.1f orders/min, hot segment %s/%s",
            self.rate,
            self.hot_device,
            self.hot_region,
        )
        last_rotation = time.time()

        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the simulator must never die
                log.exception("tick failed")
                self.stats["errors"] += 1

            if time.time() - last_rotation > rotate_every:
                self._rotate_hot_segment()
                last_rotation = time.time()

            # Exponential gaps approximate a Poisson arrival process, which
            # gives bursty traffic rather than an unrealistic metronome.
            time.sleep(self.random.expovariate(self.rate / 60.0))


def _programmatic_remaining(slot: dict) -> int:
    return int(slot.get("impressions_available_programmatic", 0)) - int(
        slot.get("impressions_sold_programmatic", 0)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate advertiser demand")
    parser.add_argument("--rate", type=float, default=6.0, help="orders per minute")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--inventory-url", default=config.INVENTORY_URL)
    parser.add_argument("--packaging-url", default=config.PACKAGING_URL)
    parser.add_argument("--booking-url", default=config.BOOKING_URL)
    args = parser.parse_args()

    configure_logging()
    DemandSimulator(
        args.rate, args.inventory_url, args.packaging_url, args.booking_url, args.seed
    ).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
