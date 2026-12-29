"""Live SQLite reconciliation engine over backend/reconciliation.db.

Computes EVERY metric, root-cause total, remediation tier, and discrepancy check
directly from SQLite tables using integer-cent arithmetic (zero hardcoded UI values,
zero float drift, zero execution of scripts/clawback.py).
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BACKEND_DIR / "reconciliation.db"

CAUSE_METADATA: dict[str, dict[str, Any]] = {
    "double_refunds": {
        "display_order": 1,
        "title": "Double Refunds",
        "category": "true_cash_loss",
        "impact_label": "Actual Cash Paid Twice",
        "evidence_summary": "43 duplicate order_id rows in data/settlements/*.csv; 43 DUPLICATE_SKIP_LEDGER lines in logs/worker/*.log; only 1 POSTED ledger row per order.",
        "root_cause_detail": "Missing checkout idempotency_key validation combined with non-atomic SELECT -> sleep -> UPDATE queue claims across 4 parallel workers allowed two workers to settle the same refund.",
        "fix_reference": "ledger/db.py (40a48b8), checkout/api.py & worker/queue.py (de3ef92)",
    },
    "blind_retries_and_crashes": {
        "display_order": 2,
        "title": "Blind Retries & Crashes",
        "category": "missing_ledger",
        "impact_label": "Valid Payout Missing From Ledger",
        "evidence_summary": "19 TIMEOUT_ASSUMED_FAILED + 10 CRASH_BEFORE_LEDGER_COMMIT rows settled in provider CSVs but absent from posted ledger entries.",
        "root_cause_detail": "Payment provider committed SETTLED payouts before raising timeouts or simulated worker crashes. Workers retried blindly without calling provider.get_refund_status(idempotency_key).",
        "fix_reference": "worker/processor.py (a1960cf)",
    },
    "eur_fx_stale_rate": {
        "display_order": 3,
        "title": "Stale EUR/USD FX Rate",
        "category": "accounting_fx",
        "impact_label": "Accounting FX Understatement",
        "evidence_summary": "All 1,250 EUR posted rows used frozen rate 1.0725 (2026-08-01), while daily data/fx_rates.csv rose from 1.0725 to 1.1213.",
        "root_cause_detail": "FXRates cached only the first CSV row and ignored the transaction date parameter, plus rounded with binary float instead of Decimal ROUND_HALF_UP.",
        "fix_reference": "ledger/fx.py (bc844d4)",
    },
    "oct_31_utc_cutoff": {
        "display_order": 4,
        "title": "Oct 31 UTC Cutoff Shift",
        "category": "timing_cutoff",
        "impact_label": "Month-End Period Mismatch",
        "evidence_summary": "18 late 2026-10-31 UTC payouts (18:35Z–23:24Z) settled in 2026-10-31.csv but posted under closed_month='2026-11'.",
        "root_cause_detail": "Hardcoded UTC+05:30 LOCAL_OFFSET shifted late October 31 UTC timestamps past midnight into November 1 before deriving posted_date and closed_month.",
        "fix_reference": "ledger/db.py (40a48b8)",
    },
}

TIER_METADATA: dict[str, dict[str, Any]] = {
    "write_off": {
        "display_order": 1,
        "label": "Under $25 (Write-off)",
        "threshold_label": "< $25.00",
        "action_label": "Write Off",
        "policy_detail": "Leave alone and write off. Support handling, chargeback fees, and customer churn risk outweigh the small duplicate payout.",
    },
    "contact": {
        "display_order": 2,
        "label": "$25–$249.99 (Contact)",
        "threshold_label": "$25.00 – $249.99",
        "action_label": "Voluntary Return Outreach",
        "policy_detail": "Do not auto-charge. Send a transparent apology email with both payout receipts and offer a voluntary return link or consented adjustment.",
    },
    "urgent_contact": {
        "display_order": 3,
        "label": "$250+ (Urgent Contact)",
        "threshold_label": "≥ $250.00",
        "action_label": "Urgent Finance Escalation",
        "policy_detail": "Priority formal outreach by Finance & Support with full audit receipts. Re-charge only with written customer authorization or approved contractual notice.",
    },
}


def cents_to_str(cents: int) -> str:
    return f"{(Decimal(cents) / Decimal(100)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def cents_to_float(cents: int) -> float:
    return float((Decimal(cents) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pct_str(part: int, total: int) -> str:
    if total == 0:
        return "0.00"
    val = (Decimal(part) * Decimal(100) / Decimal(total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{val:.2f}"


def connect_db(db_path: Path = DEFAULT_DB_PATH, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 30000")
    conn.row_factory = sqlite3.Row
    return conn


def run_reconciliation(
    db_path: Path = DEFAULT_DB_PATH,
    trigger_source: str = "manual_api",
) -> dict[str, Any]:
    """Recompute all root-cause and remediation aggregates live from SQLite inside a transaction."""
    t0 = time.perf_counter()
    conn = connect_db(db_path, readonly=False)
    try:
        conn.execute("BEGIN IMMEDIATE")
        ctrl = conn.execute("SELECT * FROM reconciliation_control WHERE id = 1").fetchone()
        if ctrl is None:
            raise RuntimeError("reconciliation.db is not seeded. Run backend/seed.py first.")

        flagged_totals = conn.execute(
            """
            SELECT
                COUNT(*) AS cnt,
                COALESCE(SUM(settled_usd_cents), 0) AS settled_cents,
                COALESCE(SUM(ledger_usd_cents), 0) AS ledger_cents,
                COALESCE(SUM(delta_cents), 0) AS delta_cents
            FROM flagged_transactions
            """
        ).fetchone()

        provider_total_cents = int(ctrl["clean_settled_cents"]) + int(flagged_totals["settled_cents"])
        ledger_aug_oct_cents = int(ctrl["clean_ledger_cents"]) + int(flagged_totals["ledger_cents"])
        total_discrepancy_cents = provider_total_cents - ledger_aug_oct_cents

        # Live SQL aggregation by cause_group
        group_rows = conn.execute(
            """
            SELECT
                cause_group,
                COUNT(*) AS tx_count,
                COUNT(DISTINCT customer_id) AS unique_customers,
                COALESCE(SUM(delta_cents), 0) AS amount_cents
            FROM flagged_transactions
            GROUP BY cause_group
            """
        ).fetchall()
        group_map = {r["cause_group"]: r for r in group_rows}

        retry_split = conn.execute(
            """
            SELECT
                cause_code,
                COUNT(*) AS tx_count,
                COALESCE(SUM(delta_cents), 0) AS amount_cents
            FROM flagged_transactions
            WHERE cause_group = 'blind_retries_and_crashes'
            GROUP BY cause_code
            """
        ).fetchall()
        split_map = {r["cause_code"]: r for r in retry_split}
        timeout_row = split_map.get("timeout_retry")
        crash_row = split_map.get("worker_crash")

        conn.execute("DELETE FROM root_causes")
        explained_cents = 0
        for code, meta in CAUSE_METADATA.items():
            row = group_map.get(code)
            amt = int(row["amount_cents"]) if row else 0
            tx_cnt = int(row["tx_count"]) if row else 0
            uniq_cust = int(row["unique_customers"]) if row else 0
            explained_cents += amt

            t_tx = int(timeout_row["tx_count"]) if code == "blind_retries_and_crashes" and timeout_row else 0
            t_cents = int(timeout_row["amount_cents"]) if code == "blind_retries_and_crashes" and timeout_row else 0
            c_tx = int(crash_row["tx_count"]) if code == "blind_retries_and_crashes" and crash_row else 0
            c_cents = int(crash_row["amount_cents"]) if code == "blind_retries_and_crashes" and crash_row else 0

            conn.execute(
                """
                INSERT INTO root_causes (
                    cause_group, display_order, title, category, impact_label,
                    amount_cents, transactions, unique_customers, share_pct,
                    timeout_tx, timeout_cents, crash_tx, crash_cents,
                    evidence_summary, root_cause_detail, fix_reference
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    meta["display_order"],
                    meta["title"],
                    meta["category"],
                    meta["impact_label"],
                    amt,
                    tx_cnt,
                    uniq_cust,
                    pct_str(amt, total_discrepancy_cents),
                    t_tx,
                    t_cents,
                    c_tx,
                    c_cents,
                    meta["evidence_summary"],
                    meta["root_cause_detail"],
                    meta["fix_reference"],
                ),
            )

        # Unexplained remainder row computed directly from DB
        unexplained_row = group_map.get("unexplained")
        unexplained_from_rows = int(unexplained_row["amount_cents"]) if unexplained_row else 0
        unexplained_cents = (total_discrepancy_cents - explained_cents) + unexplained_from_rows
        if unexplained_from_rows != 0:
            unexplained_cents = total_discrepancy_cents - explained_cents

        # Live SQL aggregation for customer remediation tiers (double refunds only)
        tier_rows = conn.execute(
            """
            SELECT
                remediation_tier,
                COUNT(DISTINCT customer_id) AS customers,
                COALESCE(SUM(delta_cents), 0) AS amount_cents,
                COALESCE(MIN(delta_cents), 0) AS min_cents,
                COALESCE(MAX(delta_cents), 0) AS max_cents
            FROM flagged_transactions
            WHERE cause_code = 'double_refund'
            GROUP BY remediation_tier
            """
        ).fetchall()
        tier_map = {r["remediation_tier"]: r for r in tier_rows}
        total_dup_cents = sum(int(r["amount_cents"]) for r in tier_rows)

        conn.execute("DELETE FROM remediation_tiers")
        for tier_code, meta in TIER_METADATA.items():
            tr = tier_map.get(tier_code)
            cust_cnt = int(tr["customers"]) if tr else 0
            amt_c = int(tr["amount_cents"]) if tr else 0
            min_c = int(tr["min_cents"]) if tr else 0
            max_c = int(tr["max_cents"]) if tr else 0
            conn.execute(
                """
                INSERT INTO remediation_tiers (
                    tier_code, display_order, label, threshold_label, action_label,
                    customers, amount_cents, min_cents, max_cents, share_pct, policy_detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tier_code,
                    meta["display_order"],
                    meta["label"],
                    meta["threshold_label"],
                    meta["action_label"],
                    cust_cnt,
                    amt_c,
                    min_c,
                    max_c,
                    pct_str(amt_c, total_dup_cents),
                    meta["policy_detail"],
                ),
            )

        exact_match = 1 if (unexplained_cents == 0 and explained_cents == total_discrepancy_cents) else 0
        run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)

        cur = conn.execute(
            """
            INSERT INTO reconciliation_runs (
                run_at, trigger_source, provider_settlements_cents, ledger_aug_oct_cents,
                total_discrepancy_cents, explained_cents, unexplained_cents,
                total_flagged_tx, exact_match, duration_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_at,
                trigger_source,
                provider_total_cents,
                ledger_aug_oct_cents,
                total_discrepancy_cents,
                explained_cents,
                unexplained_cents,
                int(flagged_totals["cnt"]),
                exact_match,
                duration_ms,
            ),
        )
        run_id = int(cur.lastrowid)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    summary = get_summary(db_path=db_path)
    summary["run_id"] = run_id
    summary["duration_ms"] = duration_ms
    return summary


