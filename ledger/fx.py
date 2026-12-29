"""FX rate lookup helper.

Baseline implementation (contains intentional bugs to be investigated in Phase 2):
- Caches a single stale rate loaded from the earliest row (2026-08-01) or hardcoded fallback 1.0725.
- Uses binary floating-point arithmetic instead of Decimal.
"""

from __future__ import annotations

import csv
from pathlib import Path

STALE_FALLBACK_RATE = 1.0725


class FXRates:
    def __init__(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path)
        self._rates: dict[str, float] = {}
        self._cached_rate: float | None = None
        self._load()

    def _load(self) -> None:
        if not self.csv_path.exists():
            self._cached_rate = STALE_FALLBACK_RATE
            return
        with self.csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                rate_val = float(row["eur_usd_rate"])
                self._rates[row["date"]] = rate_val
                # BUG: stores the earliest rate as the global cached rate
                if self._cached_rate is None:
                    self._cached_rate = rate_val
        if self._cached_rate is None:
            self._cached_rate = STALE_FALLBACK_RATE

    def get_rate(self, date_str: str, currency: str = "EUR") -> float:
        if currency == "USD":
            return 1.0
        # BUG: ignores date_str and always returns the stale cached rate (2026-08-01)
        return self._cached_rate if self._cached_rate is not None else STALE_FALLBACK_RATE

    def convert_to_usd(self, amount: float, currency: str, date_str: str) -> tuple[float, float]:
        if currency == "USD":
            return 1.0, round(float(amount), 2)
        rate = self.get_rate(date_str, currency)
        # BUG: float rounding drift and stale rate
        return rate, round(float(amount) * rate, 2)
