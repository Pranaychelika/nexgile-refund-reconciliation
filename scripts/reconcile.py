"""Read-only reconciliation script auditing data/ledger.db, data/settlements/,
data/fx_rates.csv, and logs/worker/ for the October 2026 close.

Never modifies data/ledger.db or executes scripts/clawback.py.
Every number in REPORT.md can be reproduced by running:
    py -3.12 scripts/reconcile.py
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "ledger.db"
SETTLEMENTS_DIR = ROOT / "data" / "settlements"
FX_PATH = ROOT / "data" / "fx_rates.csv"
LOGS_DIR = ROOT / "logs" / "worker"


def d2(val: Any) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def load_fx_rates(path: Path = FX_PATH) -> dict[str, Decimal]:
    rates: dict[str, Decimal] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rates[row["date"]] = Decimal(row["eur_usd_rate"])
    return rates


def load_settlements(settlements_dir: Path = SETTLEMENTS_DIR) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for csv_path in sorted(settlements_dir.glob("*.csv")):
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                row["settlement_file"] = csv_path.name
                rows.append(row)
    return rows


def scan_worker_logs(logs_dir: Path = LOGS_DIR) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for lp in sorted(logs_dir.glob("*.log")):
        for line in lp.read_text(encoding="utf-8").splitlines():
            for tag in (
                "DUPLICATE_SKIP_LEDGER",
                "TIMEOUT_ASSUMED_FAILED",
                "CRASH_BEFORE_LEDGER_COMMIT",
                "closed_month=2026-11",
            ):
                if tag in line:
                    counts[tag] += 1
    return dict(counts)


def reconcile() -> dict[str, Any]:
    fx_rates = load_fx_rates()
    settlements = load_settlements()
    log_counts = scan_worker_logs()

    settlement_by_order: dict[str, list[dict[str, str]]] = defaultdict(list)
    settlement_by_ptx: dict[str, dict[str, str]] = {}
    total_settled_usd = Decimal("0.00")
    for s in settlements:
        total_settled_usd += d2(s["amount_usd"])
        settlement_by_order[s["order_id"]].append(s)
        settlement_by_ptx[s["provider_tx_id"]] = s

    # Read-only SQLite connection
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        ledger_all = [dict(r) for r in conn.execute("SELECT * FROM ledger_entries").fetchall()]
        requests_all = [dict(r) for r in conn.execute("SELECT * FROM refund_requests").fetchall()]
        naive_clawback_customers = conn.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT customer_id FROM ledger_entries
                WHERE status = 'POSTED'
                GROUP BY customer_id
                HAVING COUNT(*) > 1
            )
            """
        ).fetchone()[0]
        naive_clawback_total_usd = conn.execute(
            """
            SELECT COALESCE(SUM(total_usd), 0) FROM (
                SELECT customer_id, SUM(amount_usd) AS total_usd
                FROM ledger_entries
                WHERE status = 'POSTED'
                GROUP BY customer_id
                HAVING COUNT(*) > 1
            )
            """
        ).fetchone()[0]
    finally:
        conn.close()

    posted_oct = [
        e for e in ledger_all
        if e["status"] == "POSTED" and e["closed_month"] in ("2026-08", "2026-09", "2026-10")
    ]
    ledger_oct_usd = sum((d2(e["amount_usd"]) for e in posted_oct), Decimal("0.00"))
    raw_gap = total_settled_usd - ledger_oct_usd

    posted_by_ptx = {e["provider_tx_id"]: e for e in ledger_all if e["status"] == "POSTED" and e["provider_tx_id"]}
    posted_oct_by_ptx = {e["provider_tx_id"]: e for e in posted_oct if e["provider_tx_id"]}
    req_by_order = {r["order_id"]: r for r in requests_all}

    # Classify every single settlement row relative to Aug-Oct POSTED ledger entries
    dup_extra_rows: list[dict[str, Any]] = []
    blind_retry_rows: list[dict[str, Any]] = []
    timeout_rows: list[dict[str, Any]] = []
    crash_rows: list[dict[str, Any]] = []
    cutoff_rows: list[dict[str, Any]] = []
    fx_diff_usd = Decimal("0.00")
    fx_tx_count = 0
    fx_mismatches_verified = 0
    unexplained_usd = Decimal("0.00")
    unexplained_rows: list[str] = []

    for oid, s_list in sorted(settlement_by_order.items()):
        s_list_sorted = sorted(s_list, key=lambda x: (x["settled_at"], x["provider_tx_id"]))
        if len(s_list_sorted) > 1:
            # First payout matches ledger; extra payout(s) are duplicates
            matched = [s for s in s_list_sorted if s["provider_tx_id"] in posted_oct_by_ptx]
            extras = [s for s in s_list_sorted if s["provider_tx_id"] not in posted_oct_by_ptx]
            if len(matched) == 1 and len(extras) >= 1:
                for ex in extras:
                    dup_extra_rows.append(
                        {
                            "order_id": oid,
                            "customer_id": ex["customer_id"],
                            "provider_tx_id": ex["provider_tx_id"],
                            "amount_usd": d2(ex["amount_usd"]),
                            "settled_at": ex["settled_at"],
                            "settlement_file": ex["settlement_file"],
                        }
                    )
                continue

        # Single settlement payout for this order
        s = s_list_sorted[0]
        ptx = s["provider_tx_id"]
        if ptx in posted_oct_by_ptx:
            entry = posted_oct_by_ptx[ptx]
            diff = d2(s["amount_usd"]) - d2(entry["amount_usd"])
            if diff != Decimal("0.00"):
                if entry["currency"] == "EUR":
                    fx_diff_usd += diff
                    fx_tx_count += 1
                    true_rate = fx_rates[s["settled_at"][:10]]
                    expected_settled = (d2(entry["amount_orig"]) * true_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    if expected_settled == d2(s["amount_usd"]):
                        fx_mismatches_verified += 1
                else:
                    unexplained_usd += diff
                    unexplained_rows.append(ptx)
        elif ptx in posted_by_ptx:
            entry = posted_by_ptx[ptx]
            if entry["closed_month"] == "2026-11" and s["settled_at"].startswith("2026-10-31"):
                cutoff_rows.append(
                    {
                        "order_id": oid,
                        "provider_tx_id": ptx,
                        "amount_usd": d2(s["amount_usd"]),
                        "settled_at_utc": s["settled_at"],
                        "ledger_posted_date": entry["posted_date"],
                        "ledger_closed_month": entry["closed_month"],
                    }
                )
            else:
                unexplained_usd += d2(s["amount_usd"])
                unexplained_rows.append(ptx)
        else:
            req = req_by_order.get(oid)
            if req and req["status"] == "FAILED":
                timeout_rows.append(s)
                blind_retry_rows.append(s)
            elif req and req["status"] == "CRASHED":
                crash_rows.append(s)
                blind_retry_rows.append(s)
            else:
                unexplained_usd += d2(s["amount_usd"])
                unexplained_rows.append(ptx)

    # Also verify EUR count where diff might be 0.00 (e.g., if rate coincided)
    eur_total_in_oct = sum(1 for e in posted_oct if e["currency"] == "EUR")

    dup_usd = sum((r["amount_usd"] for r in dup_extra_rows), Decimal("0.00"))
    timeout_usd = sum((d2(r["amount_usd"]) for r in timeout_rows), Decimal("0.00"))
    crash_usd = sum((d2(r["amount_usd"]) for r in crash_rows), Decimal("0.00"))
    retry_usd = timeout_usd + crash_usd
    cutoff_usd = sum((r["amount_usd"] for r in cutoff_rows), Decimal("0.00"))

    # Customer segmentation for the double-paid customers
    small = [r for r in dup_extra_rows if r["amount_usd"] < Decimal("25.00")]
    medium = [r for r in dup_extra_rows if Decimal("25.00") <= r["amount_usd"] < Decimal("250.00")]
    large = [r for r in dup_extra_rows if r["amount_usd"] >= Decimal("250.00")]

    # Check overlap between naive clawback list and actual double-paid customers
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    try:
        naive_ids = {
            r[0]
            for r in conn.execute(
                """
                SELECT customer_id FROM ledger_entries
                WHERE status = 'POSTED'
                GROUP BY customer_id
                HAVING COUNT(*) > 1
                """
            ).fetchall()
        }
    finally:
        conn.close()
    actual_dup_ids = {r["customer_id"] for r in dup_extra_rows}
    clawback_overlap = len(naive_ids & actual_dup_ids)

    reconciled_sum = dup_usd + retry_usd + fx_diff_usd + cutoff_usd + unexplained_usd

    return {
        "total_settlements_usd": str(total_settled_usd),
        "ledger_aug_oct_usd": str(ledger_oct_usd),
        "raw_gap_usd": str(raw_gap),
        "reconciled_sum_usd": str(reconciled_sum),
        "exact_match": raw_gap == reconciled_sum == Decimal("41212.87"),
        "causes": {
            "double_refunds": {
                "amount_usd": str(dup_usd),
                "transactions": len(dup_extra_rows),
                "unique_customers": len(actual_dup_ids),
            },
            "blind_retries_and_crashes": {
                "amount_usd": str(retry_usd),
                "transactions": len(blind_retry_rows),
                "timeout_transactions": len(timeout_rows),
                "timeout_usd": str(timeout_usd),
                "crash_transactions": len(crash_rows),
                "crash_usd": str(crash_usd),
            },
            "eur_fx_stale_rate": {
                "amount_usd": str(fx_diff_usd),
                "transactions_with_diff": fx_tx_count,
                "total_eur_transactions": eur_total_in_oct,
                "formula_verified_count": fx_mismatches_verified,
            },
            "oct_31_utc_cutoff": {
                "amount_usd": str(cutoff_usd),
                "transactions": len(cutoff_rows),
            },
            "unexplained": {
                "amount_usd": str(unexplained_usd),
                "transactions": len(unexplained_rows),
            },
        },
        "worker_log_counts": log_counts,
        "clawback_analysis": {
            "naive_script_target_customers": naive_clawback_customers,
            "naive_script_total_charge_usd": str(d2(naive_clawback_total_usd)),
            "overlap_with_actual_double_paid": clawback_overlap,
            "false_positives": naive_clawback_customers - clawback_overlap,
            "missed_actual_double_paid": len(actual_dup_ids) - clawback_overlap,
        },
        "customer_remediation_tiers": {
            "small_under_25_write_off": {
                "customers": len(small),
                "amount_usd": str(sum((r["amount_usd"] for r in small), Decimal("0.00"))),
                "min_usd": str(min((r["amount_usd"] for r in small), default=Decimal("0.00"))),
                "max_usd": str(max((r["amount_usd"] for r in small), default=Decimal("0.00"))),
            },
            "medium_25_to_249_99_contact": {
                "customers": len(medium),
                "amount_usd": str(sum((r["amount_usd"] for r in medium), Decimal("0.00"))),
                "min_usd": str(min((r["amount_usd"] for r in medium), default=Decimal("0.00"))),
                "max_usd": str(max((r["amount_usd"] for r in medium), default=Decimal("0.00"))),
            },
            "large_250_plus_urgent_contact": {
                "customers": len(large),
                "amount_usd": str(sum((r["amount_usd"] for r in large), Decimal("0.00"))),
                "min_usd": str(min((r["amount_usd"] for r in large), default=Decimal("0.00"))),
                "max_usd": str(max((r["amount_usd"] for r in large), default=Decimal("0.00"))),
            },
        },
    }


def main() -> None:
    report = reconcile()
    print(json.dumps(report, indent=2))
    assert report["exact_match"], f"Gap mismatch: {report['raw_gap_usd']} vs {report['reconciled_sum_usd']}"


if __name__ == "__main__":
    main()
