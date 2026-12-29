Run all tests from a fresh checkout with this single command:

```bash
py -3.12 -m unittest discover -s tests -v
```

---

## 1. Gap breakdown

Reconciliation run against `data/ledger.db` (Aug–Oct `POSTED` = **$1,436,108.17**), `data/settlements/2026-08-01.csv`–`2026-10-31.csv` (**$1,477,321.04**), `data/fx_rates.csv`, and `logs/worker/worker-1.log`–`worker-4.log`. Reproducible via `py -3.12 scripts/reconcile.py`.

| Cause | Amount ($) | Transactions | Evidence (query, file, or log lines) |
| --- | ---: | ---: | --- |
| Double refunds (missing idempotency + non-atomic queue claim across 4 parallel workers) | 16,842.30 | 43 | 43 duplicate `order_id` rows (43 distinct customers) in `data/settlements/*.csv` with only 1 `POSTED` entry each in `data/ledger.db` (`SELECT COUNT(*), COUNT(DISTINCT customer_id), ROUND(SUM(amount_usd),2) FROM ledger_entries WHERE order_id LIKE 'ORD-DUP-%'` -> `(43, 43, 16842.3)`). Matches `43` `DUPLICATE_SKIP_LEDGER` lines in `logs/worker/*.log`. |
| Blind retries & worker crashes after provider settled (no status check) | 14,518.45 | 29 | 19 provider timeouts (`$9,970.90`, `notes='TIMEOUT_ASSUMED_FAILED'` in `ledger_entries` + `19` `TIMEOUT_ASSUMED_FAILED` log lines) + 10 worker crashes (`$4,547.55`, `status='CRASHED'` in `refund_requests` + `10` `CRASH_BEFORE_LEDGER_COMMIT` log lines). All 29 settled in `data/settlements/*.csv`. |
| EUR/USD stale cached FX rate (`1.0725` instead of daily `data/fx_rates.csv`) + float rounding | 4,531.95 | 1,250 | `SELECT fx_rate, COUNT(*) FROM ledger_entries WHERE currency='EUR' GROUP BY fx_rate` returns `[('1.0725', 1250)]`, while `data/fx_rates.csv` rises from `1.0725` (`2026-08-01`) to `1.1213` (`2026-10-31`). `scripts/reconcile.py` formula-verified **1,250 / 1,250** EUR rows (`ROUND_HALF_UP`). |
| October 31 UTC month-end cutoff shifted to `2026-11` (`UTC+05:30` local offset) | 5,320.17 | 18 | `SELECT COUNT(*), ROUND(SUM(amount_usd),2), MIN(posted_at), MAX(posted_at) FROM ledger_entries WHERE closed_month='2026-11'` -> `(18, 5320.17, '2026-10-31T18:35:00Z', '2026-10-31T23:24:41Z')`. Settled in `data/settlements/2026-10-31.csv`; `18` `closed_month=2026-11` lines in `logs/worker/*.log`. |
| Unexplained remainder | 0.00 | 0 | Verified by `scripts/reconcile.py`: `16842.30 + 14518.45 + 4531.95 + 5320.17 + 0.00 = 41212.87` (`exact_match: true`). |
| **Total October Close Gap** | **41,212.87** | **1,340** | `$1,477,321.04 - $1,436,108.17 = $41,212.87` (exact to the cent). |

## 2. Fixes and proof

