"""Per-segment demand signal, maintained from the Kafka event stream.

Two things are tracked:

* **velocity** — impressions booked per hour inside a rolling window. Feeds the
  Yield Optimizer's fill-probability estimate.
* **fill rate** — how full the segment's inventory currently is. Feeds the
  dynamic price multiplier.

Fill rate is seeded from the Inventory Service at startup and then kept current
from events, so the pricing service stays responsive without polling.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque

from adyield.common import config

log = logging.getLogger(__name__)


class DemandTracker:
    def __init__(self, window_seconds: int = config.VELOCITY_WINDOW_SECONDS) -> None:
        self.window = window_seconds
        self._lock = threading.Lock()
        self._bookings: dict[str, deque[tuple[float, int]]] = defaultdict(deque)
        self._fill_rates: dict[str, float] = {}

    # --- writes -------------------------------------------------------------

    def record_booking(self, segment: str, impressions: int, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        with self._lock:
            window = self._bookings[segment]
            window.append((now, impressions))
            self._evict(window, now)

    def set_fill_rate(self, segment: str, fill_rate: float) -> None:
        with self._lock:
            self._fill_rates[segment] = max(0.0, min(1.0, fill_rate))

    def blend_fill_rate(self, segment: str, fill_rate: float, weight: float = 0.2) -> None:
        """Nudge the segment fill rate toward a single slot's observed value.

        Events arrive per slot, but pricing is per segment, so each event only
        moves the aggregate a little. Without this smoothing one small slot
        filling up would reprice the whole segment.
        """
        with self._lock:
            current = self._fill_rates.get(segment)
            blended = fill_rate if current is None else current * (1 - weight) + fill_rate * weight
            self._fill_rates[segment] = max(0.0, min(1.0, blended))

    # --- reads --------------------------------------------------------------

    def fill_rate(self, segment: str) -> float:
        with self._lock:
            return self._fill_rates.get(segment, 0.0)

    def impressions_per_hour(self, segment: str, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        with self._lock:
            window = self._bookings[segment]
            self._evict(window, now)
            total = sum(impressions for _, impressions in window)
        return total * 3600 / self.window

    def snapshot(self, now: float | None = None) -> list[dict]:
        now = now if now is not None else time.time()
        with self._lock:
            segments = set(self._fill_rates) | set(self._bookings)
        return sorted(
            (
                {
                    "segment": segment,
                    "fill_rate": round(self.fill_rate(segment), 4),
                    "impressions_per_hour": round(self.impressions_per_hour(segment, now), 1),
                }
                for segment in segments
            ),
            key=lambda entry: entry["segment"],
        )

    def _evict(self, window: deque[tuple[float, int]], now: float) -> None:
        cutoff = now - self.window
        while window and window[0][0] < cutoff:
            window.popleft()


tracker = DemandTracker()
