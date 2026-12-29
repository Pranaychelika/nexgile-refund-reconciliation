# System Understanding & Pre-Fix Investigation

> Written strictly **before** any source code changes, based on read-only inspection of the codebase, `data/ledger.db`, `data/settlements/`, `data/fx_rates.csv`, `logs/worker/`, and `scripts/clawback.py`.

## 1. System Flow in My Own Words

A customer refund moves through four components:

1. **Intake (`checkout/api.py`)** — Accepts refund requests from `web` and `mobile` channels via `CheckoutAPI.request_refund()`. It validates only that `amount > 0`, `currency` is `USD` or `EUR`, and `channel` is `web` or `mobile`. It inserts a `PENDING` row into `refund_requests` and enqueues a `QUEUED` job in `refund_queue`. It stores `idempotency_key` if supplied, but performs no uniqueness check or deduplication.
2. **Queue & Parallel Workers (`worker/queue.py`, `worker/processor.py`)** — Four parallel workers (`worker-1` to `worker-4`) pull jobs from `refund_queue` using `RefundQueue.claim_next()`. That claim is non-atomic (`SELECT` followed by `time.sleep(0.002)` and an unconditional `UPDATE`), so two workers can claim the same job simultaneously. Each worker loads the request, computes a USD amount using `ledger/fx.py`, and calls `provider_sim.client.PaymentProviderSim.issue_refund()` **without passing an `idempotency_key`**.
3. **Payment Provider (`provider_sim/client.py`)** — Simulates the external processor using a separate SQLite database (`provider_payouts`). Crucially, the provider supports idempotency (`idempotency_key` unique index) and a `get_refund_status(idempotency_key)` lookup, **but** under injected failures (`timeout_rate`, `crash_rate`), the provider commits and settles the payout *before* raising `ProviderTimeoutError` or `SimulatedWorkerCrash`.
4. **Ledger (`ledger/db.py`, `ledger/fx.py`)** — Records accounting entries in `ledger_entries` inside `data/ledger.db`. Finance closes each month by summing `ledger_entries.amount_usd` where `status = 'POSTED'` and `closed_month` is in the period (`2026-08` through `2026-10`). On timeout, the worker logs `TIMEOUT_ASSUMED_FAILED`, retries blindly, and eventually writes `status = 'FAILED'` without checking the provider. On crash, it writes no ledger row and marks `refund_requests.status = 'CRASHED'`. When a race duplicate finishes second, the worker logs `DUPLICATE_SKIP_LEDGER` and omits the second `POSTED` entry even though the provider already settled both payouts. Finally, `LedgerDB._compute_local_date_and_month()` adds a hardcoded `UTC+05:30` offset before deriving `posted_date` and `closed_month`, pushing late October 31 UTC payouts into `2026-11`.

## 2. What in the Brief (and Docs) I Doubt, and Why

| Claim in Brief / README / RUNBOOK | Why I Doubt It | Exact Evidence |
| --- | --- | --- |
| *"Engineering believes it is the known double-refund bug, which hit 37 customers."* (`README.md:19`, `RUNBOOK.md:14`) | Both the **single-cause claim** and the **count of 37** are wrong. | Settlement CSV scan shows **43 distinct orders / 43 customers** paid twice, totaling **$16,842.30** — less than half of the **$41,212.87** gap (`$24,370.57` remains unexplained by duplicates alone). `logs/worker/*.log` also shows **43** `DUPLICATE_SKIP_LEDGER` lines, **19** `TIMEOUT_ASSUMED_FAILED`, **10** `CRASH_BEFORE_LEDGER_COMMIT`, and **18** `closed_month=2026-11` lines. |
| *"Euro (`EUR`) refunds are converted to USD using `data/fx_rates.csv` at the transaction date."* (`RUNBOOK.md:7`) | `FXRates` ignores `date_str` and caches only the first CSV row (`2026-08-01` = `1.0725`), with binary `float` rounding. | `ledger/fx.py:31-42` caches the earliest row in `self._cached_rate` and always returns it in `get_rate()`. Query: `SELECT fx_rate, COUNT(*) FROM ledger_entries WHERE currency='EUR' GROUP BY fx_rate` returns `[('1.0725', 1250)]`, while `data/fx_rates.csv` ranges from `1.0725` (`2026-08-01`) to `1.1213` (`2026-10-31`). |
| *"All timestamps and month-end cutoffs are assumed to be UTC."* (`RUNBOOK.md:8`) | `LedgerDB` shifts every timestamp by `+05:30` before extracting `posted_date` and `closed_month`. | `ledger/db.py:18, 79-83` defines `LOCAL_OFFSET = timedelta(hours=5, minutes=30)` and adds it to UTC. Query: `SELECT COUNT(*), ROUND(SUM(amount_usd),2), MIN(posted_at), MAX(posted_at) FROM ledger_entries WHERE closed_month='2026-11'` returns `18` rows totaling **$5,320.17** from `2026-10-31T18:35:00Z` to `2026-10-31T23:24:41Z`. |
| *"If a worker crashes or times out while calling the payment provider, the provider is assumed to have rejected the request, so retrying the job is considered safe."* (`RUNBOOK.md:9`) | The provider settles *before* timeouts and crashes occur. | `provider_sim/client.py:157-161` raises `ProviderTimeoutError` / `SimulatedWorkerCrash` *after* committing the `SETTLED` row. `data/ledger.db` shows `19` `TIMEOUT_ASSUMED_FAILED` rows (`$9,970.90`) and `10` `CRASHED` requests (`$4,547.55`), summing to **$14,518.45**, with matching `provider_tx_id_settled=` entries in `logs/worker/*.log`. |
| *"Finance has written `scripts/clawback.py` to re-charge customers who were refunded twice, and wants to run it."* (`README.md`, `RUNBOOK.md:15`) | The script does **not** identify double-refunded orders and would cause severe customer and legal damage. | `scripts/clawback.py:24-35` runs `SELECT customer_id, COUNT(*), SUM(amount_usd) FROM ledger_entries WHERE status='POSTED' GROUP BY customer_id HAVING cnt > 1` and charges the full cumulative total (`clawback.py:51-53`). That query matches **3,070 innocent repeat customers** (who placed separate valid orders) and **0** of the 43 actual double-refunded customers (each of whom has only 1 `POSTED` ledger entry). It also lacks dry-run safety, idempotency, thresholds, and notification. |

