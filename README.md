# Nexgile Refund System

Internal refund processing service built on Python 3.12 and SQLite (standard library only).

## Architecture

1. `checkout/` — Accepts refund requests from web and mobile clients and enqueues them.
2. `worker/` — Four parallel refund workers poll the queue, call the payment provider, and post entries to the ledger.
3. `provider_sim/` — Simulated payment provider supporting timeout, slow response, and crash injection.
4. `ledger/` — SQLite ledger (`data/ledger.db`) and FX helper (`data/fx_rates.csv`).
5. `loadgen/` — Load generator that drives concurrent traffic with configurable failure modes.
6. `scripts/` — Operational scripts, including Finance's `scripts/clawback.py` and data generator.

## October Close Status

Finance reported a **$41,212.87** discrepancy between the provider settlement reports (`data/settlements/`) and `data/ledger.db` at the October 2026 month-end close.

Engineering believes this is caused by the known double-refund bug affecting **37 customers**. See `RUNBOOK.md` for operational assumptions.

## Running Tests

```bash
py -3.12 -m unittest discover -s tests -v
```
