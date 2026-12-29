"""Deterministically generate baseline August-October 2026 data with an exact
$41,212.87 October-close discrepancy between provider settlements and ledger.db.

Four mutually exclusive, fully verifiable root causes:
  a) Double refunds (43 customers, 43 extra payouts):   $16,842.30
  b) Blind retries (19 timeouts + 10 crashes = 29 tx):  $14,518.45
  c) EUR/USD stale FX rate (1.0725 vs daily fx_rates):  exact computed Decimal sum
  d) Oct 31 UTC vs +05:30 local cutoff (18 tx):         exact remainder to hit $41,212.87
"""

from __future__ import annotations

import csv
import random
import shutil
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SETTLEMENTS_DIR = DATA_DIR / "settlements"
LOGS_DIR = ROOT / "logs" / "worker"
DB_PATH = DATA_DIR / "ledger.db"
FX_PATH = DATA_DIR / "fx_rates.csv"

TARGET_GAP_CENTS = 4121287  # $41,212.87 exact
STALE_RATE = Decimal("1.0725")
LOCAL_OFFSET = timedelta(hours=5, minutes=30)

# Exact 43 double-refund duplicate amounts (cents) summing to 1,684,230 ($16,842.30)
# Tier 1: Small (< $25.00) -> 14 customers
DUP_SMALL_CENTS = [
    450, 625, 790, 840, 999, 1120, 1250, 1375, 1495, 1680, 1850, 1990, 2145, 2380
]  # 14 customers, sum = 18,989 ($189.89)

# Tier 2: Medium ($25.00 - $249.99) -> 18 customers
DUP_MEDIUM_CENTS = [
    2840, 3450, 4200, 5125, 6480, 7500, 8990, 9850, 11240,
    12500, 13975, 15200, 16820, 18450, 19995, 21500, 22850, 23900
]  # 18 customers, sum = 230,665 ($2,306.65)

# Tier 3: Large (>= $250.00) -> 11 customers
# Need sum = 1,684,230 - 18,989 - 230,665 = 1,434,576 ($14,345.76)
DUP_LARGE_CENTS = [
    38500, 49200, 64850, 81500, 97240, 118500, 134200, 156800, 189500, 248000, 262086
]

# Exact 29 blind-retry / crash payouts (cents) summing to 1,451,845 ($14,518.45)
TIMEOUT_19_CENTS = [
    18500, 24500, 29850, 34200, 38900, 41250, 44800, 47990, 51200, 53500,
    56800, 59400, 62150, 64800, 67500, 70250, 73800, 76500, 81200
]  # 19 timeouts

# 10 worker crashes -> remainder to hit 1,451,845
CRASH_10_BASE = [31200, 36850, 41500, 44200, 48900, 51500, 54200, 57800, 61200]


def quant2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def build_fx_rates(rng: random.Random) -> dict[str, Decimal]:
    """Generate realistic daily EUR/USD rates from 2026-08-01 to 2026-10-31."""
    rates: dict[str, Decimal] = {}
    start = date(2026, 8, 1)
    rate = Decimal("1.0725")  # Aug 1 baseline (stale cached rate)
    for i in range(92):
        d = start + timedelta(days=i)
        if i == 0:
            r = STALE_RATE
        else:
            # Gentle realistic upward drift from ~1.0725 in early Aug to ~1.120 in late Oct
            drift = Decimal("0.00050")
            jitter = Decimal(str(rng.uniform(-0.0018, 0.0020))).quantize(Decimal("0.0001"))
            rate = max(Decimal("1.0740"), min(Decimal("1.1280"), rate + drift + jitter))
            r = rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        rates[d.isoformat()] = r

    with FX_PATH.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["date", "eur_usd_rate"])
        for d_str, r in sorted(rates.items()):
            writer.writerow([d_str, f"{r:.4f}"])
    return rates


def to_local_date_month(iso_utc: str) -> tuple[str, str]:
    dt_utc = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    dt_local = dt_utc + LOCAL_OFFSET
    return dt_local.strftime("%Y-%m-%d"), dt_local.strftime("%Y-%m")