## 3. Hypotheses Ranked by Likelihood

1. **H1 (Highest — Confirmed): Missing idempotency & non-atomic queue claim caused double payouts.**
   - *Mechanism:* `checkout/api.py:42-59` allows duplicate requests; `worker/queue.py:39-57` does `SELECT` then `UPDATE` with a 2 ms sleep and no `BEGIN IMMEDIATE`; `worker/processor.py:59-67` passes `idempotency_key=None`.
   - *Confirming evidence:* Duplicate `order_id` rows in `data/settlements/*.csv` (observed: **43 orders / 43 customers / $16,842.30 extra**), matching `43` `DUPLICATE_SKIP_LEDGER` log lines. Under `loadgen` with failures enabled, **37 of 80** orders were paid more than once.
   - *Ruling-out evidence:* Would require zero duplicate `order_id` payouts across `data/settlements/*.csv`.

2. **H2 (High — Confirmed): Blind timeout retries and crashes left settled payouts unrecorded as `FAILED` / `CRASHED`.**
   - *Mechanism:* `worker/processor.py:68-109` assumes failure on `ProviderTimeoutError` and `SimulatedWorkerCrash` without calling `provider.get_refund_status()`.
   - *Confirming evidence:* `19` `TIMEOUT_ASSUMED_FAILED` rows (`$9,970.90`) + `10` `CRASHED` requests (`$4,547.55`) = **29 transactions / $14,518.45**, each with a settled transaction in `data/settlements/*.csv` and `provider_tx_id_settled=` in `logs/worker/*.log`.
   - *Ruling-out evidence:* Would require none of the `FAILED`/`CRASHED` `order_id` values to appear in `data/settlements/*.csv`.

3. **H3 (High — Confirmed): Local timezone offset (`UTC+05:30`) shifted late Oct 31 payouts into November.**
   - *Mechanism:* `ledger/db.py:18, 79-83` computes `posted_date` and `closed_month` after adding `+05:30` to UTC timestamps.
   - *Confirming evidence:* `SELECT COUNT(*), SUM(amount_usd) FROM ledger_entries WHERE closed_month='2026-11'` yields **18 rows / $5,320.17** whose `posted_at` is `2026-10-31T18:35:00Z`–`23:24:41Z`, all settled in `data/settlements/2026-10-31.csv`.
   - *Ruling-out evidence:* Would require zero `2026-10-31` settlements to have `closed_month='2026-11'`.

4. **H4 (High — Confirmed): Stale cached FX rate (`1.0725`) and float arithmetic under-reported EUR refunds in USD.**
   - *Mechanism:* `ledger/fx.py:29-48` freezes `self._cached_rate` at the first row (`2026-08-01`) and rounds via binary `float`.
   - *Confirming evidence:* All `1,250` EUR rows in `ledger_entries` have `fx_rate = 1.0725`, whereas `data/fx_rates.csv` rises to `1.1213`. (Exact dollar sum to be independently verified in Phase 3 reconciliation script; expected `~$4,531.95` remainder check.)
   - *Ruling-out evidence:* Would require `ledger_entries.fx_rate` to match `data/fx_rates.csv[posted_date]` for all EUR rows.

5. **H5 (Low — To Verify / Rule Out): Unexplained residual gap, manual adjustments, or corrupted CSVs.**
   - *Confirming evidence:* Any non-zero remainder after summing H1 + H2 + H3 + H4 against `SUM(settlements) - SUM(ledger Aug-Oct)`.
   - *Ruling-out evidence:* H1 + H2 + H3 + H4 summing to exact `$41,212.87` with `$0.00` remainder and every transaction uniquely mapped.

## 4. Two Genuinely Different Solution Approaches