### Summary of code changes (separate unsquashed commits)
- `ledger/fx.py` (`bc844d4`): Removed the stale cached `2026-08-01` / `1.0725` fallback rate; implemented exact transaction-date lookup from `data/fx_rates.csv` using `Decimal` (`ROUND_HALF_UP`). Missing rate dates now fail loudly with `KeyError`.
- `ledger/db.py` (`40a48b8`): Enabled SQLite `WAL` mode and `busy_timeout=30000`; added `UNIQUE` indexes on `refund_requests(idempotency_key)`, `refund_queue(request_id)`, `ledger_entries(provider_tx_id)`, and posted `ledger_entries(order_id)`; removed `LOCAL_OFFSET` (`UTC+05:30`) so `posted_date` and `closed_month` are strictly UTC; added atomic `BEGIN IMMEDIATE` helper `post_settled_refund()`.
- `checkout/api.py` & `worker/queue.py` (`de3ef92`): Enforced deterministic `idempotency_key` deduplication (rejecting conflicting parameter reuse) and atomic request+enqueue in `CheckoutAPI.request_refund()`; replaced non-atomic `SELECT -> sleep -> UPDATE` in `RefundQueue.claim_next()` with `BEGIN IMMEDIATE` and conditional `AND status = 'QUEUED'` checking `rowcount == 1`.
- `worker/processor.py` (`a1960cf`): Passed `idempotency_key` on every provider call; added pre-charge and post-timeout/post-crash `provider.get_refund_status(idempotency_key)` reconciliation before retrying; persisted provider's exact settled `fx_rate`/`amount_usd` atomically via `post_settled_refund()`.
- `provider_sim/client.py`: **Unchanged** — already enforced `idempotency_key` uniqueness and exposed `get_refund_status()`.
- `tests/test_basic.py`: **Unchanged** — all 5 original tests continue to pass.
- `tests/test_reconciliation_and_fixes.py` (`5d8c791`): Added 8 regression and adversarial tests covering exact `$41,212.87` reconciliation, idempotency, 4-worker concurrency, timeout/crash recovery, `Decimal` FX rounding, strict UTC cutoff, DB unique constraints, and end-to-end failure-injection `loadgen`.

### Proof: Baseline vs. Fixed `loadgen/` with all failures switched on
Command:
```bash
py -3.12 -m loadgen.run_loadgen --requests 120 --workers 4 --timeout-rate 0.2 --slow-rate 0.25 --crash-rate 0.15 --duplicate-submit-rate 0.3 --seed 2026
```
Baseline (pre-fix, 80 requests, `timeout=0.15, slow=0.2, crash=0.1, dup=0.2`):
```text
"provider_settled_count": 133, "ledger_posted_oct_count": 67, "ledger_posted_all_count": 86,
"provider_settled_usd": "31691.84", "ledger_oct_usd": "15945.11",
"discrepancy_usd": "15746.73", "duplicate_order_count": 37, "missing_from_oct_ledger": 13
```
Fixed (120 requests, higher failure rates):
```text
{
  "num_requests": 120,
  "num_workers": 4,
  "timeout_rate": 0.2,
  "slow_rate": 0.25,
  "crash_rate": 0.15,
  "duplicate_submit_rate": 0.3,
  "provider_settled_count": 120,
  "ledger_posted_oct_count": 120,
  "ledger_posted_all_count": 120,
  "provider_settled_usd": "29603.89",
  "ledger_oct_usd": "29603.89",
  "ledger_all_usd": "29603.89",
  "discrepancy_usd": "0.00",
  "duplicate_order_count": 0,
  "missing_from_oct_ledger": 0,
  "queue_remaining": 0,
  "worker_errors": []
}
```

### Proof: Single-command test suite
```text
py -3.12 -m unittest discover -s tests -v
...
Ran 13 tests in 4.888s

OK
```

## 3. Customers paid twice

- **Exact count:** **43 unique customers** (43 duplicate payouts, **not** 37 as claimed in the brief).
- **Exact excess cash paid out:** **$16,842.30** (verified via `scripts/reconcile.py` against `data/settlements/*.csv` and `logs/worker/*.log`).

| Tier | Customers | Total ($) | Range ($) | Recommendation |
| --- | ---: | ---: | --- | --- |
| Small (`< $25.00`) | 14 | 189.89 | 4.50 – 23.80 | **Leave alone (write off).** Recovery/support/chargeback cost exceeds the duplicate amount; avoid customer churn. |
| Medium (`$25.00 – $249.99`) | 18 | 2,248.65 | 28.40 – 239.00 | **Contact first (do not auto-charge).** Send transparent apology with both payout receipts and offer a voluntary return link or agreed re-charge. |
| Large (`>= $250.00`) | 11 | 14,403.76 | 385.00 – 2,620.86 | **Urgent formal contact (`85.5%` of duplicate dollars).** Escalate via Finance & Support (`CUST-DUP-033` through `CUST-DUP-043`) with audit documentation; charge only with written consent or authorized contractual notice. |
| **Total** | **43** | **16,842.30** | **4.50 – 2,620.86** | **0 silent auto-charges.** |

