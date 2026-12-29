"""Refund worker processor (4 parallel workers) with safe idempotent recovery.

Fixes Phase 1 bugs:
- Always passes a deterministic idempotency_key to the payment provider.
- Checks provider.get_refund_status(idempotency_key) before charging and immediately
  after ProviderTimeoutError or SimulatedWorkerCrash.
- Never blindly assumes a timeout/crash failed; reconciles settled payouts atomically.
- Uses exact Decimal FX conversion and persists provider's exact settled fx_rate/amount_usd.
- Commits ledger entry, request status COMPLETED, and queue job DONE in one BEGIN IMMEDIATE
  transaction via LedgerDB.post_settled_refund().
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from ledger.db import LedgerDB
from ledger.fx import FXRates
from provider_sim.client import PaymentProviderSim, ProviderTimeoutError, SimulatedWorkerCrash
from worker.queue import RefundQueue

MAX_ATTEMPTS = 3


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

    def _record_settled(
        self,
        job_id: int,
        req: dict[str, Any],
        settled: dict[str, Any],
        notes: str = "OK",
    ) -> None:
        inserted = self.db.post_settled_refund(
            job_id=job_id,
            request_id=req["request_id"],
            order_id=req["order_id"],
            customer_id=req["customer_id"],
            provider_tx_id=settled["provider_tx_id"],
            amount_orig=Decimal(str(settled["amount_orig"])),
            currency=settled["currency"],
            fx_rate=Decimal(str(settled["fx_rate"])),
            amount_usd=Decimal(str(settled["amount_usd"])),
            posted_at=settled["settled_at"],
            worker_id=self.worker_id,
            notes=notes,
        )
        if not inserted:
            self.logger.info(
                "IDEMPOTENT_REPLAY worker=%s request_id=%s order_id=%s provider_tx_id=%s",
                self.worker_id,
                req["request_id"],
                req["order_id"],
                settled["provider_tx_id"],
            )

    def process_one(self) -> bool:
        job = self.queue.claim_next(self.worker_id)
        if job is None:
            return False

        job_id = int(job["job_id"])
        request_id = job["request_id"]
        attempts = int(job["attempts"])
        req = self.db.get_request(request_id)
        if req is None:
            self.queue.mark_failed(job_id)
            return True

        idem_key = req["idempotency_key"] or f"idem_{req['order_id']}"
        ts = req["created_at"] or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        date_str = ts[:10]

        # Validate exact Decimal FX conversion up front (fails loudly on missing rate date)
        expected_rate, expected_usd = self.fx_rates.convert_to_usd_decimal(
            req["amount_orig"], req["currency"], date_str
        )

        # Check provider first in case a previous worker settled before crashing
        existing_payout = self.provider.get_refund_status(idem_key)
        if existing_payout is not None and existing_payout.get("status") == "SETTLED":
            self._record_settled(job_id, req, existing_payout, notes="RECOVERED_PRECHECK")
            return True

        try:
            result = self.provider.issue_refund(
                order_id=req["order_id"],
                customer_id=req["customer_id"],
                amount=req["amount_orig"],
                currency=req["currency"],
                idempotency_key=idem_key,
                timestamp_utc=ts,
            )
        except (ProviderTimeoutError, SimulatedWorkerCrash) as exc:
            err_kind = (
                "TIMEOUT" if isinstance(exc, ProviderTimeoutError) else "CRASH"
            )
            self.logger.warning(
                "%s_CHECKING_PROVIDER worker=%s request_id=%s order_id=%s err=%s",
                err_kind,
                self.worker_id,
                request_id,
                req["order_id"],
                exc,
            )
            settled = self.provider.get_refund_status(idem_key)
            if settled is not None and settled.get("status") == "SETTLED":
                self._record_settled(job_id, req, settled, notes=f"RECOVERED_AFTER_{err_kind}")
                return True

            # Only retry or fail when the provider confirms no payout occurred
            if attempts < MAX_ATTEMPTS:
                self.queue.requeue(job_id)
            else:
                self.db.record_entry(
                    request_id=request_id,
                    order_id=req["order_id"],
                    customer_id=req["customer_id"],
                    provider_tx_id=None,
                    amount_orig=req["amount_orig"],
                    currency=req["currency"],
                    fx_rate=expected_rate,
                    amount_usd=expected_usd,
                    status="FAILED",
                    posted_at=ts,
                    worker_id=self.worker_id,
                    notes=f"CONFIRMED_NOT_SETTLED_{err_kind}",
                )
                self.db.update_request_status(request_id, "FAILED")
                self.queue.mark_failed(job_id)
            return True

        self._record_settled(job_id, req, result, notes="OK")
        return True

    def drain(self) -> int:
        processed = 0
        while self.process_one():
            processed += 1
        return processed
