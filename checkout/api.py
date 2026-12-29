"""Checkout API for accepting customer refund requests from web and mobile apps.

Fixes Phase 1 bugs:
- Enforces idempotency_key (defaults deterministically to `idem_{order_id}` if omitted).
- Rejects conflicting reuse of an idempotency_key with different order/amount/currency.
- Inserts refund_requests and enqueues refund_queue atomically inside BEGIN IMMEDIATE.
- Returns existing request without creating a duplicate job on safe retries.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from ledger.db import LedgerDB
from worker.queue import RefundQueue


class CheckoutAPI:
    def __init__(self, db: LedgerDB, queue: RefundQueue) -> None:
        self.db = db
        self.queue = queue

    def request_refund(
        self,
        order_id: str,
        customer_id: str,
        amount: Decimal | str | float,
        currency: str = "USD",
        channel: str = "web",
        idempotency_key: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        amt_dec = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amt_dec <= 0:
            raise ValueError("Refund amount must be positive")
        if currency not in ("USD", "EUR"):
            raise ValueError(f"Unsupported currency: {currency}")
        if channel not in ("web", "mobile"):
            raise ValueError(f"Unsupported channel: {channel}")

        idem_key = idempotency_key.strip() if idempotency_key else f"idem_{order_id}"
        if not idem_key:
            raise ValueError("idempotency_key cannot be blank")

        ts = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        request_id = f"req_{uuid.uuid4().hex[:16]}"

        conn = self.db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM refund_requests WHERE idempotency_key = ?",
                (idem_key,),
            ).fetchone()
            if existing is not None:
                ex_amt = Decimal(str(existing["amount_orig"])).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if (
                    existing["order_id"] != order_id
                    or existing["customer_id"] != customer_id
                    or existing["currency"] != currency
                    or ex_amt != amt_dec
                ):
                    conn.execute("ROLLBACK")
                    raise ValueError(
                        f"Idempotency key '{idem_key}' reused with conflicting refund parameters"
                    )
                job_row = conn.execute(
                    "SELECT job_id FROM refund_queue WHERE request_id = ?",
                    (existing["request_id"],),
                ).fetchone()
                conn.execute("COMMIT")
                return {
                    "request_id": existing["request_id"],
                    "job_id": int(job_row["job_id"]) if job_row else None,
                    "order_id": existing["order_id"],
                    "customer_id": existing["customer_id"],
                    "amount": float(ex_amt),
                    "currency": existing["currency"],
                    "channel": existing["channel"],
                    "idempotency_key": existing["idempotency_key"],
                    "status": existing["status"],
                    "created_at": existing["created_at"],
                    "deduplicated": True,
                }

            conn.execute(
                """
                INSERT INTO refund_requests
                    (request_id, order_id, customer_id, channel, amount_orig, currency,
                     idempotency_key, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (
                    request_id,
                    order_id,
                    customer_id,
                    channel,
                    float(amt_dec),
                    currency,
                    idem_key,
                    ts,
                ),
            )
            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cur = conn.execute(
                """
                INSERT INTO refund_queue (request_id, status, attempts, updated_at)
                VALUES (?, 'QUEUED', 0, ?)
                """,
                (request_id, now_utc),
            )
            job_id = int(cur.lastrowid)
            conn.execute("COMMIT")
            return {
                "request_id": request_id,
                "job_id": job_id,
                "order_id": order_id,
                "customer_id": customer_id,
                "amount": float(amt_dec),
                "currency": currency,
                "channel": channel,
                "idempotency_key": idem_key,
                "status": "PENDING",
                "created_at": ts,
                "deduplicated": False,
            }
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
