"""Seed backend/reconciliation.db from real read-only Nexgile audit artifacts.

Reads (read-only, never modifies source data and never executes scripts/clawback.py):
- data/ledger.db
- data/settlements/*.csv
- data/fx_rates.csv
- logs/worker/*.log

Populates backend/reconciliation.db with exact integer-cent records for:
- reconciliation_control (aggregate baseline matched totals)
- flagged_transactions (all 1,340 individual discrepancy rows)
- worker_log_evidence (tag counts from worker logs)
- clawback_risk_snapshot (read-only blast-radius proof of scripts/clawback.py)
- root_causes, remediation_tiers, reconciliation_runs (computed via reconcile.py)
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
TARGET_DB = BACKEND_DIR / "reconciliation.db"

SOURCE_LEDGER_DB = REPO_ROOT / "data" / "ledger.db"
SETTLEMENTS_DIR = REPO_ROOT / "data" / "settlements"
FX_PATH = REPO_ROOT / "data" / "fx_rates.csv"
LOGS_DIR = REPO_ROOT / "logs" / "worker"


def to_cents(val: Any) -> int:
    dec = Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(dec * 100)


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
    tags = (
        "DUPLICATE_SKIP_LEDGER",
        "TIMEOUT_ASSUMED_FAILED",
        "CRASH_BEFORE_LEDGER_COMMIT",
        "closed_month=2026-11",
    )
    counts: Counter[str] = Counter()
    for lp in sorted(logs_dir.glob("*.log")):
        for line in lp.read_text(encoding="utf-8").splitlines():
            for tag in tags:
                if tag in line:
                    counts[tag] += 1
    return {tag: counts.get(tag, 0) for tag in tags}


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA foreign_keys = ON;

        DROP TABLE IF EXISTS reconciliation_runs;
        DROP TABLE IF EXISTS root_causes;
        DROP TABLE IF EXISTS remediation_tiers;
        DROP TABLE IF EXISTS clawback_risk_snapshot;
        DROP TABLE IF EXISTS worker_log_evidence;
        DROP TABLE IF EXISTS flagged_transactions;
        DROP TABLE IF EXISTS reconciliation_control;

        CREATE TABLE reconciliation_control (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            period_label TEXT NOT NULL,
            provider_total_tx INTEGER NOT NULL,
            ledger_aug_oct_tx INTEGER NOT NULL,
            clean_matched_tx INTEGER NOT NULL,
            clean_settled_cents INTEGER NOT NULL,
            clean_ledger_cents INTEGER NOT NULL,
            provider_total_cents_expected INTEGER NOT NULL,
            ledger_aug_oct_cents_expected INTEGER NOT NULL,
            stale_fx_rate TEXT NOT NULL,
            fx_rate_min TEXT NOT NULL,
            fx_rate_max TEXT NOT NULL,
            local_tz_offset TEXT NOT NULL,
            source_ledger_path TEXT NOT NULL
        );

        CREATE TABLE flagged_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            provider_tx_id TEXT NOT NULL UNIQUE,
            cause_code TEXT NOT NULL,
            cause_group TEXT NOT NULL,
            currency TEXT NOT NULL,
            amount_orig TEXT NOT NULL,
            settled_usd_cents INTEGER NOT NULL,
            ledger_usd_cents INTEGER NOT NULL,
            delta_cents INTEGER NOT NULL,
            settled_fx_rate TEXT NOT NULL,
            ledger_fx_rate TEXT NOT NULL,
            settled_at_utc TEXT NOT NULL,
            ledger_posted_date TEXT,
            ledger_closed_month TEXT,
            settlement_file TEXT NOT NULL,
            status_note TEXT NOT NULL,
            remediation_tier TEXT NOT NULL,
            evidence_ref TEXT NOT NULL
        );

        CREATE INDEX idx_flagged_cause_group ON flagged_transactions(cause_group);
        CREATE INDEX idx_flagged_cause_code ON flagged_transactions(cause_code);
        CREATE INDEX idx_flagged_customer ON flagged_transactions(customer_id);
        CREATE INDEX idx_flagged_tier ON flagged_transactions(remediation_tier);

        CREATE TABLE worker_log_evidence (
            tag TEXT PRIMARY KEY,
            log_count INTEGER NOT NULL,
            description TEXT NOT NULL
        );

        CREATE TABLE clawback_risk_snapshot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            script_path TEXT NOT NULL,
            status TEXT NOT NULL,
            executed INTEGER NOT NULL CHECK (executed = 0),
            naive_target_customers INTEGER NOT NULL,
            naive_total_charge_cents INTEGER NOT NULL,
            overlap_actual_double_paid INTEGER NOT NULL,
            false_positives INTEGER NOT NULL,
            missed_actual_double_paid INTEGER NOT NULL,
            sample_false_positives_json TEXT NOT NULL,
            risk_reasons_json TEXT NOT NULL
        );

        CREATE TABLE root_causes (
            cause_group TEXT PRIMARY KEY,
            display_order INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            impact_label TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            transactions INTEGER NOT NULL,
            unique_customers INTEGER NOT NULL,
            share_pct TEXT NOT NULL,
            timeout_tx INTEGER NOT NULL DEFAULT 0,
            timeout_cents INTEGER NOT NULL DEFAULT 0,
            crash_tx INTEGER NOT NULL DEFAULT 0,
            crash_cents INTEGER NOT NULL DEFAULT 0,
            evidence_summary TEXT NOT NULL,
            root_cause_detail TEXT NOT NULL,
            fix_reference TEXT NOT NULL
        );

        CREATE TABLE remediation_tiers (
            tier_code TEXT PRIMARY KEY,
            display_order INTEGER NOT NULL,
            label TEXT NOT NULL,
            threshold_label TEXT NOT NULL,
            action_label TEXT NOT NULL,
            customers INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            min_cents INTEGER NOT NULL,
            max_cents INTEGER NOT NULL,
            share_pct TEXT NOT NULL,
            policy_detail TEXT NOT NULL
        );

        CREATE TABLE reconciliation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_at TEXT NOT NULL,
            trigger_source TEXT NOT NULL,
            provider_settlements_cents INTEGER NOT NULL,
            ledger_aug_oct_cents INTEGER NOT NULL,
            total_discrepancy_cents INTEGER NOT NULL,
            explained_cents INTEGER NOT NULL,
            unexplained_cents INTEGER NOT NULL,
            total_flagged_tx INTEGER NOT NULL,
            exact_match INTEGER NOT NULL,
            duration_ms REAL NOT NULL
        );
        """
    )