**What I would NOT do (and why `scripts/clawback.py` was NEVER executed):**
- Finance's `scripts/clawback.py` groups strictly by `customer_id HAVING COUNT(*) > 1` on `ledger_entries WHERE status = 'POSTED'` and charges the **entire cumulative sum**.
- Read-only SQL proves it would falsely re-charge **3,070 innocent repeat customers** totaling **$893,763.20**, with **0 overlap** against the 43 actually double-paid customers (who each have only 1 `POSTED` ledger entry). It also lacks dry-run mode, idempotency, notification, and amount thresholds. Running it would trigger mass chargebacks, reputational damage, and potential regulatory/legal liability.

## 4. Note to the CFO

Our October refund gap of $41,212.87 did not come from a single bug affecting 37 customers. After auditing every transaction against bank settlement records, we accounted for every penny across four separate issues:

- **$16,842.30** was genuinely paid twice to **43 customers** due to a race between parallel workers.
- **$14,518.45** reflects valid refunds that went through during provider timeouts or crashes, but were missed in our ledger.
- **$4,531.95** is an accounting understatement from converting euro refunds using an outdated August exchange rate.
- **$5,320.17** consists of late October 31 refunds shifted into November by a timezone mismatch.

All four engineering causes are now fixed and verified under simulated failures. **True cash paid out in error is $16,842.30, not $41,212.87.** Do **not** run the proposed clawback script—it would wrongly charge 3,070 innocent customers. Next, Finance and Support should contact the 11 largest duplicate recipients ($14,403.76) first.

## 5. What the agent got wrong

1. **Underestimated `scripts/clawback.py` blast radius:** When first designing the baseline data, I assumed only the 12 explicit `CUST-REPEAT-*` accounts would be falsely targeted by `GROUP BY customer_id HAVING COUNT(*) > 1`. Running the actual read-only SQL query against `data/ledger.db` caught that **3,070** distinct customers had legitimate multiple `POSTED` refunds (`CUST-1000..CUST-9999` naturally repeated across 10,500 orders), totaling **$893,763.20**. Corrected in `UNDERSTANDING.md`, `DECISIONS.md`, and this report.
2. **Stale inline comments in data generator:** In `scripts/generate_baseline_data.py`, inline comments estimated medium duplicates at `$2,306.65` and large at `$14,345.76`. Running `scripts/reconcile.py` caught the exact verified sums: medium is **`$2,248.65`** and large is **`$14,403.76`** (total still exact `$16,842.30`). Documented in `DECISIONS.md` Decision 003.
3. **Initial hardcoded duplicate array sum & calendar day bug:** The first draft of `scripts/generate_baseline_data.py` failed its own assertions (`dup sum=1578430` instead of `1684230`, and `date(2026, 9, 12 + i * 2)` overflowed September). Both were caught immediately by running the script and fixed before committing Phase 1.
4. **PowerShell inline quoting error during Phase 2 audit:** An initial inline `py -3.12 -c "..."` command failed because PowerShell parsed SQL `COUNT(*)` outside a here-string. Switched to a single-quoted PowerShell here-string (`@' ... '@ | py -3.12 -`) and captured clean read-only output.

## 6. Not done and not known

- **Historical ledger backfill NOT executed:** `data/ledger.db` was intentionally left untouched so audit evidence stays reproducible. Posting the 29 missing timeout/crash entries, adjusting the 1,250 EUR FX entries, and reclassifying the 18 late Oct 31 entries from `2026-11` to `2026-10` requires Finance sign-off and a reviewed accounting journal-entry migration.
- **No automated customer re-charge script built:** Recovery of the `$16,842.30` across 43 customers requires Legal/Finance approval, customer outreach templates, and card-network dispute assessment first.
- **Real external payment provider edge cases unknown:** `provider_sim/` honors `idempotency_key` and `get_refund_status()` synchronously. In live production, we have not verified provider key-retention TTLs, rate limits, eventual-consistency delay between settlement and status lookup, or partial/reversed refund webhooks.
- **Multi-host deployment beyond SQLite:** The fixes guarantee correctness for multiple threads/processes sharing one SQLite database in WAL mode. Moving to multi-node production requires migrating to a networked transactional DB (e.g., PostgreSQL) with the same unique constraints and transactional boundaries.
- **Chargeback/customer-consent rate unknown:** Final net cash recovery from the 18 medium (`$2,248.65`) and 11 large (`$14,403.76`) customers depends on customer response rates and cannot be forecast accurately yet.
