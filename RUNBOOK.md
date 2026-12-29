# Refund System Runbook

## Operational Overview

- Four refund workers (`worker-1` through `worker-4`) run in parallel against `refund_queue`.
- Checkout API accepts refund requests from `web` and `mobile` channels.
- Euro (`EUR`) refunds are converted to USD using `data/fx_rates.csv` at the transaction date.
- All timestamps and month-end cutoffs are assumed to be UTC.
- If a worker crashes or times out while calling the payment provider, the provider is assumed to have rejected the request, so retrying the job is considered safe.

## Known Issue: October 2026 Discrepancy

- Discrepancy reported at October close: **$41,212.87** (more paid out by provider than recorded in `data/ledger.db`).
- Current Engineering belief: This is caused solely by the double-refund race condition affecting **37 customers**.
- Finance proposal: Run `scripts/clawback.py` to automatically re-charge customers who appear more than once in the refund ledger.
- Support proposal: Write off small duplicate payouts and only contact customers who received large duplicates.

## Recovery Checklist (Draft)

1. Do **not** run `scripts/clawback.py` without sign-off from Engineering and Finance.
2. Check worker logs under `logs/worker/` for `DUPLICATE`, `TIMEOUT`, and `CRASH` entries.
3. Reconcile `data/settlements/` against `data/ledger.db` for `2026-08` through `2026-10`.