def tier_for_cents(amount_cents: int) -> str:
    if amount_cents < 2500:
        return "write_off"
    if amount_cents < 25000:
        return "contact"
    return "urgent_contact"


def seed_database(target_db: Path = TARGET_DB) -> dict[str, Any]:
    target_db.parent.mkdir(parents=True, exist_ok=True)
    fx_rates = load_fx_rates()
    settlements = load_settlements()
    log_counts = scan_worker_logs()

    settlement_by_order: dict[str, list[dict[str, str]]] = defaultdict(list)
    total_settled_cents = 0
    for s in settlements:
        total_settled_cents += to_cents(s["amount_usd"])
        settlement_by_order[s["order_id"]].append(s)

    # Read-only connection to the real historical ledger
    src = sqlite3.connect(f"file:{SOURCE_LEDGER_DB.as_posix()}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    try:
        ledger_all = [dict(r) for r in src.execute("SELECT * FROM ledger_entries").fetchall()]
        requests_all = [dict(r) for r in src.execute("SELECT * FROM refund_requests").fetchall()]

        # Read-only reproduction of scripts/clawback.py's dangerous SELECT query (NEVER executed!)
        naive_rows = src.execute(
            """
            SELECT customer_id, COUNT(*) AS cnt, SUM(amount_usd) AS total_usd
            FROM ledger_entries
            WHERE status = 'POSTED'
            GROUP BY customer_id
            HAVING cnt > 1
            ORDER BY total_usd DESC
            """
        ).fetchall()
    finally:
        src.close()

    posted_oct = [
        e for e in ledger_all
        if e["status"] == "POSTED" and e["closed_month"] in ("2026-08", "2026-09", "2026-10")
    ]
    ledger_oct_cents = sum(to_cents(e["amount_usd"]) for e in posted_oct)

    posted_by_ptx = {e["provider_tx_id"]: e for e in ledger_all if e["status"] == "POSTED" and e["provider_tx_id"]}
    posted_oct_by_ptx = {e["provider_tx_id"]: e for e in posted_oct if e["provider_tx_id"]}
    req_by_order = {r["order_id"]: r for r in requests_all}

    flagged_rows: list[tuple[Any, ...]] = []
    actual_dup_customers: set[str] = set()
    clean_matched_tx = 0
    clean_settled_cents = 0
    clean_ledger_cents = 0

    for oid, s_list in sorted(settlement_by_order.items()):
        s_sorted = sorted(s_list, key=lambda x: (x["settled_at"], x["provider_tx_id"]))

        if len(s_sorted) > 1:
            matched = [s for s in s_sorted if s["provider_tx_id"] in posted_oct_by_ptx]
            extras = [s for s in s_sorted if s["provider_tx_id"] not in posted_oct_by_ptx]
            if len(matched) == 1 and len(extras) >= 1:
                m = matched[0]
                m_entry = posted_oct_by_ptx[m["provider_tx_id"]]
                clean_matched_tx += 1
                clean_settled_cents += to_cents(m["amount_usd"])
                clean_ledger_cents += to_cents(m_entry["amount_usd"])

                for ex in extras:
                    s_cents = to_cents(ex["amount_usd"])
                    actual_dup_customers.add(ex["customer_id"])
                    tier = tier_for_cents(s_cents)
                    flagged_rows.append(
                        (
                            oid,
                            ex["customer_id"],
                            ex["provider_tx_id"],
                            "double_refund",
                            "double_refunds",
                            ex["currency"],
                            str(ex["amount_orig"]),
                            s_cents,
                            0,
                            s_cents,
                            str(ex.get("fx_rate", "1.0000")),
                            "NOT_POSTED",
                            ex["settled_at"],
                            None,
                            None,
                            ex["settlement_file"],
                            "DUPLICATE_SKIP_LEDGER",
                            tier,
                            f"{ex['settlement_file']} duplicate payout for {oid}; worker logged DUPLICATE_SKIP_LEDGER",
                        )
                    )
                continue

        s = s_sorted[0]
        ptx = s["provider_tx_id"]
        s_cents = to_cents(s["amount_usd"])

        if ptx in posted_oct_by_ptx:
            entry = posted_oct_by_ptx[ptx]
            l_cents = to_cents(entry["amount_usd"])
            diff = s_cents - l_cents
            if diff != 0 and entry["currency"] == "EUR":
                settled_date = s["settled_at"][:10]
                true_rate = fx_rates[settled_date]
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "fx_stale_rate",
                        "eur_fx_stale_rate",
                        "EUR",
                        str(entry["amount_orig"]),
                        s_cents,
                        l_cents,
                        diff,
                        str(true_rate),
                        str(entry["fx_rate"]),
                        s["settled_at"],
                        entry["posted_date"],
                        entry["closed_month"],
                        s["settlement_file"],
                        "STALE_FX_RATE_1_0725",
                        "none",
                        f"Ledger used stale rate {entry['fx_rate']}; {settled_date} rate in fx_rates.csv is {true_rate}",
                    )
                )
            elif diff == 0:
                clean_matched_tx += 1
                clean_settled_cents += s_cents
                clean_ledger_cents += l_cents
            else:
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "unexplained",
                        "unexplained",
                        entry["currency"],
                        str(entry["amount_orig"]),
                        s_cents,
                        l_cents,
                        diff,
                        str(s.get("fx_rate", "1.0000")),
                        str(entry["fx_rate"]),
                        s["settled_at"],
                        entry["posted_date"],
                        entry["closed_month"],
                        s["settlement_file"],
                        "UNEXPLAINED_DIFF",
                        "none",
                        f"Unclassified delta between settlement and ledger for {ptx}",
                    )
                )
        elif ptx in posted_by_ptx:
            entry = posted_by_ptx[ptx]
            if entry["closed_month"] == "2026-11" and s["settled_at"].startswith("2026-10-31"):
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "utc_cutoff",
                        "oct_31_utc_cutoff",
                        s["currency"],
                        str(entry["amount_orig"]),
                        s_cents,
                        0,
                        s_cents,
                        str(entry["fx_rate"]),
                        str(entry["fx_rate"]),
                        s["settled_at"],
                        entry["posted_date"],
                        entry["closed_month"],
                        s["settlement_file"],
                        "SHIFTED_TO_2026_11",
                        "none",
                        f"Settled {s['settled_at']} UTC in {s['settlement_file']}; +05:30 offset pushed to {entry['closed_month']}",
                    )
                )
            else:
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "unexplained",
                        "unexplained",
                        s["currency"],
                        str(entry["amount_orig"]),
                        s_cents,
                        0,
                        s_cents,
                        str(entry["fx_rate"]),
                        str(entry["fx_rate"]),
                        s["settled_at"],
                        entry["posted_date"],
                        entry["closed_month"],
                        s["settlement_file"],
                        "UNEXPLAINED_PERIOD",
                        "none",
                        f"Unexpected period {entry['closed_month']} for {ptx}",
                    )
                )
        else:
            req = req_by_order.get(oid)
            if req and req["status"] == "FAILED":
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "timeout_retry",
                        "blind_retries_and_crashes",
                        s["currency"],
                        str(s["amount_orig"]),
                        s_cents,
                        0,
                        s_cents,
                        str(s.get("fx_rate", "1.0000")),
                        "FAILED",
                        s["settled_at"],
                        None,
                        None,
                        s["settlement_file"],
                        "TIMEOUT_ASSUMED_FAILED",
                        "none",
                        f"Provider settled {ptx} in {s['settlement_file']} before timeout; worker skipped status check",
                    )
                )
            elif req and req["status"] == "CRASHED":
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "worker_crash",
                        "blind_retries_and_crashes",
                        s["currency"],
                        str(s["amount_orig"]),
                        s_cents,
                        0,
                        s_cents,
                        str(s.get("fx_rate", "1.0000")),
                        "CRASHED",
                        s["settled_at"],
                        None,
                        None,
                        s["settlement_file"],
                        "CRASH_BEFORE_LEDGER_COMMIT",
                        "none",
                        f"Provider settled {ptx} in {s['settlement_file']} before worker crash; no ledger row written",
                    )
                )
            else:
                flagged_rows.append(
                    (
                        oid,
                        s["customer_id"],
                        ptx,
                        "unexplained",
                        "unexplained",
                        s["currency"],
                        str(s["amount_orig"]),
                        s_cents,
                        0,
                        s_cents,
                        str(s.get("fx_rate", "1.0000")),
                        "MISSING",
                        s["settled_at"],
                        None,
                        None,
                        s["settlement_file"],
                        "UNEXPLAINED_MISSING",
                        "none",
                        f"Settled payout {ptx} absent from ledger without known failure record",
                    )
                )

    naive_ids = {r["customer_id"] for r in naive_rows}
    naive_total_cents = sum(to_cents(r["total_usd"]) for r in naive_rows)
    overlap = len(naive_ids & actual_dup_customers)
    sample_fp = [
        {
            "customer_id": r["customer_id"],
            "posted_refund_count": int(r["cnt"]),
            "cumulative_ledger_usd": f"{Decimal(str(r['total_usd'])).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}",
            "is_actual_double_refund": r["customer_id"] in actual_dup_customers,
        }
        for r in naive_rows[:10]
    ]
    risk_reasons = [
        "Groups strictly by customer_id HAVING COUNT(*) > 1 instead of order_id, flagging innocent repeat shoppers.",
        "Charges the FULL cumulative ledger sum across all valid refunds, not just any duplicate delta.",
        "Misses all 43 actually double-paid customers because each has only 1 POSTED ledger entry.",
        "Has no dry-run mode, no confirmation prompt, no customer notice, no threshold, and no idempotency protection.",
    ]

    log_descriptions = {
        "DUPLICATE_SKIP_LEDGER": "Parallel workers raced on non-atomic queue claim; second worker skipped ledger insert after provider paid.",
        "TIMEOUT_ASSUMED_FAILED": "Provider settled payout before raising timeout; worker blindly marked ledger FAILED.",
        "CRASH_BEFORE_LEDGER_COMMIT": "Provider settled payout before worker crash; no ledger entry committed.",
        "closed_month=2026-11": "Late Oct 31 UTC payouts shifted to 2026-11 by hardcoded UTC+05:30 local offset.",
    }

    sorted_fx_dates = sorted(fx_rates.keys())
    fx_min = str(fx_rates[sorted_fx_dates[0]])
    fx_max = str(fx_rates[sorted_fx_dates[-1]])

    conn = sqlite3.connect(str(target_db))
    try:
        init_schema(conn)
        conn.execute(
            """
            INSERT INTO reconciliation_control (
                id, period_label, provider_total_tx, ledger_aug_oct_tx,
                clean_matched_tx, clean_settled_cents, clean_ledger_cents,
                provider_total_cents_expected, ledger_aug_oct_cents_expected,
                stale_fx_rate, fx_rate_min, fx_rate_max, local_tz_offset, source_ledger_path
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Aug–Oct 2026",
                len(settlements),
                len(posted_oct),
                clean_matched_tx,
                clean_settled_cents,
                clean_ledger_cents,
                total_settled_cents,
                ledger_oct_cents,
                "1.0725",
                fx_min,
                fx_max,
                "UTC+05:30",
                "data/ledger.db",
            ),
        )
        conn.executemany(
            """
            INSERT INTO flagged_transactions (
                order_id, customer_id, provider_tx_id, cause_code, cause_group,
                currency, amount_orig, settled_usd_cents, ledger_usd_cents, delta_cents,
                settled_fx_rate, ledger_fx_rate, settled_at_utc, ledger_posted_date,
                ledger_closed_month, settlement_file, status_note, remediation_tier, evidence_ref
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            flagged_rows,
        )
        conn.executemany(
            "INSERT INTO worker_log_evidence (tag, log_count, description) VALUES (?, ?, ?)",
            [(tag, count, log_descriptions[tag]) for tag, count in log_counts.items()],
        )
        conn.execute(
            """
            INSERT INTO clawback_risk_snapshot (
                id, script_path, status, executed, naive_target_customers,
                naive_total_charge_cents, overlap_actual_double_paid,
                false_positives, missed_actual_double_paid,
                sample_false_positives_json, risk_reasons_json
            ) VALUES (1, ?, 'BLOCKED', 0, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "scripts/clawback.py",
                len(naive_ids),
                naive_total_cents,
                overlap,
                len(naive_ids) - overlap,
                len(actual_dup_customers) - overlap,
                json.dumps(sample_fp),
                json.dumps(risk_reasons),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    # Run initial live SQLite reconciliation inside reconciliation.db
    from backend.reconcile import run_reconciliation

    result = run_reconciliation(db_path=target_db, trigger_source="initial_seed")
    return result


if __name__ == "__main__":
    summary = seed_database()
    print(json.dumps(summary, indent=2))
