"""SQLite ledger database manager with atomic transactions and strict UTC cutoff.

Fixes Phase 1 bugs:
- Enables WAL mode and busy_timeout=30000 for safe 4-worker concurrency.
- Adds UNIQUE indexes on refund_requests(idempotency_key), ledger_entries(provider_tx_id),
  and posted ledger_entries(order_id) so double-posting is impossible at the DB level.
- Removes the UTC+05:30 local offset so posted_date and closed_month are strictly UTC.
- Provides atomic BEGIN IMMEDIATE helper post_settled_refund() that records the ledger
  entry, marks the request COMPLETED, and marks the queue job DONE in one transaction.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any


def compute_utc_date_and_month(iso_ts: str) -> tuple[str, str]:
    """Parse an ISO-8601 timestamp and return (YYYY-MM-DD, YYYY-MM) strictly in UTC."""
    dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt_utc = dt.replace(tzinfo=timezone.utc)
    else:
        dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.strftime("%Y-%m-%d"), dt_utc.strftime("%Y-%m")


def _d2(val: Decimal | str | float) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class LedgerDB:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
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

                CREATE UNIQUE INDEX IF NOT EXISTS idx_req_idempotency_key
                    ON refund_requests(idempotency_key)
                    WHERE idempotency_key IS NOT NULL;

                CREATE TABLE IF NOT EXISTS refund_queue (
                    job_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    worker_id TEXT,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    claimed_at TEXT,
                    updated_at TEXT
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_request_id
                    ON refund_queue(request_id);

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

                CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_provider_tx_id
                    ON ledger_entries(provider_tx_id)
                    WHERE provider_tx_id IS NOT NULL;

                CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_posted_order_id
                    ON ledger_entries(order_id)
                    WHERE status = 'POSTED';
                """
            )
        finally:
            conn.close()

    def record_entry(
        self,
        request_id: str,
        order_id: str,
        customer_id: str,
        provider_tx_id: str | None,
        amount_orig: Decimal | str | float,
        currency: str,
        fx_rate: Decimal | str | float,
        amount_usd: Decimal | str | float,
        status: str,
        posted_at: str,
        worker_id: str,
        notes: str = "",
    ) -> int:
        posted_date, closed_month = compute_utc_date_and_month(posted_at)
        amt_orig_f = float(_d2(amount_orig))
        fx_rate_f = float(Decimal(str(fx_rate)))
        amt_usd_f = float(_d2(amount_usd))

        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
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
                    amt_orig_f,
                    currency,
                    fx_rate_f,
                    amt_usd_f,
                    status,
                    posted_at,
                    posted_date,
                    closed_month,
                    worker_id,
                    notes,
                ),
            )
            conn.execute("COMMIT")
            return int(cur.lastrowid)
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def post_settled_refund(
        self,
        job_id: int,
        request_id: str,
        order_id: str,
        customer_id: str,
        provider_tx_id: str,
        amount_orig: Decimal | str | float,
        currency: str,
        fx_rate: Decimal | str | float,
        amount_usd: Decimal | str | float,
        posted_at: str,
        worker_id: str,
        notes: str = "OK",
    ) -> bool:
        """Atomically record a settled refund, mark request COMPLETED, and mark job DONE.

        Returns True if a new POSTED entry was inserted, False if it was already recorded
        (idempotent replay).
        """
        posted_date, closed_month = compute_utc_date_and_month(posted_at)
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        amt_orig_f = float(_d2(amount_orig))
        fx_rate_f = float(Decimal(str(fx_rate)))
        amt_usd_f = float(_d2(amount_usd))

        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                """
                SELECT entry_id FROM ledger_entries
                WHERE provider_tx_id = ? OR (order_id = ? AND status = 'POSTED')
                """,
                (provider_tx_id, order_id),
            ).fetchone()
            inserted = False
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO ledger_entries
                        (request_id, order_id, customer_id, provider_tx_id, amount_orig, currency,
                         fx_rate, amount_usd, status, posted_at, posted_date, closed_month,
                         worker_id, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'POSTED', ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        order_id,
                        customer_id,
                        provider_tx_id,
                        amt_orig_f,
                        currency,
                        fx_rate_f,
                        amt_usd_f,
                        posted_at,
                        posted_date,
                        closed_month,
                        worker_id,
                        notes,
                    ),
                )
                inserted = True

            conn.execute(
                "UPDATE refund_requests SET status = 'COMPLETED' WHERE request_id = ?",
                (request_id,),
            )
            conn.execute(
                "UPDATE refund_queue SET status = 'DONE', updated_at = ? WHERE job_id = ?",
                (now_utc, job_id),
            )
            conn.execute("COMMIT")
            return inserted
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def update_request_status(self, request_id: str, status: str) -> None:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE refund_requests SET status = ? WHERE request_id = ?",
                (status, request_id),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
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
