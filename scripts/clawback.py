"""Finance's proposed clawback script.

WARNING: DO NOT EXECUTE THIS SCRIPT.
It was written before root-cause investigation completed and contains multiple dangerous flaws:
1. Groups strictly by customer_id (not order_id), so legitimate repeat customers who had two
   separate valid refunds get wrongly re-charged!
2. Has no dry-run mode, no confirmation prompt, no customer notification, and no audit trail.
3. Attempts to re-charge every customer regardless of amount (including tiny < $25 duplicates
   where chargeback fees and churn outweigh recovery).
4. Has no idempotency protection — running it twice charges customers twice.
5. Uses ledger_entries.amount_usd (which reflects stale EUR FX rates and misses unrecorded
   race duplicates) instead of verified provider settlements.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ledger.db"


def find_duplicate_customers() -> list[tuple[str, int, float]]:
    conn = sqlite3.connect(str(DB_PATH))
    try:
        # DANGEROUS BUG: treats ANY customer with >1 posted refund as a double-refund!
        rows = conn.execute(
            """
            SELECT customer_id, COUNT(*) AS cnt, SUM(amount_usd) AS total_usd
            FROM ledger_entries
            WHERE status = 'POSTED'
            GROUP BY customer_id
            HAVING cnt > 1
            """
        ).fetchall()
        return [(r[0], int(r[1]), float(r[2])) for r in rows]
    finally:
        conn.close()


def charge_customer(customer_id: str, amount_usd: float) -> None:
    # Placeholder representing a live card re-charge call (DO NOT EXECUTE).
    raise RuntimeError(
        f"SAFETY BLOCK: Refusing to re-charge {customer_id} for ${amount_usd:.2f}. "
        "Do not run scripts/clawback.py!"
    )


def main() -> None:
    targets = find_duplicate_customers()
    for customer_id, count, total_usd in targets:
        # DANGEROUS BUG: charges FULL cumulative total across ALL refunds, not just duplicate delta!
        charge_customer(customer_id, total_usd)


if __name__ == "__main__":
    main()
