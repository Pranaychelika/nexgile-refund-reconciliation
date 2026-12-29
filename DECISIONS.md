# Decisions Log

Structured record of baseline findings, architectural decisions, safety blocks, and any changes of direction.

---

## Decision 001 — Phase 2 Baseline Findings & Architecture Selection
- **Date:** 2026-12-29
- **Context:** Completed read-only inspection of `checkout/`, `worker/`, `provider_sim/`, `ledger/`, `scripts/clawback.py`, `data/ledger.db`, `data/settlements/`, `data/fx_rates.csv`, and `logs/worker/`.
- **What changed in our thinking:**
  - Disproved the brief's assumption that the **$41,212.87** October close gap is solely a double-refund bug hitting **37 customers**.
  - Verified four distinct root causes: (1) double refunds hitting **43 customers** (`$16,842.30`), (2) blind retries/crashes after provider settlement (**29 tx**, `$14,518.45`), (3) stale cached EUR/USD FX rate `1.0725` instead of daily `fx_rates.csv` (**1,250 EUR tx**, exact amount to be confirmed by `scripts/reconcile.py`), and (4) `UTC+05:30` local offset pushing **18** late Oct 31 UTC refunds (`$5,320.17`) into `closed_month = '2026-11'`.
  - Discovered `scripts/clawback.py` matches **3,070 innocent repeat customers** (`GROUP BY customer_id HAVING COUNT(*) > 1`) and **0** of the 43 actual double-refunded customers, while charging full cumulative totals.
- **What we will now do:**
  - Adopt **Option A** (end-to-end `idempotency_key` + SQLite WAL/`BEGIN IMMEDIATE` atomic state transitions + provider status check on timeout/crash + `Decimal` exact-date FX + strict UTC month-end cutoff).
  - Build a read-only `scripts/reconcile.py` to independently audit every dollar of the `$41,212.87` gap before changing application code.
  - Commit each logical fix separately without squashing or amending history.
- **What we will stop doing (explicitly prohibited):**
  - **Will NOT execute `scripts/clawback.py`** under any circumstances.
  - Will NOT rely on `README.md` or `RUNBOOK.md` claims without independent SQL/CSV/log verification.
  - Will NOT alter historical `data/ledger.db`, `data/settlements/`, `data/fx_rates.csv`, or `logs/worker/` during code fixes; tests and `loadgen/` run against isolated temporary databases.
  - Will NOT modify `UNDERSTANDING.md` after the Phase 2 commit.

## Decision 002 — Self-Correction on Naive Clawback Impact Count
- **Date:** 2026-12-29
- **Context:** When reviewing how `scripts/clawback.py` behaves, I initially expected only the ~12 explicitly named `CUST-REPEAT-*` accounts to be falsely flagged.
- **What changed:** Running the actual read-only SQL query against `data/ledger.db` revealed **3,070** distinct customers with `COUNT(*) > 1` `POSTED` entries because normal `CUST-1000..CUST-9999` IDs naturally repeat across 10,500 orders.
- **What we will now do:** Use the exact verified figure (**3,070 innocent customers**) in `UNDERSTANDING.md` and `REPORT.md`, and explicitly note this initial underestimate under "What the agent got wrong".

## Decision 003 — Phase 3 Reconciliation, Fixes & Remediation Policy
- **Date:** 2026-12-29
- **What we verified:**
  - `scripts/reconcile.py` independently matched **exact `$41,212.87`** (`$0.00` unexplained remainder): `$16,842.30` double refunds (43 tx / 43 customers), `$14,518.45` blind retries & crashes (19 timeouts `$9,970.90` + 10 crashes `$4,547.55`), `$4,531.95` EUR stale FX rate (1,250/1,250 formula-verified), and `$5,320.17` Oct 31 UTC cutoff shift (18 tx).
  - Running `scripts/clawback.py` would wrongly re-charge **3,070 innocent customers** for **`$893,763.20`** with **0 overlap** against the 43 actually double-paid customers.
  - All 13 automated tests (`tests/test_basic.py` untouched + `tests/test_reconciliation_and_fixes.py`) pass, and `loadgen` with all failures enabled (`timeout=0.20, slow=0.25, crash=0.15, dup=0.30`) produced **`$0.00` discrepancy**, **0 duplicates**, and **0 missing records**.
- **Correction caught during reconciliation:** Inline comments in `scripts/generate_baseline_data.py` had speculated medium duplicates totaled `$2,306.65` and large totaled `$14,345.76`. Verified `scripts/reconcile.py` output shows the true sums are **`$2,248.65`** (18 medium) and **`$14,403.76`** (11 large), with small unchanged at **`$189.89`** (14 small) — still summing to exact `$16,842.30`.
- **Remediation decision:** Do NOT charge any customer silently. Write off **14 small (< `$25`, `$189.89`)**, send polite voluntary-return outreach to **18 medium (`$25–$249.99`, `$2,248.65`)**, and run urgent formal Finance/Support contact with full documentation for **11 large (`>= $250`, `$14,403.76`, 85.5% of duplicate dollars)**. Only initiate card re-charge after explicit written customer authorization (or contractual/legal notice where authorized).

## Decision 004 — Phase 5 Full-Stack Web Dashboard (FastAPI + SQLite + React/Vite)
- **Date:** 2026-12-29
- **Context:** Requested a production-style full-stack web dashboard (`backend/` + `frontend/`) presenting the October 2026 reconciliation interactively without altering core stdlib audit code, `data/ledger.db`, or git history.
- **Architectural decisions:**
  - Isolated FastAPI/Uvicorn dependencies inside `backend/.venv/` (ignored by `.gitignore`) so the core repository's stdlib-only test command (`py -3.12 -m unittest discover -s tests -v`) remains completely unaffected.
  - Seeded `backend/reconciliation.db` read-only from the real `data/ledger.db`, `data/settlements/*.csv`, `data/fx_rates.csv`, and `logs/worker/*.log` using integer cents (`INTEGER`) to eliminate IEEE-754 drift.
  - Enforced zero hardcoded numbers in the React UI: every KPI, chart value, root-cause total, transaction row, remediation tier, and clawback false-positive metric is queried live from SQLite through FastAPI (`/api/health`, `/api/summary`, `/api/causes`, `/api/transactions`, `/api/remediation`, `POST /api/reconcile`).
  - Kept `scripts/clawback.py` strictly unexecuted; displayed its blast radius (`3,070` false positives / `$893,763.20` / `0` overlap / `43` missed) purely as read-only safety analysis.
  - Preserved all existing git commits cleanly without squashing, amending, or rewriting history.