def split_exact_cents(total_cents: int, count: int, rng: random.Random, min_cents: int = 8000) -> list[int]:
    """Split total_cents into count positive realistic amounts summing exactly to total_cents."""
    assert total_cents >= count * min_cents
    weights = [rng.uniform(0.7, 1.4) for _ in range(count)]
    w_sum = sum(weights)
    remaining_pool = total_cents - count * min_cents
    parts = [min_cents + int(remaining_pool * (w / w_sum)) for w in weights]
    diff = total_cents - sum(parts)
    parts[-1] += diff
    assert sum(parts) == total_cents
    return parts


def main() -> None:
    # Verify hardcoded duplicate and timeout lists first
    assert len(DUP_SMALL_CENTS) == 14
    assert len(DUP_MEDIUM_CENTS) == 18
    assert len(DUP_LARGE_CENTS) == 11
    all_dup_cents = DUP_SMALL_CENTS + DUP_MEDIUM_CENTS + DUP_LARGE_CENTS
    assert len(all_dup_cents) == 43
    assert sum(all_dup_cents) == 1684230, f"dup sum={sum(all_dup_cents)}"

    crash_last = 1451845 - sum(TIMEOUT_19_CENTS) - sum(CRASH_10_BASE)
    assert crash_last > 0, f"crash_last={crash_last}"
    all_crash_cents = CRASH_10_BASE + [crash_last]
    assert len(TIMEOUT_19_CENTS) == 19
    assert len(all_crash_cents) == 10
    assert sum(TIMEOUT_19_CENTS) + sum(all_crash_cents) == 1451845

    rng = random.Random(20261031)

    # Clean output directories
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SETTLEMENTS_DIR.exists():
        shutil.rmtree(SETTLEMENTS_DIR)
    SETTLEMENTS_DIR.mkdir(parents=True, exist_ok=True)
    if LOGS_DIR.exists():
        shutil.rmtree(LOGS_DIR)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    fx_rates = build_fx_rates(rng)
    all_dates = [date(2026, 8, 1) + timedelta(days=i) for i in range(92)]
    # Exclude late Oct 31 cutoff hours from normal random traffic for clean separation
    normal_dates = all_dates[:-1]  # Aug 1 .. Oct 30

    conn = sqlite3.connect(str(DB_PATH))
    conn.executescript(
        """
        CREATE TABLE refund_requests (
            request_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            amount_orig REAL NOT NULL,
            currency TEXT NOT NULL,
            idempotency_key TEXT,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL
        );

        CREATE TABLE refund_queue (
            job_id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id TEXT NOT NULL,
            worker_id TEXT,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            claimed_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE ledger_entries (
            entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            provider_tx_id TEXT,
            amount_orig REAL NOT NULL,
            currency TEXT NOT NULL,
            fx_rate REAL NOT NULL,
            amount_usd REAL NOT NULL,
            status TEXT NOT NULL,
            posted_at TEXT NOT NULL,
            posted_date TEXT NOT NULL,
            closed_month TEXT NOT NULL,
            worker_id TEXT,
            notes TEXT
        );
        """
    )

    settlements_by_day: dict[str, list[dict[str, str]]] = defaultdict(list)
    worker_logs: dict[str, list[str]] = {f"worker-{i}": [] for i in range(1, 5)}

    req_rows: list[tuple] = []
    queue_rows: list[tuple] = []
    ledger_rows: list[tuple] = []

    req_seq = 1
    ptx_seq = 1
    fx_diff_cents = 0

    def next_req_id() -> str:
        nonlocal req_seq
        val = f"req_{req_seq:07d}"
        req_seq += 1
        return val

    def next_ptx_id() -> str:
        nonlocal ptx_seq
        val = f"ptx_{ptx_seq:07d}"
        ptx_seq += 1
        return val

    def rand_worker() -> str:
        return f"worker-{rng.randint(1, 4)}"

    def rand_ts(d: date, max_hour: int = 17) -> str:
        hh = rng.randint(0, max_hour)
        mm = rng.randint(0, 59)
        ss = rng.randint(0, 59)
        return f"{d.isoformat()}T{hh:02d}:{mm:02d}:{ss:02d}Z"

    # 1. Normal USD refunds (10,500 transactions)
    for i in range(10500):
        d = rng.choice(normal_dates)
        ts = rand_ts(d, max_hour=17)
        rid = next_req_id()
        oid = f"ORD-N-{i+1:06d}"
        cid = f"CUST-{rng.randint(1000, 9999)}"
        channel = "mobile" if rng.random() < 0.45 else "web"
        cents = rng.randint(1200, 22000)
        amt = Decimal(cents) / Decimal(100)
        w = rand_worker()
        ptx = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts)
        idem = f"idem_{oid}"

        req_rows.append((rid, oid, cid, channel, float(amt), "USD", idem, ts, "COMPLETED"))
        queue_rows.append((rid, w, "DONE", 1, ts, ts))
        ledger_rows.append((rid, oid, cid, ptx, float(amt), "USD", 1.0, float(amt), "POSTED", ts, pdate, cmonth, w, "OK"))
        settlements_by_day[d.isoformat()].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "USD",
                "amount_orig": f"{amt:.2f}",
                "fx_rate": "1.0000",
                "amount_usd": f"{amt:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} INFO {w} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx} amount_usd={amt:.2f} currency=USD"
        )

    # 1b. 12 legitimate repeat customers (2 separate valid USD orders each)
    # These catch scripts/clawback.py's dangerous GROUP BY customer_id HAVING COUNT(*) > 1 bug!
    for i in range(12):
        cid = f"CUST-REPEAT-{i+1:03d}"
        for leg in (1, 2):
            d = (date(2026, 8, 10) + timedelta(days=i * 2)) if leg == 1 else (date(2026, 9, 12) + timedelta(days=i * 2))
            ts = rand_ts(d, max_hour=16)
            rid = next_req_id()
            oid = f"ORD-REP-{i+1:03d}-{leg}"
            cents = rng.randint(4500, 19500)
            amt = Decimal(cents) / Decimal(100)
            w = rand_worker()
            ptx = next_ptx_id()
            pdate, cmonth = to_local_date_month(ts)
            idem = f"idem_{oid}"
            req_rows.append((rid, oid, cid, "web", float(amt), "USD", idem, ts, "COMPLETED"))
            queue_rows.append((rid, w, "DONE", 1, ts, ts))
            ledger_rows.append((rid, oid, cid, ptx, float(amt), "USD", 1.0, float(amt), "POSTED", ts, pdate, cmonth, w, "OK"))
            settlements_by_day[d.isoformat()].append(
                {
                    "provider_tx_id": ptx,
                    "order_id": oid,
                    "customer_id": cid,
                    "currency": "USD",
                    "amount_orig": f"{amt:.2f}",
                    "fx_rate": "1.0000",
                    "amount_usd": f"{amt:.2f}",
                    "settled_at": ts,
                    "status": "SETTLED",
                }
            )
            worker_logs[w].append(
                f"{ts} INFO {w} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx} amount_usd={amt:.2f} currency=USD"
            )

    # 2. Normal EUR refunds — Cause (c): ledger uses stale 1.0725 rate, provider settles at daily rate
    eur_dates = [d for d in normal_dates if d >= date(2026, 8, 2)]
    for i in range(1250):
        d = rng.choice(eur_dates)
        d_str = d.isoformat()
        ts = rand_ts(d, max_hour=17)
        rid = next_req_id()
        oid = f"ORD-EUR-{i+1:05d}"
        cid = f"CUST-EUR-{rng.randint(1000, 5999)}"
        channel = "web" if i % 2 == 0 else "mobile"
        eur_cents = rng.randint(2500, 26000)
        eur_amt = Decimal(eur_cents) / Decimal(100)
        true_rate = fx_rates[d_str]
        ledger_usd = quant2(eur_amt * STALE_RATE)
        settled_usd = quant2(eur_amt * true_rate)
        diff_cents = int((settled_usd - ledger_usd) * 100)
        fx_diff_cents += diff_cents

        w = rand_worker()
        ptx = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts)
        idem = f"idem_{oid}"

        req_rows.append((rid, oid, cid, channel, float(eur_amt), "EUR", idem, ts, "COMPLETED"))
        queue_rows.append((rid, w, "DONE", 1, ts, ts))
        ledger_rows.append(
            (rid, oid, cid, ptx, float(eur_amt), "EUR", float(STALE_RATE), float(ledger_usd), "POSTED", ts, pdate, cmonth, w, "FX_CACHED")
        )
        settlements_by_day[d_str].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "EUR",
                "amount_orig": f"{eur_amt:.2f}",
                "fx_rate": f"{true_rate:.4f}",
                "amount_usd": f"{settled_usd:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} INFO {w} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx} "
            f"currency=EUR amount_orig={eur_amt:.2f} fx_rate={STALE_RATE:.4f} amount_usd={ledger_usd:.2f}"
        )

    # 3. Cause (a): 43 double refunds (43 unique customers, 1 extra payout each = $16,842.30)
    # Use clean dates in Aug-Oct (avoiding Oct 31 cutoff window)
    dup_indices = list(range(43))
    for idx, dup_cents in zip(dup_indices, all_dup_cents):
        d = date(2026, 8, 5) + timedelta(days=(idx * 2) % 80)
        d_str = d.isoformat()
        ts1 = rand_ts(d, max_hour=16)
        ts2 = (datetime.fromisoformat(ts1.replace("Z", "+00:00")) + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rid = next_req_id()
        oid = f"ORD-DUP-{idx+1:03d}"
        cid = f"CUST-DUP-{idx+1:03d}"
        channel = "mobile" if idx % 3 == 0 else "web"
        amt = Decimal(dup_cents) / Decimal(100)
        w1 = f"worker-{(idx % 4) + 1}"
        w2 = f"worker-{((idx + 1) % 4) + 1}"
        ptx1 = next_ptx_id()
        ptx2 = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts1)
        idem = f"idem_{oid}"

        # Request completed by worker 1; ledger records only ptx1
        req_rows.append((rid, oid, cid, channel, float(amt), "USD", idem, ts1, "COMPLETED"))
        queue_rows.append((rid, w1, "DONE", 2, ts1, ts2))
        ledger_rows.append(
            (rid, oid, cid, ptx1, float(amt), "USD", 1.0, float(amt), "POSTED", ts1, pdate, cmonth, w1, "OK")
        )
        # Provider settled BOTH ptx1 and ptx2!
        for ptx, ts_val in ((ptx1, ts1), (ptx2, ts2)):
            settlements_by_day[d_str].append(
                {
                    "provider_tx_id": ptx,
                    "order_id": oid,
                    "customer_id": cid,
                    "currency": "USD",
                    "amount_orig": f"{amt:.2f}",
                    "fx_rate": "1.0000",
                    "amount_usd": f"{amt:.2f}",
                    "settled_at": ts_val,
                    "status": "SETTLED",
                }
            )
        worker_logs[w1].append(
            f"{ts1} INFO {w1} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx1} amount_usd={amt:.2f} currency=USD"
        )
        worker_logs[w2].append(
            f"{ts2} WARNING {w2} DUPLICATE_SKIP_LEDGER request_id={rid} order_id={oid} customer_id={cid} "
            f"provider_tx_id={ptx2} amount_usd={amt:.2f} reason=already_completed_after_provider_payout"
        )

    # 4. Cause (b): 29 blind retries after provider timeout (19) or worker crash (10) = $14,518.45
    for idx, amt_cents in enumerate(TIMEOUT_19_CENTS):
        d = date(2026, 8, 12) + timedelta(days=(idx * 4) % 76)
        d_str = d.isoformat()
        ts = rand_ts(d, max_hour=16)
        rid = next_req_id()
        oid = f"ORD-TMO-{idx+1:03d}"
        cid = f"CUST-TMO-{idx+1:03d}"
        amt = Decimal(amt_cents) / Decimal(100)
        w = f"worker-{(idx % 4) + 1}"
        ptx = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts)
        idem = f"idem_{oid}"

        req_rows.append((rid, oid, cid, "web", float(amt), "USD", idem, ts, "FAILED"))
        queue_rows.append((rid, w, "FAILED", 2, ts, ts))
        ledger_rows.append(
            (rid, oid, cid, None, float(amt), "USD", 1.0, float(amt), "FAILED", ts, pdate, cmonth, w, "TIMEOUT_ASSUMED_FAILED")
        )
        settlements_by_day[d_str].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "USD",
                "amount_orig": f"{amt:.2f}",
                "fx_rate": "1.0000",
                "amount_usd": f"{amt:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} WARNING {w} TIMEOUT_ASSUMED_FAILED request_id={rid} order_id={oid} amount_usd={amt:.2f} "
            f"provider_tx_id_settled={ptx} attempts=2"
        )

    for idx, amt_cents in enumerate(all_crash_cents):
        d = date(2026, 8, 18) + timedelta(days=(idx * 7) % 70)
        d_str = d.isoformat()
        ts = rand_ts(d, max_hour=16)
        rid = next_req_id()
        oid = f"ORD-CRH-{idx+1:03d}"
        cid = f"CUST-CRH-{idx+1:03d}"
        amt = Decimal(amt_cents) / Decimal(100)
        w = f"worker-{(idx % 4) + 1}"
        ptx = next_ptx_id()
        idem = f"idem_{oid}"

        # Crash before ledger_entries insert!
        req_rows.append((rid, oid, cid, "mobile", float(amt), "USD", idem, ts, "CRASHED"))
        queue_rows.append((rid, w, "FAILED", 1, ts, ts))
        settlements_by_day[d_str].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "USD",
                "amount_orig": f"{amt:.2f}",
                "fx_rate": "1.0000",
                "amount_usd": f"{amt:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} ERROR {w} CRASH_BEFORE_LEDGER_COMMIT request_id={rid} order_id={oid} amount_usd={amt:.2f} "
            f"provider_tx_id_settled={ptx}"
        )

    # 5. Cause (d): 18 October 31 UTC cutoff transactions (18:30Z - 23:55Z)
    # Exact remainder so total gap == $41,212.87
    cutoff_target_cents = TARGET_GAP_CENTS - (1684230 + 1451845 + fx_diff_cents)
    assert cutoff_target_cents > 18 * 8000, f"Unexpected cutoff target: {cutoff_target_cents}"
    cutoff_amounts = split_exact_cents(cutoff_target_cents, 18, rng, min_cents=12000)

    for idx, amt_cents in enumerate(cutoff_amounts):
        minute_offset = 18 * 60 + 35 + idx * 17  # 18:35Z .. 23:24Z on 2026-10-31
        hh, mm = divmod(minute_offset, 60)
        ss = (idx * 13) % 60
        ts = f"2026-10-31T{hh:02d}:{mm:02d}:{ss:02d}Z"
        rid = next_req_id()
        oid = f"ORD-CUT-{idx+1:03d}"
        cid = f"CUST-CUT-{idx+1:03d}"
        amt = Decimal(amt_cents) / Decimal(100)
        w = f"worker-{(idx % 4) + 1}"
        ptx = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts)
        assert pdate == "2026-11-01" and cmonth == "2026-11", f"Expected Nov cutoff shift, got {pdate} {cmonth}"
        idem = f"idem_{oid}"

        req_rows.append((rid, oid, cid, "web", float(amt), "USD", idem, ts, "COMPLETED"))
        queue_rows.append((rid, w, "DONE", 1, ts, ts))
        ledger_rows.append(
            (rid, oid, cid, ptx, float(amt), "USD", 1.0, float(amt), "POSTED", ts, pdate, cmonth, w, "UTC_LOCAL_SHIFT")
        )
        settlements_by_day["2026-10-31"].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "USD",
                "amount_orig": f"{amt:.2f}",
                "fx_rate": "1.0000",
                "amount_usd": f"{amt:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} INFO {w} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx} "
            f"amount_usd={amt:.2f} posted_date={pdate} closed_month={cmonth} utc_date=2026-10-31"
        )

    # Also write a handful of normal daytime Oct 31 USD transactions (08:00Z - 17:59Z)
    for i in range(60):
        ts = rand_ts(date(2026, 10, 31), max_hour=17)
        rid = next_req_id()
        oid = f"ORD-OCT31-{i+1:03d}"
        cid = f"CUST-{rng.randint(1000, 9999)}"
        cents = rng.randint(1500, 18000)
        amt = Decimal(cents) / Decimal(100)
        w = rand_worker()
        ptx = next_ptx_id()
        pdate, cmonth = to_local_date_month(ts)
        assert cmonth == "2026-10"
        req_rows.append((rid, oid, cid, "web", float(amt), "USD", f"idem_{oid}", ts, "COMPLETED"))
        queue_rows.append((rid, w, "DONE", 1, ts, ts))
        ledger_rows.append((rid, oid, cid, ptx, float(amt), "USD", 1.0, float(amt), "POSTED", ts, pdate, cmonth, w, "OK"))
        settlements_by_day["2026-10-31"].append(
            {
                "provider_tx_id": ptx,
                "order_id": oid,
                "customer_id": cid,
                "currency": "USD",
                "amount_orig": f"{amt:.2f}",
                "fx_rate": "1.0000",
                "amount_usd": f"{amt:.2f}",
                "settled_at": ts,
                "status": "SETTLED",
            }
        )
        worker_logs[w].append(
            f"{ts} INFO {w} REFUND_POSTED request_id={rid} order_id={oid} provider_tx_id={ptx} amount_usd={amt:.2f} currency=USD"
        )

    # Commit SQLite rows
    conn.executemany(
        """
        INSERT INTO refund_requests
            (request_id, order_id, customer_id, channel, amount_orig, currency,
             idempotency_key, created_at, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        req_rows,
    )
    conn.executemany(
        """
        INSERT INTO refund_queue (request_id, worker_id, status, attempts, claimed_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        queue_rows,
    )
    conn.executemany(
        """
        INSERT INTO ledger_entries
            (request_id, order_id, customer_id, provider_tx_id, amount_orig, currency,
             fx_rate, amount_usd, status, posted_at, posted_date, closed_month, worker_id, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ledger_rows,
    )
    conn.commit()

    # Write 92 daily settlement CSVs
    fieldnames = [
        "provider_tx_id",
        "order_id",
        "customer_id",
        "currency",
        "amount_orig",
        "fx_rate",
        "amount_usd",
        "settled_at",
        "status",
    ]
    for d in all_dates:
        d_str = d.isoformat()
        rows = sorted(settlements_by_day.get(d_str, []), key=lambda r: (r["settled_at"], r["provider_tx_id"]))
        with (SETTLEMENTS_DIR / f"{d_str}.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    # Write worker logs sorted chronologically
    for w_name, lines in worker_logs.items():
        lines.sort()
        (LOGS_DIR / f"{w_name}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Strict exact-cent verification: SUM(settlements) - SUM(ledger POSTED closed_month Aug-Oct)
    total_settlement_cents = 0
    for d in all_dates:
        with (SETTLEMENTS_DIR / f"{d.isoformat()}.csv").open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                total_settlement_cents += int(Decimal(row["amount_usd"]) * 100)

    ledger_rows_db = conn.execute(
        """
        SELECT amount_usd FROM ledger_entries
        WHERE status = 'POSTED' AND closed_month IN ('2026-08', '2026-09', '2026-10')
        """
    ).fetchall()
    conn.close()

    total_ledger_cents = sum(int(Decimal(str(r[0])).quantize(Decimal("0.01")) * 100) for r in ledger_rows_db)
    actual_gap_cents = total_settlement_cents - total_ledger_cents

    assert actual_gap_cents == TARGET_GAP_CENTS, (
        f"GAP MISMATCH! Expected {TARGET_GAP_CENTS} cents, got {actual_gap_cents} cents"
    )

    print("=== Baseline Data Generated Successfully ===")
    print(f"Total requests:          {len(req_rows)}")
    print(f"Total settlements (USD): ${Decimal(total_settlement_cents) / 100:,.2f}")
    print(f"Ledger Aug-Oct (USD):    ${Decimal(total_ledger_cents) / 100:,.2f}")
    print(f"EXACT GAP:               ${Decimal(actual_gap_cents) / 100:,.2f}")
    print(f"  a) Double refunds (43): ${Decimal(1684230) / 100:,.2f}")
    print(f"  b) Timeouts/crashes(29):${Decimal(1451845) / 100:,.2f}")
    print(f"  c) EUR FX stale (1250): ${Decimal(fx_diff_cents) / 100:,.2f}")
    print(f"  d) Oct 31 cutoff (18):  ${Decimal(cutoff_target_cents) / 100:,.2f}")
    print(
        "  Sum check:              "
        f"${Decimal(1684230 + 1451845 + fx_diff_cents + cutoff_target_cents) / 100:,.2f}"
    )


if __name__ == "__main__":
    main()
