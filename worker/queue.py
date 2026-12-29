"""SQLite-backed refund job queue.

Baseline implementation (contains intentional bugs to be investigated in Phase 2):
- claim_next() performs SELECT then UPDATE in separate statements without BEGIN IMMEDIATE,
  allowing two of the 4 parallel workers to claim the same job simultaneously.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from ledger.db import LedgerDB


class RefundQueue:
    def __init__(self, db: LedgerDB) -> None:
        self.db = db

    def enqueue(self, request_id: str) -> int:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO refund_queue (request_id, status, attempts, updated_at)
                VALUES (?, 'QUEUED', 0, ?)
                """,
                (request_id, ts),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def claim_next(self, worker_id: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            # BUG: Non-atomic SELECT followed by UPDATE across parallel workers
            row = conn.execute(
                "SELECT * FROM refund_queue WHERE status = 'QUEUED' ORDER BY job_id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            # Small yield widens the race window under concurrent load
            time.sleep(0.002)
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                """
                UPDATE refund_queue
                SET status = 'CLAIMED', worker_id = ?, attempts = attempts + 1,
                    claimed_at = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (worker_id, ts, ts, row["job_id"]),
            )
            conn.commit()
            return dict(row)
        finally:
            conn.close()

    def mark_done(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute(
                "UPDATE refund_queue SET status = 'DONE', updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.commit()
        finally:
            conn.close()

    def requeue(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute(
                "UPDATE refund_queue SET status = 'QUEUED', worker_id = NULL, updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.commit()
        finally:
            conn.close()

    def mark_failed(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute(
                "UPDATE refund_queue SET status = 'FAILED', updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.commit()
        finally:
            conn.close()
