"""Regression and adversarial tests proving every root-cause fix.

Covers:
1. Exact $41,212.87 reconciliation of the historical August-October 2026 baseline data.
2. End-to-end checkout idempotency (safe retries return existing request; conflicting reuse raises).
3. Four-worker concurrent queue race (each order claimed and settled exactly once).
4. Provider timeout and worker crash recovery via status check (zero lost payouts, zero duplicates).
5. Exact-date EUR/USD FX lookup using Decimal (ROUND_HALF_UP), failing loudly on missing dates.
6. Strict UTC month-end cutoff handling for late October 31 refunds (18:30Z-23:59Z stay in 2026-10).
7. End-to-end failure-injection loadgen run (timeouts + slow responses + crashes + duplicate submits).
8. Database-level UNIQUE constraints rejecting duplicate posted entries for the same order/provider tx.
"""

from __future__ import annotations

import csv
import logging
import sqlite3
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

from checkout.api import CheckoutAPI
from ledger.db import LedgerDB, compute_utc_date_and_month
from ledger.fx import FXRates
from loadgen.run_loadgen import run_load_test
from provider_sim.client import PaymentProviderSim
from scripts.reconcile import reconcile
from worker.processor import RefundWorker
from worker.queue import RefundQueue


class TestReconciliationAndFixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db = LedgerDB(self.tmp_path / "ledger.db")
        self.db.initialize()
        self.queue = RefundQueue(self.db)
        self.api = CheckoutAPI(self.db, self.queue)
        self.fx_path = self.tmp_path / "fx.csv"
        with self.fx_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["date", "eur_usd_rate"])
            writer.writerow(["2026-08-01", "1.0725"])
            writer.writerow(["2026-09-15", "1.0955"])
            writer.writerow(["2026-10-31", "1.1213"])
        self.fx = FXRates(self.fx_path)
        self.silent_logger = logging.getLogger("test_fixes_silent")
        self.silent_logger.setLevel(logging.CRITICAL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_baseline_reconciliation_exact_41212_87(self) -> None:
        result = reconcile()
        self.assertTrue(result["exact_match"])
        self.assertEqual(result["raw_gap_usd"], "41212.87")
        self.assertEqual(result["reconciled_sum_usd"], "41212.87")
        self.assertEqual(result["causes"]["double_refunds"]["amount_usd"], "16842.30")
        self.assertEqual(result["causes"]["double_refunds"]["unique_customers"], 43)
        self.assertEqual(result["causes"]["blind_retries_and_crashes"]["amount_usd"], "14518.45")
        self.assertEqual(result["causes"]["blind_retries_and_crashes"]["transactions"], 29)
        self.assertEqual(result["causes"]["eur_fx_stale_rate"]["amount_usd"], "4531.95")
        self.assertEqual(result["causes"]["eur_fx_stale_rate"]["formula_verified_count"], 1250)
        self.assertEqual(result["causes"]["oct_31_utc_cutoff"]["amount_usd"], "5320.17")
        self.assertEqual(result["causes"]["oct_31_utc_cutoff"]["transactions"], 18)
        self.assertEqual(result["causes"]["unexplained"]["amount_usd"], "0.00")

    def test_checkout_idempotency_and_conflict_rejection(self) -> None:
        first = self.api.request_refund(
            order_id="ORD-IDEM-1",
            customer_id="CUST-1",
            amount=Decimal("99.95"),
            currency="USD",
            idempotency_key="key-abc",
            created_at="2026-10-15T10:00:00Z",
        )
        second = self.api.request_refund(
            order_id="ORD-IDEM-1",
            customer_id="CUST-1",
            amount=Decimal("99.95"),
            currency="USD",
            idempotency_key="key-abc",
            created_at="2026-10-15T10:00:05Z",
        )
        self.assertFalse(first["deduplicated"])
        self.assertTrue(second["deduplicated"])
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertEqual(first["job_id"], second["job_id"])

        with self.assertRaises(ValueError):
            self.api.request_refund(
                order_id="ORD-IDEM-1",
                customer_id="CUST-1",
                amount=Decimal("120.00"),
                currency="USD",
                idempotency_key="key-abc",
            )

    def test_four_worker_concurrency_zero_duplicates(self) -> None:
        provider = PaymentProviderSim(self.tmp_path / "provider.db", fx_rates=self.fx, seed=7)
        for i in range(40):
            self.api.request_refund(
                order_id=f"ORD-RACE-{i:03d}",
                customer_id=f"CUST-{i:03d}",
                amount="25.50",
                currency="USD",
                created_at="2026-10-15T12:00:00Z",
            )

        def run_worker(idx: int) -> None:
            w = RefundWorker(f"worker-{idx}", self.db, self.queue, provider, self.fx, logger=self.silent_logger)
            w.drain()

        threads = [threading.Thread(target=run_worker, args=(i + 1,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        payouts = provider.list_payouts()
        self.assertEqual(len(payouts), 40)
        self.assertEqual(len({p["order_id"] for p in payouts}), 40)
        self.assertEqual(provider.total_settled_usd(), Decimal("1020.00"))

        conn = self.db.connect()
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE status = 'POSTED'").fetchone()[0]
            self.assertEqual(cnt, 40)
        finally:
            conn.close()

    def test_timeout_and_crash_recovery_records_settled_once(self) -> None:
        provider_timeout = PaymentProviderSim(
            self.tmp_path / "provider_t.db", fx_rates=self.fx, timeout_rate=1.0, seed=1
        )
        req1 = self.api.request_refund(
            order_id="ORD-TMO-1",
            customer_id="CUST-T1",
            amount="123.45",
            currency="USD",
            created_at="2026-09-15T12:00:00Z",
        )
        w1 = RefundWorker("worker-1", self.db, self.queue, provider_timeout, self.fx, logger=self.silent_logger)
        self.assertTrue(w1.process_one())
        self.assertEqual(self.db.get_request(req1["request_id"])["status"], "COMPLETED")
        self.assertEqual(provider_timeout.total_settled_usd(), Decimal("123.45"))

        provider_crash = PaymentProviderSim(
            self.tmp_path / "provider_c.db", fx_rates=self.fx, crash_rate=1.0, seed=2
        )
        req2 = self.api.request_refund(
            order_id="ORD-CRH-1",
            customer_id="CUST-C1",
            amount="210.00",
            currency="USD",
            created_at="2026-09-15T14:00:00Z",
        )
        w2 = RefundWorker("worker-2", self.db, self.queue, provider_crash, self.fx, logger=self.silent_logger)
        self.assertTrue(w2.process_one())
        self.assertEqual(self.db.get_request(req2["request_id"])["status"], "COMPLETED")
        self.assertEqual(provider_crash.total_settled_usd(), Decimal("210.00"))

    def test_fx_exact_date_decimal_and_missing_date_raises(self) -> None:
        rate_aug, usd_aug = self.fx.convert_to_usd_decimal("100.00", "EUR", "2026-08-01")
        rate_oct, usd_oct = self.fx.convert_to_usd_decimal("100.00", "EUR", "2026-10-31")
        self.assertEqual(rate_aug, Decimal("1.0725"))
        self.assertEqual(usd_aug, Decimal("107.25"))
        self.assertEqual(rate_oct, Decimal("1.1213"))
        self.assertEqual(usd_oct, Decimal("112.13"))
        # Rounding edge case check with ROUND_HALF_UP
        _, usd_round = self.fx.convert_to_usd_decimal("10.05", "EUR", "2026-09-15")
        self.assertEqual(usd_round, Decimal("11.01"))
        with self.assertRaises(KeyError):
            self.fx.get_exact_rate("2026-12-31", "EUR")

    def test_utc_month_end_cutoff_oct_31_late_night(self) -> None:
        for ts in ("2026-10-31T18:30:00Z", "2026-10-31T21:45:12Z", "2026-10-31T23:59:59Z"):
            posted_date, closed_month = compute_utc_date_and_month(ts)
            self.assertEqual(posted_date, "2026-10-31")
            self.assertEqual(closed_month, "2026-10")

        # Also test non-UTC offset input normalizes to UTC properly
        posted_date, closed_month = compute_utc_date_and_month("2026-11-01T02:00:00+05:30")
        self.assertEqual(posted_date, "2026-10-31")
        self.assertEqual(closed_month, "2026-10")

        provider = PaymentProviderSim(self.tmp_path / "provider_utc.db", fx_rates=self.fx, seed=9)
        self.api.request_refund(
            order_id="ORD-UTC-LATE",
            customer_id="CUST-UTC",
            amount="300.00",
            currency="USD",
            created_at="2026-10-31T23:45:00Z",
        )
        w = RefundWorker("worker-1", self.db, self.queue, provider, self.fx, logger=self.silent_logger)
        w.drain()

        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT posted_date, closed_month FROM ledger_entries WHERE order_id = 'ORD-UTC-LATE'"
            ).fetchone()
            self.assertEqual(row["posted_date"], "2026-10-31")
            self.assertEqual(row["closed_month"], "2026-10")
        finally:
            conn.close()

    def test_db_unique_constraints_block_double_posting(self) -> None:
        self.db.record_entry(
            request_id="req_u1",
            order_id="ORD-UNIQ-1",
            customer_id="CUST-U",
            provider_tx_id="ptx_u1",
            amount_orig=Decimal("50.00"),
            currency="USD",
            fx_rate=Decimal("1.0000"),
            amount_usd=Decimal("50.00"),
            status="POSTED",
            posted_at="2026-10-10T10:00:00Z",
            worker_id="worker-1",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.record_entry(
                request_id="req_u2",
                order_id="ORD-UNIQ-1",
                customer_id="CUST-U",
                provider_tx_id="ptx_u2",
                amount_orig=Decimal("50.00"),
                currency="USD",
                fx_rate=Decimal("1.0000"),
                amount_usd=Decimal("50.00"),
                status="POSTED",
                posted_at="2026-10-10T10:00:01Z",
                worker_id="worker-2",
            )

    def test_loadgen_with_all_failures_enabled_balances_to_zero(self) -> None:
        summary = run_load_test(
            num_requests=60,
            num_workers=4,
            timeout_rate=0.20,
            slow_rate=0.20,
            slow_delay_s=0.005,
            crash_rate=0.15,
            duplicate_submit_rate=0.25,
            eur_rate=0.35,
            seed=99,
        )
        self.assertEqual(summary["provider_settled_count"], 60)
        self.assertEqual(summary["ledger_posted_oct_count"], 60)
        self.assertEqual(summary["discrepancy_usd"], "0.00")
        self.assertEqual(summary["duplicate_order_count"], 0)
        self.assertEqual(summary["missing_from_oct_ledger"], 0)
        self.assertEqual(summary["queue_remaining"], 0)
        self.assertEqual(summary["worker_errors"], [])


if __name__ == "__main__":
    unittest.main()