def get_summary(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = connect_db(db_path, readonly=True)
    try:
        ctrl = conn.execute("SELECT * FROM reconciliation_control WHERE id = 1").fetchone()
        latest = conn.execute(
            "SELECT * FROM reconciliation_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        run_count = conn.execute("SELECT COUNT(*) FROM reconciliation_runs").fetchone()[0]
        dup_row = conn.execute(
            "SELECT amount_cents, transactions, unique_customers FROM root_causes WHERE cause_group = 'double_refunds'"
        ).fetchone()
        clawback = conn.execute(
            "SELECT naive_target_customers, naive_total_charge_cents, executed, status FROM clawback_risk_snapshot WHERE id = 1"
        ).fetchone()
        logs = [
            dict(r)
            for r in conn.execute("SELECT tag, log_count, description FROM worker_log_evidence ORDER BY tag").fetchall()
        ]
        recent_runs = [
            {
                "id": int(r["id"]),
                "run_at": r["run_at"],
                "trigger_source": r["trigger_source"],
                "total_discrepancy_usd": cents_to_str(int(r["total_discrepancy_cents"])),
                "unexplained_usd": cents_to_str(int(r["unexplained_cents"])),
                "total_flagged_tx": int(r["total_flagged_tx"]),
                "exact_match": bool(r["exact_match"]),
                "duration_ms": float(r["duration_ms"]),
            }
            for r in conn.execute(
                "SELECT * FROM reconciliation_runs ORDER BY id DESC LIMIT 8"
            ).fetchall()
        ]
    finally:
        conn.close()

    if latest is None:
        raise RuntimeError("No reconciliation runs found in reconciliation.db")

    provider_cents = int(latest["provider_settlements_cents"])
    ledger_cents = int(latest["ledger_aug_oct_cents"])
    gap_cents = int(latest["total_discrepancy_cents"])
    unexplained_cents = int(latest["unexplained_cents"])
    true_cash_loss_cents = int(dup_row["amount_cents"]) if dup_row else 0
    accounting_adj_cents = gap_cents - true_cash_loss_cents

    return {
        "period_label": ctrl["period_label"],
        "provider_settlements_usd": cents_to_str(provider_cents),
        "provider_settlements_value": cents_to_float(provider_cents),
        "provider_total_tx": int(ctrl["provider_total_tx"]),
        "ledger_aug_oct_usd": cents_to_str(ledger_cents),
        "ledger_aug_oct_value": cents_to_float(ledger_cents),
        "ledger_aug_oct_tx": int(ctrl["ledger_aug_oct_tx"]),
        "total_discrepancy_usd": cents_to_str(gap_cents),
        "total_discrepancy_value": cents_to_float(gap_cents),
        "explained_usd": cents_to_str(int(latest["explained_cents"])),
        "unexplained_usd": cents_to_str(unexplained_cents),
        "unexplained_value": cents_to_float(unexplained_cents),
        "total_flagged_tx": int(latest["total_flagged_tx"]),
        "exact_match": bool(latest["exact_match"]),
        "true_cash_loss_usd": cents_to_str(true_cash_loss_cents),
        "true_cash_loss_value": cents_to_float(true_cash_loss_cents),
        "true_cash_loss_customers": int(dup_row["unique_customers"]) if dup_row else 0,
        "accounting_and_timing_usd": cents_to_str(accounting_adj_cents),
        "accounting_and_timing_value": cents_to_float(accounting_adj_cents),
        "stale_fx_rate": ctrl["stale_fx_rate"],
        "fx_rate_range": f"{ctrl['fx_rate_min']} – {ctrl['fx_rate_max']}",
        "local_tz_offset": ctrl["local_tz_offset"],
        "clawback_blocked": {
            "status": clawback["status"],
            "executed": bool(clawback["executed"]),
            "false_positive_customers": int(clawback["naive_target_customers"]),
            "total_at_risk_usd": cents_to_str(int(clawback["naive_total_charge_cents"])),
        },
        "worker_log_evidence": logs,
        "last_run": {
            "id": int(latest["id"]),
            "run_at": latest["run_at"],
            "trigger_source": latest["trigger_source"],
            "duration_ms": float(latest["duration_ms"]),
        },
        "total_runs": int(run_count),
        "recent_runs": recent_runs,
    }


def get_causes(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = connect_db(db_path, readonly=True)
    try:
        rows = conn.execute("SELECT * FROM root_causes ORDER BY display_order").fetchall()
        latest = conn.execute("SELECT * FROM reconciliation_runs ORDER BY id DESC LIMIT 1").fetchone()
        unexplained_tx = conn.execute(
            "SELECT COUNT(*) FROM flagged_transactions WHERE cause_group = 'unexplained'"
        ).fetchone()[0]
    finally:
        conn.close()

    causes = []
    for r in rows:
        item = {
            "cause_group": r["cause_group"],
            "display_order": int(r["display_order"]),
            "title": r["title"],
            "category": r["category"],
            "impact_label": r["impact_label"],
            "amount_usd": cents_to_str(int(r["amount_cents"])),
            "amount_value": cents_to_float(int(r["amount_cents"])),
            "transactions": int(r["transactions"]),
            "unique_customers": int(r["unique_customers"]),
            "share_pct": float(r["share_pct"]),
            "evidence_summary": r["evidence_summary"],
            "root_cause_detail": r["root_cause_detail"],
            "fix_reference": r["fix_reference"],
        }
        if r["cause_group"] == "blind_retries_and_crashes":
            item["sub_breakdown"] = {
                "timeout_transactions": int(r["timeout_tx"]),
                "timeout_usd": cents_to_str(int(r["timeout_cents"])),
                "timeout_value": cents_to_float(int(r["timeout_cents"])),
                "crash_transactions": int(r["crash_tx"]),
                "crash_usd": cents_to_str(int(r["crash_cents"])),
                "crash_value": cents_to_float(int(r["crash_cents"])),
            }
        causes.append(item)

    unexplained_cents = int(latest["unexplained_cents"]) if latest else 0
    total_gap_cents = int(latest["total_discrepancy_cents"]) if latest else 0

    return {
        "total_discrepancy_usd": cents_to_str(total_gap_cents),
        "explained_usd": cents_to_str(total_gap_cents - unexplained_cents),
        "unexplained": {
            "cause_group": "unexplained",
            "title": "Unexplained Remainder",
            "amount_usd": cents_to_str(unexplained_cents),
            "amount_value": cents_to_float(unexplained_cents),
            "transactions": int(unexplained_tx),
            "exact_zero": unexplained_cents == 0,
        },
        "total_flagged_tx": int(latest["total_flagged_tx"]) if latest else 0,
        "causes": causes,
    }


def get_remediation(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = connect_db(db_path, readonly=True)
    try:
        cb = conn.execute("SELECT * FROM clawback_risk_snapshot WHERE id = 1").fetchone()
        tiers = conn.execute("SELECT * FROM remediation_tiers ORDER BY display_order").fetchall()
        dup_rows = conn.execute(
            """
            SELECT order_id, customer_id, provider_tx_id, currency, amount_orig,
                   delta_cents, settled_at_utc, settlement_file, remediation_tier
            FROM flagged_transactions
            WHERE cause_code = 'double_refund'
            ORDER BY delta_cents DESC
            """
        ).fetchall()
    finally:
        conn.close()

    customers_by_tier: dict[str, list[dict[str, Any]]] = {
        "write_off": [],
        "contact": [],
        "urgent_contact": [],
    }
    total_dup_cents = 0
    for r in dup_rows:
        amt = int(r["delta_cents"])
        total_dup_cents += amt
        customers_by_tier.setdefault(r["remediation_tier"], []).append(
            {
                "order_id": r["order_id"],
                "customer_id": r["customer_id"],
                "provider_tx_id": r["provider_tx_id"],
                "currency": r["currency"],
                "amount_orig": r["amount_orig"],
                "duplicate_usd": cents_to_str(amt),
                "duplicate_value": cents_to_float(amt),
                "settled_at_utc": r["settled_at_utc"],
                "settlement_file": r["settlement_file"],
            }
        )

    tier_list = [
        {
            "tier_code": t["tier_code"],
            "label": t["label"],
            "threshold_label": t["threshold_label"],
            "action_label": t["action_label"],
            "customers": int(t["customers"]),
            "amount_usd": cents_to_str(int(t["amount_cents"])),
            "amount_value": cents_to_float(int(t["amount_cents"])),
            "min_usd": cents_to_str(int(t["min_cents"])),
            "max_usd": cents_to_str(int(t["max_cents"])),
            "share_pct": float(t["share_pct"]),
            "policy_detail": t["policy_detail"],
            "customer_rows": customers_by_tier.get(t["tier_code"], []),
        }
        for t in tiers
    ]

    return {
        "clawback_analysis": {
            "script_path": cb["script_path"],
            "status": cb["status"],
            "executed": bool(cb["executed"]),
            "naive_target_customers": int(cb["naive_target_customers"]),
            "naive_total_charge_usd": cents_to_str(int(cb["naive_total_charge_cents"])),
            "naive_total_charge_value": cents_to_float(int(cb["naive_total_charge_cents"])),
            "overlap_actual_double_paid": int(cb["overlap_actual_double_paid"]),
            "false_positives": int(cb["false_positives"]),
            "missed_actual_double_paid": int(cb["missed_actual_double_paid"]),
            "sample_false_positives": json.loads(cb["sample_false_positives_json"]),
            "risk_reasons": json.loads(cb["risk_reasons_json"]),
        },
        "actual_double_paid_total": {
            "customers": len(dup_rows),
            "amount_usd": cents_to_str(total_dup_cents),
            "amount_value": cents_to_float(total_dup_cents),
            "silent_auto_charges_allowed": 0,
        },
        "tiers": tier_list,
    }


def query_transactions(
    db_path: Path = DEFAULT_DB_PATH,
    cause: str | None = None,
    search: str | None = None,
    tier: str | None = None,
    limit: int = 100,
    offset: int = 0,
    sort: str = "delta_desc",
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []

    if cause and cause.lower() != "all":
        c = cause.strip().lower()
        if c in ("double_refund", "timeout_retry", "worker_crash", "fx_stale_rate", "utc_cutoff", "unexplained"):
            where.append("cause_code = ?")
            params.append(c)
        else:
            where.append("cause_group = ?")
            params.append(c)

    if tier and tier.lower() != "all":
        where.append("remediation_tier = ?")
        params.append(tier.strip().lower())

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        where.append(
            "(order_id LIKE ? OR customer_id LIKE ? OR provider_tx_id LIKE ? OR status_note LIKE ? OR settlement_file LIKE ?)"
        )
        params.extend([pattern, pattern, pattern, pattern, pattern])

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    sort_map = {
        "delta_desc": "delta_cents DESC, settled_at_utc DESC",
        "delta_asc": "delta_cents ASC, settled_at_utc DESC",
        "date_desc": "settled_at_utc DESC, id ASC",
        "date_asc": "settled_at_utc ASC, id ASC",
        "customer_asc": "customer_id ASC, order_id ASC",
    }
    order_sql = sort_map.get(sort, sort_map["delta_desc"])

    safe_limit = max(1, min(limit, 500))
    safe_offset = max(0, offset)

    conn = connect_db(db_path, readonly=True)
    try:
        agg = conn.execute(
            f"""
            SELECT COUNT(*) AS cnt, COALESCE(SUM(delta_cents), 0) AS total_delta_cents
            FROM flagged_transactions
            {where_sql}
            """,
            params,
        ).fetchone()
        rows = conn.execute(
            f"""
            SELECT *
            FROM flagged_transactions
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, safe_limit, safe_offset],
        ).fetchall()
    finally:
        conn.close()

    items = [
        {
            "id": int(r["id"]),
            "order_id": r["order_id"],
            "customer_id": r["customer_id"],
            "provider_tx_id": r["provider_tx_id"],
            "cause_code": r["cause_code"],
            "cause_group": r["cause_group"],
            "currency": r["currency"],
            "amount_orig": r["amount_orig"],
            "settled_usd": cents_to_str(int(r["settled_usd_cents"])),
            "ledger_usd": cents_to_str(int(r["ledger_usd_cents"])),
            "delta_usd": cents_to_str(int(r["delta_cents"])),
            "delta_value": cents_to_float(int(r["delta_cents"])),
            "settled_fx_rate": r["settled_fx_rate"],
            "ledger_fx_rate": r["ledger_fx_rate"],
            "settled_at_utc": r["settled_at_utc"],
            "ledger_posted_date": r["ledger_posted_date"],
            "ledger_closed_month": r["ledger_closed_month"],
            "settlement_file": r["settlement_file"],
            "status_note": r["status_note"],
            "remediation_tier": r["remediation_tier"],
            "evidence_ref": r["evidence_ref"],
        }
        for r in rows
    ]

    return {
        "total_matching": int(agg["cnt"]),
        "total_delta_usd": cents_to_str(int(agg["total_delta_cents"])),
        "limit": safe_limit,
        "offset": safe_offset,
        "filters": {
            "cause": cause or "all",
            "search": search or "",
            "tier": tier or "all",
            "sort": sort,
        },
        "transactions": items,
    }


if __name__ == "__main__":
    print(json.dumps(run_reconciliation(trigger_source="cli"), indent=2))
