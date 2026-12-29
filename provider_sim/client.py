"""Simulated payment provider with configurable failure injection.

Supports:
- timeout_rate: provider processes and settles the refund, then raises TimeoutError to caller.
- slow_rate / slow_delay_s: provider pauses before responding.
- crash_rate: provider processes and settles the refund, then raises WorkerCrashError
  simulating a worker crash before the ledger commit.
- idempotency_key support (available on the provider API, though baseline worker ignores it).
- get_refund_status(idempotency_key): reconciliation lookup (ignored by baseline worker).
"""

from __future__ import annotations

import random
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from ledger.fx import FXRates


class ProviderTimeoutError(TimeoutError):
    """Raised when the provider response times out AFTER charging/settling."""


class SimulatedWorkerCrash(RuntimeError):
    """Raised to simulate a worker crashing immediately after the provider settled."""


class PaymentProviderSim:
    def __init__(
        self,
        provider_db_path: str | Path,
        fx_rates: FXRates | None = None,
        timeout_rate: float = 0.0,
        slow_rate: float = 0.0,
        slow_delay_s: float = 0.05,
        crash_rate: float = 0.0,
        seed: int = 42,
    ) -> None:
        self.db_path = Path(provider_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.fx_rates = fx_rates
        self.timeout_rate = timeout_rate
        self.slow_rate = slow_rate
        self.slow_delay_s = slow_delay_s
        self.crash_rate = crash_rate
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _initialize(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS provider_payouts (
                    provider_tx_id TEXT PRIMARY KEY,
                    idempotency_key TEXT,
                    order_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    amount_orig TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    fx_rate TEXT NOT NULL,
                    amount_usd TEXT NOT NULL,
                    settled_at TEXT NOT NULL,
                    settled_date TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_provider_idem
                    ON provider_payouts(idempotency_key)
                    WHERE idempotency_key IS NOT NULL;
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _to_usd_decimal(self, amount: float | str | Decimal, currency: str, date_str: str) -> tuple[Decimal, Decimal]:
        amt = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if currency == "USD":
            return Decimal("1.0000"), amt
        if self.fx_rates is not None:
            # Provider always settles using the true date rate in fx_rates.csv
            rate = self.fx_rates.get_exact_rate(date_str, currency) if hasattr(self.fx_rates, "get_exact_rate") else Decimal(str(self.fx_rates._rates.get(date_str, 1.0900)))
        else:
            rate = Decimal("1.0900")
        usd = (amt * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return rate, usd

    def issue_refund(
        self,
        order_id: str,
        customer_id: str,
        amount: float | str | Decimal,
        currency: str = "USD",
        idempotency_key: str | None = None,
        timestamp_utc: str | None = None,
    ) -> dict[str, Any]:
        ts = timestamp_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        settled_date = ts[:10]

        with self._lock:
            roll_slow = self._rng.random()
            roll_timeout = self._rng.random()
            roll_crash = self._rng.random()

        if roll_slow < self.slow_rate:
            time.sleep(self.slow_delay_s)

        fx_rate, amount_usd = self._to_usd_decimal(amount, currency, settled_date)
        amt_str = str(Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT * FROM provider_payouts WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    conn.commit()
                    return dict(existing)

            provider_tx_id = f"ptx_{uuid.uuid4().hex[:16]}"
            conn.execute(
                """
                INSERT INTO provider_payouts
                    (provider_tx_id, idempotency_key, order_id, customer_id,
                     amount_orig, currency, fx_rate, amount_usd,
                     settled_at, settled_date, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SETTLED')
                """,
                (
                    provider_tx_id,
                    idempotency_key,
                    order_id,
                    customer_id,
                    amt_str,
                    currency,
                    str(fx_rate),
                    str(amount_usd),
                    ts,
                    settled_date,
                ),
            )
            conn.commit()
            result = {
                "provider_tx_id": provider_tx_id,
                "idempotency_key": idempotency_key,
                "order_id": order_id,
                "customer_id": customer_id,
                "amount_orig": amt_str,
                "currency": currency,
                "fx_rate": str(fx_rate),
                "amount_usd": str(amount_usd),
                "settled_at": ts,
                "settled_date": settled_date,
                "status": "SETTLED",
            }
        finally:
            conn.close()

        # Simulate failures that happen AFTER the provider actually moved the money!
        if roll_timeout < self.timeout_rate:
            raise ProviderTimeoutError(f"Simulated timeout after settling {provider_tx_id}")
        if roll_crash < self.crash_rate:
            raise SimulatedWorkerCrash(f"Simulated worker crash after settling {provider_tx_id}")

        return result

    def get_refund_status(self, idempotency_key: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM provider_payouts WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def total_settled_usd(self) -> Decimal:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT amount_usd FROM provider_payouts WHERE status = 'SETTLED'").fetchall()
            total = sum((Decimal(r["amount_usd"]) for r in rows), Decimal("0.00"))
            return total.quantize(Decimal("0.01"))
        finally:
            conn.close()

    def list_payouts(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM provider_payouts ORDER BY settled_at, provider_tx_id").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
