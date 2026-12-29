"""FastAPI server for the Nexgile Refund Reconciliation dashboard.

All metrics and tables are queried live from SQLite (backend/reconciliation.db).
scripts/clawback.py is NEVER imported or executed.
"""

from __future__ import annotations

import platform
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from backend.reconcile import (
    DEFAULT_DB_PATH,
    get_causes,
    get_remediation,
    get_summary,
    query_transactions,
    run_reconciliation,
)

DB_PATH: Path = DEFAULT_DB_PATH

app = FastAPI(
    title="Nexgile Refund Reconciliation API",
    version="1.0.0",
    description="Read-only forensic reconciliation dashboard API backed by Python 3.12 + SQLite.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _require_db() -> Path:
    if not DB_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="reconciliation.db not found. Run `py -3.12 -m backend.seed` first.",
        )
    return DB_PATH


@app.get("/api/health")
def health() -> dict:
    exists = DB_PATH.exists()
    last_run = None
    if exists:
        try:
            last_run = get_summary(DB_PATH)["last_run"]
        except Exception:
            last_run = None
    return {
        "status": "ok" if exists else "degraded",
        "service": "nexgile-refund-reconciliation-api",
        "database": DB_PATH.name,
        "db_exists": exists,
        "python_version": platform.python_version(),
        "clawback_script_executed": False,
        "last_run": last_run,
    }


@app.get("/api/summary")
def summary() -> dict:
    return get_summary(_require_db())


@app.get("/api/causes")
def causes() -> dict:
    return get_causes(_require_db())


@app.get("/api/transactions")
def transactions(
    cause: Optional[str] = Query(default="all", description="Filter by cause_group or cause_code"),
    search: Optional[str] = Query(default="", description="Search order_id, customer_id, provider_tx_id, note"),
    tier: Optional[str] = Query(default="all", description="Filter by remediation_tier"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="delta_desc"),
) -> dict:
    return query_transactions(
        db_path=_require_db(),
        cause=cause,
        search=search,
        tier=tier,
        limit=limit,
        offset=offset,
        sort=sort,
    )


@app.get("/api/remediation")
def remediation() -> dict:
    return get_remediation(_require_db())


@app.post("/api/reconcile")
def reconcile_now() -> dict:
    db = _require_db()
    refreshed_summary = run_reconciliation(db_path=db, trigger_source="dashboard_button")
    refreshed_causes = get_causes(db_path=db)
    return {
        "status": "reconciled",
        "summary": refreshed_summary,
        "causes": refreshed_causes,
    }
