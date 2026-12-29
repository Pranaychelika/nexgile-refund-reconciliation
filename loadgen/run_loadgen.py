"""Load generator driving 4 parallel refund workers with configurable failure modes."""

from __future__ import annotations

import argparse
import json
import logging
import random
import tempfile
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

from checkout.api import CheckoutAPI
from ledger.db import LedgerDB
from ledger.fx import FXRates
from provider_sim.client import PaymentProviderSim
from worker.processor import RefundWorker
from worker.queue import RefundQueue

DEFAULT_FX_PATH = Path(__file__).resolve().parent.parent / "data" / "fx_rates.csv"


def run_load_test(
    num_requests: int = 80,
    num_workers: int = 4,
    timeout_rate: float = 0.0,
    slow_rate: float = 0.0,
    slow_delay_s: float = 0.01,
    crash_rate: float = 0.0,
    duplicate_submit_rate: float = 0.15,
    eur_rate: float = 0.25,
    seed: int = 2026,
    fx_csv_path: str | Path = DEFAULT_FX_PATH,
) -> dict[str, Any]:
    rng = random.Random(seed)
    logger = logging.getLogger("loadgen")
    logger.setLevel(logging.CRITICAL)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        ledger_path = tmp / "ledger.db"
        provider_path = tmp / "provider.db"

        db = LedgerDB(ledger_path)
        db.initialize()
        queue = RefundQueue(db)
        api = CheckoutAPI(db, queue)
        fx = FXRates(fx_csv_path)
        provider = PaymentProviderSim(
            provider_path,
            fx_rates=fx,
            timeout_rate=timeout_rate,
            slow_rate=slow_rate,
            slow_delay_s=slow_delay_s,
            crash_rate=crash_rate,
            seed=seed,
        )

        submitted_orders: list[dict[str, Any]] = []
        dates = [
            "2026-08-15T12:00:00Z",
            "2026-09-20T14:30:00Z",
            "2026-10-15T10:15:00Z",
            "2026-10-31T21:45:00Z",  # UTC vs local cutoff test date
        ]

        for i in range(num_requests):
            order_id = f"ORD-LG-{i:04d}"
            customer_id = f"CUST-LG-{i:04d}"
            currency = "EUR" if rng.random() < eur_rate else "USD"
            amount = round(rng.uniform(15.0, 450.0), 2)
            channel = "mobile" if i % 2 == 0 else "web"
            idem_key = f"idem_{order_id}"
            created_at = dates[i % len(dates)]

            req = api.request_refund(
                order_id=order_id,
                customer_id=customer_id,
                amount=amount,
                currency=currency,
                channel=channel,
                idempotency_key=idem_key,
                created_at=created_at,
            )
            submitted_orders.append(req)

            # Simulate client double-tap / retry submitting same refund with same idempotency_key
            if rng.random() < duplicate_submit_rate:
                api.request_refund(
                    order_id=order_id,
                    customer_id=customer_id,
                    amount=amount,
                    currency=currency,
                    channel=channel,
                    idempotency_key=idem_key,
                    created_at=created_at,
                )

        # Spawn parallel workers
        errors: list[str] = []

        def worker_loop(idx: int) -> None:
            w = RefundWorker(f"worker-{idx}", db, queue, provider, fx, logger=logger)
            try:
                w.drain()
            except Exception as exc:  # pragma: no cover - captured in report
                errors.append(f"worker-{idx}: {exc!r}")

        threads = [threading.Thread(target=worker_loop, args=(i + 1,)) for i in range(num_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Reconcile provider payouts vs posted ledger entries for Aug-Oct 2026
        conn = db.connect()
        try:
            posted_rows = conn.execute(
                """
                SELECT order_id, amount_usd
                FROM ledger_entries
                WHERE status = 'POSTED' AND closed_month IN ('2026-08', '2026-09', '2026-10')
                """
            ).fetchall()
            all_posted_rows = conn.execute(
                "SELECT order_id, amount_usd FROM ledger_entries WHERE status = 'POSTED'"
            ).fetchall()
            queue_remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM refund_queue WHERE status IN ('QUEUED', 'CLAIMED')"
            ).fetchone()["c"]
        finally:
            conn.close()

        ledger_oct_usd = sum((Decimal(str(r["amount_usd"])).quantize(Decimal("0.01")) for r in posted_rows), Decimal("0.00"))
        ledger_all_usd = sum((Decimal(str(r["amount_usd"])).quantize(Decimal("0.01")) for r in all_posted_rows), Decimal("0.00"))
        provider_usd = provider.total_settled_usd()

        payouts = provider.list_payouts()
        order_counts: dict[str, int] = {}
        for p in payouts:
            order_counts[p["order_id"]] = order_counts.get(p["order_id"], 0) + 1
        duplicate_orders = {k: v for k, v in order_counts.items() if v > 1}

        missing_from_ledger = len(submitted_orders) - len(posted_rows)
        discrepancy = provider_usd - ledger_oct_usd

        return {
            "num_requests": num_requests,
            "num_workers": num_workers,
            "timeout_rate": timeout_rate,
            "slow_rate": slow_rate,
            "crash_rate": crash_rate,
            "duplicate_submit_rate": duplicate_submit_rate,
            "provider_settled_count": len(payouts),
            "ledger_posted_oct_count": len(posted_rows),
            "ledger_posted_all_count": len(all_posted_rows),
            "provider_settled_usd": str(provider_usd),
            "ledger_oct_usd": str(ledger_oct_usd),
            "ledger_all_usd": str(ledger_all_usd),
            "discrepancy_usd": str(discrepancy),
            "duplicate_order_count": len(duplicate_orders),
            "missing_from_oct_ledger": missing_from_ledger,
            "queue_remaining": queue_remaining,
            "worker_errors": errors,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Nexgile refund load generator")
    parser.add_argument("--requests", type=int, default=80)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout-rate", type=float, default=0.0)
    parser.add_argument("--slow-rate", type=float, default=0.0)
    parser.add_argument("--crash-rate", type=float, default=0.0)
    parser.add_argument("--duplicate-submit-rate", type=float, default=0.15)
    parser.add_argument("--eur-rate", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()

    summary = run_load_test(
        num_requests=args.requests,
        num_workers=args.workers,
        timeout_rate=args.timeout_rate,
        slow_rate=args.slow_rate,
        crash_rate=args.crash_rate,
        duplicate_submit_rate=args.duplicate_submit_rate,
        eur_rate=args.eur_rate,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
