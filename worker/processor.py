"""Refund worker processor (4 parallel workers).

Baseline implementation (contains intentional bugs to be investigated in Phase 2):
- Does NOT pass idempotency_key to the payment provider.
- Blindly retries or marks FAILED after timeout/crash without checking provider status.
- Uses stale FX rate from FXRates.convert_to_usd().
- If a duplicate race happens after charging, skips inserting the second POSTED ledger entry,
  causing provider settlements to exceed ledger totals.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ledger.db import LedgerDB
from ledger.fx import FXRates
from provider_sim.client import PaymentProviderSim, ProviderTimeoutError, SimulatedWorkerCrash
from worker.queue import RefundQueue

MAX_ATTEMPTS = 2


class RefundWorker:
    def __init__(
        self,
        worker_id: str,
        db: LedgerDB,
        queue: RefundQueue,
        provider: PaymentProviderSim,
        fx_rates: FXRates,
        logger: logging.Logger | None = None,
    ) -> None:
        self.worker_id = worker_id
        self.db = db
        self.queue = queue
        self.provider = provider
        self.fx_rates = fx_rates
        self.logger = logger or logging.getLogger(worker_id)

    def process_one(self) -> bool:
        job = self.queue.claim_next(self.worker_id)
        if job is None:
            return False

        job_id = job["job_id"]
        request_id = job["request_id"]
        req = self.db.get_request(request_id)
        if req is None:
            self.queue.mark_failed(job_id)
            return True

        ts = req["created_at"] or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        date_str = ts[:10]
        fx_rate, amount_usd = self.fx_rates.convert_to_usd(req["amount_orig"], req["currency"], date_str)

        try:
            # BUG: idempotency_key is NOT passed to the provider!
            result = self.provider.issue_refund(
                order_id=req["order_id"],
                customer_id=req["customer_id"],
                amount=req["amount_orig"],
                currency=req["currency"],
                idempotency_key=None,
                timestamp_utc=ts,
            )
        except ProviderTimeoutError as exc:
            self.logger.warning(
                "TIMEOUT_ASSUMED_FAILED worker=%s request_id=%s order_id=%s err=%s",
                self.worker_id,
                request_id,
                req["order_id"],
                exc,
            )
            # BUG: blindly assumes timeout means failure; records FAILED or requeues without status check
            if job["attempts"] + 1 < MAX_ATTEMPTS:
                self.queue.requeue(job_id)
            else:
                self.db.record_entry(
                    request_id=request_id,
                    order_id=req["order_id"],
                    customer_id=req["customer_id"],
                    provider_tx_id=None,
                    amount_orig=req["amount_orig"],
                    currency=req["currency"],
                    fx_rate=fx_rate,
                    amount_usd=amount_usd,
                    status="FAILED",
                    posted_at=ts,
                    worker_id=self.worker_id,
                    notes="TIMEOUT_ASSUMED_FAILED",
                )
                self.db.update_request_status(request_id, "FAILED")
                self.queue.mark_failed(job_id)
            return True
        except SimulatedWorkerCrash as exc:
            self.logger.error(
                "CRASH_BEFORE_LEDGER_COMMIT worker=%s request_id=%s order_id=%s err=%s",
                self.worker_id,
                request_id,
                req["order_id"],
                exc,
            )
            # BUG: worker died after provider settled; ledger never records the payout
            self.db.update_request_status(request_id, "CRASHED")
            self.queue.mark_failed(job_id)
            return True

        # Check if another worker already marked this request COMPLETED after we already paid!
        current = self.db.get_request(request_id)
        if current and current["status"] == "COMPLETED":
            self.logger.warning(
                "DUPLICATE_SKIP_LEDGER worker=%s request_id=%s order_id=%s provider_tx_id=%s amount_usd=%.2f",
                self.worker_id,
                request_id,
                req["order_id"],
                result["provider_tx_id"],
                amount_usd,
            )
            self.queue.mark_done(job_id)
            return True

        self.db.record_entry(
            request_id=request_id,
            order_id=req["order_id"],
            customer_id=req["customer_id"],
            provider_tx_id=result["provider_tx_id"],
            amount_orig=req["amount_orig"],
            currency=req["currency"],
            fx_rate=fx_rate,
            amount_usd=amount_usd,
            status="POSTED",
            posted_at=ts,
            worker_id=self.worker_id,
            notes="OK",
        )
        self.db.update_request_status(request_id, "COMPLETED")
        self.queue.mark_done(job_id)
        return True

    def drain(self) -> int:
        processed = 0
        while self.process_one():
            processed += 1
        return processed
