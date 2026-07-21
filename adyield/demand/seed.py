"""Populate the platform with a content schedule and rate cards.

Idempotent by intent: run it once against a fresh stack. Running it twice
creates a second schedule rather than replacing the first.

    python -m adyield.demand.seed --days 21
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta

import httpx

from adyield.common import config
from adyield.common.clients import InventoryClient
from adyield.common.models import RateCard, segment_key
from adyield.common.service import configure_logging
from adyield.demand import catalogue

log = logging.getLogger("seed")

# Episodes air in the evening; break sizes taper through the episode.
AIR_HOURS = (19, 20, 21, 22)


def build_slots(days: int, start: datetime) -> list[dict]:
    slots: list[dict] = []

    for day_offset in range(days):
        air_day = start + timedelta(days=day_offset)

        for index, show in enumerate(catalogue.SHOWS):
            hour = AIR_HOURS[index % len(AIR_HOURS)]
            air_date = air_day.replace(hour=hour, minute=0, second=0, microsecond=0)

            for break_number in range(1, show.breaks_per_episode + 1):
                for device_type, device_share in show.device_mix:
                    for region, region_share in catalogue.REGIONS:
                        # Later breaks lose audience to drop-off.
                        retention = 1.0 - 0.06 * (break_number - 1)
                        impressions = int(
                            show.base_audience * device_share * region_share * retention
                        )
                        if impressions < 1000:
                            continue

                        slots.append(
                            {
                                "show_id": show.show_id,
                                "air_date": air_date.isoformat(),
                                "break_number": break_number,
                                "duration_seconds": 30,
                                "device_type": device_type,
                                "region": region,
                                "content_category": show.content_category,
                                "total_impressions": impressions,
                                # Start weighted to guaranteed; the Yield
                                # Optimizer moves it from here.
                                "guaranteed_share": 0.65,
                            }
                        )

    return slots


def build_rate_cards() -> list[RateCard]:
    cards: list[RateCard] = []
    seen: set[str] = set()

    for show in catalogue.SHOWS:
        for device_type, _ in show.device_mix:
            for region, _ in catalogue.REGIONS:
                segment = segment_key(device_type, region, show.content_category)
                if segment in seen:
                    continue
                seen.add(segment)

                base = catalogue.base_cpm_for(device_type, region, show.content_category)
                cards.append(
                    RateCard(
                        segment=segment,
                        base_cpm=base,
                        floor_cpm=round(base * 0.45, 2),
                        ceiling_cpm=round(base * 2.2, 2),
                    )
                )

    return cards


def seed(days: int, inventory_url: str, pricing_url: str) -> tuple[int, int]:
    inventory = InventoryClient(inventory_url)
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)

    cards = build_rate_cards()
    with httpx.Client(timeout=10.0) as client:
        for card in cards:
            response = client.put(
                f"{pricing_url.rstrip('/')}/rate-cards", json=card.model_dump(mode="json")
            )
            response.raise_for_status()
    log.info("seeded %d rate cards", len(cards))

    slots = build_slots(days, start)
    created = 0
    with httpx.Client(timeout=10.0) as client:
        for payload in slots:
            response = client.post(f"{inventory.base}/slots", json=payload)
            if response.status_code >= 400:
                log.warning("slot rejected: %s", response.text[:200])
                continue
            created += 1
            if created % 100 == 0:
                log.info("created %d/%d slots", created, len(slots))

    log.info("seeded %d slots across %d days", created, days)
    return created, len(cards)


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed AdYield inventory and rate cards")
    parser.add_argument("--days", type=int, default=14, help="days of schedule to create")
    parser.add_argument("--inventory-url", default=config.INVENTORY_URL)
    parser.add_argument("--pricing-url", default=config.PRICING_URL)
    args = parser.parse_args()

    configure_logging()
    slots, cards = seed(args.days, args.inventory_url, args.pricing_url)
    print(f"seeded {slots} slots and {cards} rate cards")
    return 0


if __name__ == "__main__":
    sys.exit(main())
