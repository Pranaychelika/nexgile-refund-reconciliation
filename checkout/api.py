"""Checkout API for accepting customer refund requests from web and mobile apps.

Baseline implementation (contains intentional bugs to be investigated in Phase 2):
- Does not require or enforce idempotency keys.
- Blindly inserts and enqueues duplicate requests for the same order.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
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
        amount: float,
        currency: str = "USD",
        channel: str = "web",
        idempotency_key: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        if amount <= 0:
            raise ValueError("Refund amount must be positive")
        if currency not in ("USD", "EUR"):
            raise ValueError(f"Unsupported currency: {currency}")
        if channel not in ("web", "mobile"):
            raise ValueError(f"Unsupported channel: {channel}")

        request_id = f"req_{uuid.uuid4().hex[:16]}"
        ts = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # BUG: idempotency_key is stored if supplied, but never validated or deduplicated.
        conn = self.db.connect()
        try:
            conn.execute(
                """
                INSERT INTO refund_requests
                    (request_id, order_id, customer_id, channel, amount_orig, currency,
                     idempotency_key, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (request_id, order_id, customer_id, channel, float(amount), currency, idempotency_key, ts),
            )
            conn.commit()
        finally:
            conn.close()

        job_id = self.queue.enqueue(request_id)
        return {
            "request_id": request_id,
            "job_id": job_id,
            "order_id": order_id,
            "customer_id": customer_id,
            "amount": float(amount),
            "currency": currency,
            "channel": channel,
            "idempotency_key": idempotency_key,
            "status": "PENDING",
            "created_at": ts,
        }
