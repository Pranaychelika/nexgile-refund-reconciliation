"""SQLite-backed refund job queue with atomic BEGIN IMMEDIATE claiming.

Fixes Phase 1 bugs:
- Eliminates the non-atomic SELECT -> sleep -> UPDATE race across 4 parallel workers.
- Wraps claim_next() in BEGIN IMMEDIATE with a conditional `AND status = 'QUEUED'`
  update and rowcount == 1 verification.
"""

from __future__ import annotations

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
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT job_id FROM refund_queue WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if existing is not None:
                conn.execute("COMMIT")
                return int(existing["job_id"])
            cur = conn.execute(
                """
                INSERT INTO refund_queue (request_id, status, attempts, updated_at)
                VALUES (?, 'QUEUED', 0, ?)
                """,
                (request_id, ts),
            )
            job_id = int(cur.lastrowid)
            conn.execute("COMMIT")
            return job_id
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def claim_next(self, worker_id: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM refund_queue WHERE status = 'QUEUED' ORDER BY job_id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None

            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cur = conn.execute(
                """
                UPDATE refund_queue
                SET status = 'CLAIMED', worker_id = ?, attempts = attempts + 1,
                    claimed_at = ?, updated_at = ?
                WHERE job_id = ? AND status = 'QUEUED'
                """,
                (worker_id, ts, ts, row["job_id"]),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                return None

            claimed = conn.execute(
                "SELECT * FROM refund_queue WHERE job_id = ?",
                (row["job_id"],),
            ).fetchone()
            conn.execute("COMMIT")
            return dict(claimed) if claimed else None
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def mark_done(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE refund_queue SET status = 'DONE', updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def requeue(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE refund_queue SET status = 'QUEUED', worker_id = NULL, updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def mark_failed(self, job_id: int) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE refund_queue SET status = 'FAILED', updated_at = ? WHERE job_id = ?",
                (ts, job_id),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
