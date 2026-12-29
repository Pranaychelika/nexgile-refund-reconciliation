"""FX rate lookup helper using exact date matching and Decimal arithmetic.

Fixes Phase 1 bugs:
- Removes the stale cached rate (2026-08-01 / hardcoded 1.0725 fallback).
- Looks up the exact transaction/settlement date rate from data/fx_rates.csv.
- Fails loudly (KeyError) if a required date rate is missing rather than silently drifting.
- Uses Decimal with ROUND_HALF_UP to eliminate binary floating-point rounding drift.
"""

from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


class FXRates:
    def __init__(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path)
        self._rates: dict[str, Decimal] = {}
        self._load()

    def _load(self) -> None:
        if not self.csv_path.exists():
            raise FileNotFoundError(f"FX rates file not found: {self.csv_path}")
        with self.csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                date_str = row["date"].strip()
                rate_val = Decimal(row["eur_usd_rate"].strip())
                if rate_val <= 0:
                    raise ValueError(f"Invalid FX rate for {date_str}: {rate_val}")
                self._rates[date_str] = rate_val
        if not self._rates:
            raise ValueError(f"FX rates file is empty: {self.csv_path}")

    def get_exact_rate(self, date_str: str, currency: str = "EUR") -> Decimal:
        if currency == "USD":
            return Decimal("1.0000")
        if currency != "EUR":
            raise ValueError(f"Unsupported currency: {currency}")
        key = date_str[:10]
        if key not in self._rates:
            raise KeyError(f"Missing EUR/USD FX rate for date {key}")
        return self._rates[key]

    def convert_to_usd_decimal(
        self,
        amount: Decimal | str | float,
        currency: str,
        date_str: str,
    ) -> tuple[Decimal, Decimal]:
        amt = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if currency == "USD":
            return Decimal("1.0000"), amt
        rate = self.get_exact_rate(date_str, currency)
        usd = (amt * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return rate, usd

    def get_rate(self, date_str: str, currency: str = "EUR") -> float:
        """Float-compatible wrapper kept for existing callers/tests."""
        return float(self.get_exact_rate(date_str, currency))

    def convert_to_usd(self, amount: Decimal | str | float, currency: str, date_str: str) -> tuple[float, float]:
        """Float-compatible wrapper kept for existing callers/tests."""
        rate, usd = self.convert_to_usd_decimal(amount, currency, date_str)
        return float(rate), float(usd)