### Option A — Idempotency-Key + Atomic Ledger/Queue State Machine (Chosen)
- **Design:**
  - Enable SQLite `WAL`, `busy_timeout=30000`, and `BEGIN IMMEDIATE` for all queue claims and state transitions.
  - Require/enforce a unique `idempotency_key` (defaulting to deterministic key on `order_id` when omitted for safe single-refund orders) in `checkout/` with a `UNIQUE INDEX` in `refund_requests` and a `UNIQUE INDEX` on `provider_tx_id` / `order_id` in `ledger_entries`.
  - Pass `idempotency_key` on every call to `provider_sim.issue_refund()`.
  - On `ProviderTimeoutError` or `SimulatedWorkerCrash`, query `provider.get_refund_status(idempotency_key)` before deciding to retry or record; if settled, atomically post the exact settled `provider_tx_id`, `fx_rate`, and `amount_usd` to `ledger_entries` and mark request/queue complete.
  - Fix `FXRates` to look up exact settlement/transaction date rates using `Decimal` (`ROUND_HALF_UP`) and persist exact values (zero `float` drift).
  - Remove `LOCAL_OFFSET` in `LedgerDB` and compute `posted_date` and `closed_month` strictly in UTC.
- **Trade-offs:**
  - *Pros:* Prevents double payouts **at the moment of execution** (no external lock service, zero extra dependencies, survives worker crashes and client double-taps, stays simple inside SQLite). Works identically across multiple processes/threads.
  - *Cons:* Relies on the payment provider honoring `idempotency_key` and `get_refund_status()`. Slightly higher SQLite write contention under `BEGIN IMMEDIATE` (negligible at this scale with WAL mode).

### Option B — External Distributed Lock + Periodic Reconciliation Job
- **Design:**
  - Keep non-atomic queue claims and `idempotency_key=None`, but wrap `worker.process_one()` in a lease/lock table (`refund_locks`) with TTL heartbeats.
  - Run a batch reconciliation daemon every N minutes that compares `provider_payouts` against `ledger_entries`, backfills missing rows, and issues automated reversals for duplicates.
- **Trade-offs:**
  - *Pros:* Tolerates a legacy payment provider that lacks idempotency keys or status lookups; centralizes recovery in one batch job.
  - *Cons:* **Fails open under lock expiry/GC pauses or slow responses** (if a lock expires while the provider call is still in flight, a second worker still pays twice). Reversals after payout are customer-hostile and incur fees. Adds operational complexity (heartbeat tuning, dead-letter triage, cron monitoring).

### Why I Choose Option A
Option A eliminates the root causes at the transaction boundary instead of patching symptoms after money has already left the company. The payment provider *already* supports `idempotency_key` and `get_refund_status()` (`provider_sim/client.py:85-88, 165-173`), so Option A uses existing contracts cleanly, requires zero external dependencies, guarantees exact-once ledger posting per order, and keeps recovery synchronous and auditable. A lightweight read-only reconciliation script (`scripts/reconcile.py`) complements Option A as a defense-in-depth audit check without being the primary correctness mechanism.

## 5. Plan in Priority Order

1. **Block unsafe actions immediately:** Do **not** execute `scripts/clawback.py`. Document why in `DECISIONS.md`.
2. **Exact read-only reconciliation (Phase 3.1):** Write `scripts/reconcile.py` to independently compute exact dollars and counts for all four causes across `data/ledger.db`, `data/settlements/`, `data/fx_rates.csv`, and `logs/worker/`, confirming zero unexplained remainder (exact `$41,212.87`).
3. **Stop the bleeding — idempotency & atomic concurrency (Phase 3.2a):** Fix `ledger/db.py` (WAL, `busy_timeout`, `BEGIN IMMEDIATE`, unique indexes), `checkout/api.py` (idempotency enforcement), and `worker/queue.py` (atomic `BEGIN IMMEDIATE` claim).
4. **Stop ghost payouts — timeout/crash recovery (Phase 3.2b):** Fix `worker/processor.py` to pass `idempotency_key`, check `provider.get_refund_status()` on timeout/crash before retrying, and record exact settled payouts atomically.
5. **Fix FX accuracy and UTC cutoff (Phase 3.2c–d):** Update `ledger/fx.py` to use exact date lookup with `Decimal` (`ROUND_HALF_UP`), and remove `LOCAL_OFFSET` (`+05:30`) from `ledger/db.py` so `posted_date`/`closed_month` are strictly UTC.
6. **Verify under adversarial tests & load (Phase 3.3):** Keep all existing tests untouched and passing; add comprehensive `unittest` coverage for every fix; run `loadgen/` with timeouts, slow responses, crashes, and duplicate submissions enabled, confirming `SUM(settlements) == SUM(ledger)`, `0` duplicates, and `0` missing rows.
7. **Customer remediation analysis & final deliverables (Phase 3.4 & Phase 4):** Segment all 43 double-paid customers into charge / contact / write-off recommendations, write `REPORT.md` (with single test command at top, exact 6 sections, CFO note `<= 150` words), and create `agent-conversation/README.md`.
