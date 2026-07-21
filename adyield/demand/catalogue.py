"""The fictional content catalogue and advertiser roster used for simulation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Show:
    show_id: str
    title: str
    content_category: str
    # Rough share of viewing by device; drives how slots are generated.
    device_mix: tuple[tuple[str, float], ...]
    breaks_per_episode: int
    base_audience: int


SHOWS: tuple[Show, ...] = (
    Show(
        "show-nebula",
        "Nebula Drift",
        "scifi",
        (("ctv", 0.70), ("mobile", 0.18), ("web", 0.12)),
        4,
        1_800_000,
    ),
    Show(
        "show-kitchen",
        "The Midnight Kitchen",
        "reality",
        (("ctv", 0.45), ("mobile", 0.40), ("web", 0.15)),
        5,
        900_000,
    ),
    Show(
        "show-derby",
        "Derby County",
        "sports",
        (("ctv", 0.60), ("mobile", 0.30), ("web", 0.10)),
        6,
        2_400_000,
    ),
    Show(
        "show-cold",
        "Cold Harbour",
        "drama",
        (("ctv", 0.65), ("mobile", 0.22), ("web", 0.13)),
        3,
        1_200_000,
    ),
    Show(
        "show-laugh",
        "Laugh Track",
        "comedy",
        (("ctv", 0.40), ("mobile", 0.45), ("web", 0.15)),
        4,
        600_000,
    ),
)

REGIONS: tuple[tuple[str, float], ...] = (
    ("us-east", 0.35),
    ("us-west", 0.25),
    ("emea", 0.25),
    ("apac", 0.15),
)

ADVERTISERS: tuple[str, ...] = (
    "Northwind Motors",
    "Yarrow Telecom",
    "Basalt Financial",
    "Ferngate Retail",
    "Kestrel Airlines",
    "Vellum Streaming",
    "Ora Beverages",
    "Lumen Fitness",
)

# Roughly the ordering seen in CTV: connected TV commands a premium, sports and
# premium drama command more than reality or comedy.
DEVICE_BASE_CPM: dict[str, float] = {"ctv": 42.0, "mobile": 18.0, "web": 14.0}

CATEGORY_MULTIPLIER: dict[str, float] = {
    "sports": 1.35,
    "drama": 1.15,
    "scifi": 1.10,
    "reality": 0.95,
    "comedy": 0.90,
}

REGION_MULTIPLIER: dict[str, float] = {
    "us-east": 1.15,
    "us-west": 1.10,
    "emea": 0.95,
    "apac": 0.80,
}


def base_cpm_for(device_type: str, region: str, content_category: str) -> float:
    return round(
        DEVICE_BASE_CPM.get(device_type, 20.0)
        * CATEGORY_MULTIPLIER.get(content_category, 1.0)
        * REGION_MULTIPLIER.get(region, 1.0),
        2,
    )
