"""Automated unittest suite verifying exact $41,212.87 SQLite reconciliation,
zero unexplained balance, clawback safety block, remediation tiers, and all FastAPI endpoints.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend import main as backend_main
from backend.reconcile import DEFAULT_DB_PATH, run_reconciliation
from backend.seed import seed_database


class TestReconciliationAndAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls._tmpdir.name) / "reconciliation.db"
        if DEFAULT_DB_PATH.exists():
            shutil.copy2(DEFAULT_DB_PATH, cls.db_path)
        else:
            seed_database(target_db=cls.db_path)
        backend_main.DB_PATH = cls.db_path
        cls.client = TestClient(backend_main.app)

    @classmethod
    def tearDownClass(cls) -> None:
        backend_main.DB_PATH = DEFAULT_DB_PATH
        cls._tmpdir.cleanup()

    def test_01_health_endpoint(self) -> None:
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["db_exists"])
        self.assertEqual(data["database"], "reconciliation.db")
        self.assertFalse(data["clawback_script_executed"])

    def test_02_summary_exact_reconciliation(self) -> None:
        resp = self.client.get("/api/summary")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["provider_settlements_usd"], "1477321.04")
        self.assertEqual(data["ledger_aug_oct_usd"], "1436108.17")
        self.assertEqual(data["total_discrepancy_usd"], "41212.87")
        self.assertEqual(data["explained_usd"], "41212.87")
        self.assertEqual(data["unexplained_usd"], "0.00")
        self.assertEqual(data["total_flagged_tx"], 1340)
        self.assertTrue(data["exact_match"])
        self.assertEqual(data["true_cash_loss_usd"], "16842.30")
        self.assertEqual(data["true_cash_loss_customers"], 43)
        self.assertEqual(data["clawback_blocked"]["status"], "BLOCKED")
        self.assertFalse(data["clawback_blocked"]["executed"])
        self.assertEqual(data["clawback_blocked"]["false_positive_customers"], 3070)
        self.assertEqual(data["clawback_blocked"]["total_at_risk_usd"], "893763.20")

    def test_03_four_root_causes_and_zero_unexplained(self) -> None:
        resp = self.client.get("/api/causes")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_discrepancy_usd"], "41212.87")
        self.assertEqual(data["unexplained"]["amount_usd"], "0.00")
        self.assertEqual(data["unexplained"]["transactions"], 0)
        self.assertTrue(data["unexplained"]["exact_zero"])

        by_key = {c["cause_group"]: c for c in data["causes"]}
        self.assertEqual(set(by_key.keys()), {
            "double_refunds",
            "blind_retries_and_crashes",
            "eur_fx_stale_rate",
            "oct_31_utc_cutoff",
        })

        self.assertEqual(by_key["double_refunds"]["amount_usd"], "16842.30")
        self.assertEqual(by_key["double_refunds"]["transactions"], 43)
        self.assertEqual(by_key["double_refunds"]["unique_customers"], 43)

        retry = by_key["blind_retries_and_crashes"]
        self.assertEqual(retry["amount_usd"], "14518.45")
        self.assertEqual(retry["transactions"], 29)
        self.assertEqual(retry["sub_breakdown"]["timeout_transactions"], 19)
        self.assertEqual(retry["sub_breakdown"]["timeout_usd"], "9970.90")
        self.assertEqual(retry["sub_breakdown"]["crash_transactions"], 10)
        self.assertEqual(retry["sub_breakdown"]["crash_usd"], "4547.55")

        self.assertEqual(by_key["eur_fx_stale_rate"]["amount_usd"], "4531.95")
        self.assertEqual(by_key["eur_fx_stale_rate"]["transactions"], 1250)

        self.assertEqual(by_key["oct_31_utc_cutoff"]["amount_usd"], "5320.17")
        self.assertEqual(by_key["oct_31_utc_cutoff"]["transactions"], 18)

    def test_04_transactions_filtering_and_search(self) -> None:
        all_resp = self.client.get("/api/transactions?limit=50")
        self.assertEqual(all_resp.status_code, 200)
        all_data = all_resp.json()
        self.assertEqual(all_data["total_matching"], 1340)
        self.assertEqual(all_data["total_delta_usd"], "41212.87")
        self.assertEqual(len(all_data["transactions"]), 50)

        dup_resp = self.client.get("/api/transactions?cause=double_refunds&limit=100")
        self.assertEqual(dup_resp.status_code, 200)
        dup_data = dup_resp.json()
        self.assertEqual(dup_data["total_matching"], 43)
        self.assertEqual(dup_data["total_delta_usd"], "16842.30")

        timeout_resp = self.client.get("/api/transactions?cause=timeout_retry")
        self.assertEqual(timeout_resp.json()["total_matching"], 19)
        self.assertEqual(timeout_resp.json()["total_delta_usd"], "9970.90")

        crash_resp = self.client.get("/api/transactions?cause=worker_crash")
        self.assertEqual(crash_resp.json()["total_matching"], 10)
        self.assertEqual(crash_resp.json()["total_delta_usd"], "4547.55")

        search_resp = self.client.get("/api/transactions?search=CUST-DUP-043")
        self.assertEqual(search_resp.status_code, 200)
        self.assertGreaterEqual(search_resp.json()["total_matching"], 1)
        self.assertTrue(
            all("CUST-DUP-043" in tx["customer_id"] for tx in search_resp.json()["transactions"])
        )

    def test_05_remediation_tiers_and_clawback_block(self) -> None:
        resp = self.client.get("/api/remediation")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        cb = data["clawback_analysis"]
        self.assertEqual(cb["status"], "BLOCKED")
        self.assertFalse(cb["executed"])
        self.assertEqual(cb["naive_target_customers"], 3070)
        self.assertEqual(cb["naive_total_charge_usd"], "893763.20")
        self.assertEqual(cb["overlap_actual_double_paid"], 0)
        self.assertEqual(cb["false_positives"], 3070)
        self.assertEqual(cb["missed_actual_double_paid"], 43)
        self.assertGreater(len(cb["sample_false_positives"]), 0)

        self.assertEqual(data["actual_double_paid_total"]["customers"], 43)
        self.assertEqual(data["actual_double_paid_total"]["amount_usd"], "16842.30")
        self.assertEqual(data["actual_double_paid_total"]["silent_auto_charges_allowed"], 0)

        tiers = {t["tier_code"]: t for t in data["tiers"]}
        self.assertEqual(tiers["write_off"]["customers"], 14)
        self.assertEqual(tiers["write_off"]["amount_usd"], "189.89")
        self.assertEqual(len(tiers["write_off"]["customer_rows"]), 14)

        self.assertEqual(tiers["contact"]["customers"], 18)
        self.assertEqual(tiers["contact"]["amount_usd"], "2248.65")
        self.assertEqual(len(tiers["contact"]["customer_rows"]), 18)

        self.assertEqual(tiers["urgent_contact"]["customers"], 11)
        self.assertEqual(tiers["urgent_contact"]["amount_usd"], "14403.76")
        self.assertEqual(len(tiers["urgent_contact"]["customer_rows"]), 11)

    def test_06_post_reconcile_live_rerun(self) -> None:
        before_runs = self.client.get("/api/summary").json()["total_runs"]
        resp = self.client.post("/api/reconcile")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "reconciled")
        self.assertEqual(data["summary"]["total_discrepancy_usd"], "41212.87")
        self.assertEqual(data["summary"]["unexplained_usd"], "0.00")
        self.assertTrue(data["summary"]["exact_match"])
        self.assertEqual(data["summary"]["total_runs"], before_runs + 1)

    def test_07_direct_reconcile_engine(self) -> None:
        result = run_reconciliation(db_path=self.db_path, trigger_source="unit_test")
        self.assertEqual(result["total_discrepancy_usd"], "41212.87")
        self.assertEqual(result["unexplained_usd"], "0.00")
        self.assertTrue(result["exact_match"])


if __name__ == "__main__":
    unittest.main()
