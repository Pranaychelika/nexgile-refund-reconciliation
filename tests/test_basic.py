"""Basic existing test suite (baseline).

These tests pass on the baseline codebase despite the hidden concurrency,
idempotency, retry, FX, and timezone cutoff bugs.
"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from checkout.api import CheckoutAPI
from ledger.db import LedgerDB
from ledger.fx import FXRates
from provider_sim.client import PaymentProviderSim
from worker.processor import RefundWorker
from worker.queue import RefundQueue


class TestBasicRefundFlow(unittest.TestCase):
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
            writer.writerow(["2026-10-15", "1.1140"])
        self.fx = FXRates(self.fx_path)
        self.provider = PaymentProviderSim(self.tmp_path / "provider.db", fx_rates=self.fx)
        self.worker = RefundWorker("worker-1", self.db, self.queue, self.provider, self.fx)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_single_usd_refund_happy_path(self) -> None:
        req = self.api.request_refund(
            order_id="ORD-1001",
            customer_id="CUST-1001",
            amount=50.00,
            currency="USD",
            channel="web",
            created_at="2026-10-10T12:00:00Z",
        )
        processed = self.worker.process_one()
        self.assertTrue(processed)
        stored = self.db.get_request(req["request_id"])
        self.assertIsNotNone(stored)
        self.assertEqual(stored["status"], "COMPLETED")
        self.assertEqual(str(self.provider.total_settled_usd()), "50.00")

    def test_rejects_negative_refund(self) -> None:
        with self.assertRaises(ValueError):
            self.api.request_refund(
                order_id="ORD-1002",
                customer_id="CUST-1002",
                amount=-10.00,
                currency="USD",
            )

    def test_rejects_unsupported_currency(self) -> None:
        with self.assertRaises(ValueError):
            self.api.request_refund(
                order_id="ORD-1003",
                customer_id="CUST-1003",
                amount=10.00,
                currency="GBP",
            )

    def test_fx_returns_positive_rate(self) -> None:
        rate = self.fx.get_rate("2026-10-15", "EUR")
        self.assertGreater(rate, 0.5)
        self.assertLess(rate, 2.0)

    def test_mobile_channel_accepted(self) -> None:
        req = self.api.request_refund(
            order_id="ORD-1004",
            customer_id="CUST-1004",
            amount=25.00,
            currency="USD",
            channel="mobile",
            created_at="2026-09-05T09:00:00Z",
        )
        self.assertEqual(req["channel"], "mobile")
        self.assertEqual(self.worker.drain(), 1)


if __name__ == "__main__":
    unittest.main()
