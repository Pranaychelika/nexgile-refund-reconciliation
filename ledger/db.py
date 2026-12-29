"""SQLite ledger database manager.

Baseline implementation (contains intentional bugs to be investigated in Phase 2):
- No WAL mode, no busy timeout, no BEGIN IMMEDIATE transactions.
- No UNIQUE constraint on idempotency_key or (order_id) / provider_tx_id.
- Uses local timezone offset (UTC+05:30) when computing posted_date and closed_month,
  causing late October 31 UTC refunds (>= 18:30Z) to spill into November 2026.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# BUG: local IST offset applied to UTC timestamps during ledger posting
LOCAL_OFFSET = timedelta(hours=5, minutes=30)


class LedgerDB:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS refund_requests (
                    request_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    amount_orig REAL NOT NULL,
                    currency TEXT NOT NULL,
                    idempotency_key TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS refund_queue (
                    job_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    worker_id TEXT,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    claimed_at TEXT,
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS ledger_entries (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    provider_tx_id TEXT,
                    amount_orig REAL NOT NULL,
                    currency TEXT NOT NULL,
                    fx_rate REAL NOT NULL,
                    amount_usd REAL NOT NULL,
                    status TEXT NOT NULL,
                    posted_at TEXT NOT NULL,
                    posted_date TEXT NOT NULL,
                    closed_month TEXT NOT NULL,
                    worker_id TEXT,
                    notes TEXT
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _compute_local_date_and_month(self, iso_utc: str) -> tuple[str, str]:
        # BUG: shifts UTC timestamp by +05:30 before extracting posted_date / closed_month
        dt_utc = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
        dt_local = dt_utc + LOCAL_OFFSET
        return dt_local.strftime("%Y-%m-%d"), dt_local.strftime("%Y-%m")

    def record_entry(
        self,
        request_id: str,
        order_id: str,
        customer_id: str,
        provider_tx_id: str | None,
        amount_orig: float,
        currency: str,
        fx_rate: float,
        amount_usd: float,
        status: str,
        posted_at: str,
        worker_id: str,
        notes: str = "",
    ) -> int:
        posted_date, closed_month = self._compute_local_date_and_month(posted_at)
        conn = self.connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO ledger_entries
                    (request_id, order_id, customer_id, provider_tx_id, amount_orig, currency,
                     fx_rate, amount_usd, status, posted_at, posted_date, closed_month,
                     worker_id, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    order_id,
                    customer_id,
                    provider_tx_id,
                    float(amount_orig),
                    currency,
                    float(fx_rate),
                    float(amount_usd),
                    status,
                    posted_at,
                    posted_date,
                    closed_month,
                    worker_id,
                    notes,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def update_request_status(self, request_id: str, status: str) -> None:
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE refund_requests SET status = ? WHERE request_id = ?",
                (status, request_id),
            )
            conn.commit()
        finally:
            conn.close()

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM refund_requests WHERE request_id = ?", (request_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()
