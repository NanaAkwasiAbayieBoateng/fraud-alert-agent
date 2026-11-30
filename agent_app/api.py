"""HTTP service for the fraud-alert agent (FastAPI).

The CLI (``agent_app.run``) is the demo path; this is the production
path — the same investigation graph behind an API an analyst UI or a
case-management system could call:

- ``GET  /health``                          service + queue status
- ``GET  /alerts``                          every alert and its status
- ``GET  /alerts/{id}``                     one alert, its latest
                                            investigation, and its
                                            decision history
- ``POST /alerts/{id}/investigate``         run the agent; the draft is
                                            persisted and held for a
                                            human decision
- ``POST /alerts/{id}/decision``            the human decision:
                                            approve files the case,
                                            reject records why not

The human-in-the-loop rule is unchanged: the agent can only draft.
Filing happens exclusively through the decision endpoint, and every
investigation and decision is written to the audit tables in
``agent_app.db`` (investigations / decisions), alongside the JSONL
trace.

Two honest limitations of this shape, both deliberate at this scale:
investigations run synchronously (the step/token caps bound them; a
high-volume deployment would queue them), and a draft awaiting its
decision is held by the live ``Investigation`` object in this
process — restart the service and an undecided draft must be
re-investigated (its audit row remains). LangGraph checkpointing is
the upgrade path for the second.

If ``AGENT_API_KEY`` is set, the POST endpoints require it in the
``X-API-Key`` header. Run:

    uvicorn agent_app.api:app --port 8000
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import db
from .config import Settings, configure_logging
from .graph import Investigation, build_investigation
from .llm import OllamaChatClient
from .trace import Tracer

logger = logging.getLogger(__name__)


class HealthOut(BaseModel):
    status: str
    model: str
    ollama_host: str
    alerts_total: int
    alerts_open: int
    awaiting_decisions: int


class AlertOut(BaseModel):
    alert_id: str
    account_id: str
    txn_id: str
    rule: str
    severity: str
    status: str
    created_at: str


class InvestigationOut(BaseModel):
    investigation_id: int | None = None
    alert_id: str
    status: str
    draft: str | None
    plan: str | None
    steps: int
    tokens_spent: int
    error: str | None
    filed: bool


class AlertDetailOut(BaseModel):
    alert: AlertOut
    investigation: dict | None
    decisions: list[dict]


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    decided_by: str = Field(min_length=1)
    reason: str = ""


class DecisionOut(BaseModel):
    alert_id: str
    status: str
    filed: bool
    decision_id: int


def create_app(settings: Settings | None = None, llm=None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging(settings.log_level)
    db.ensure_db(settings.db_path)
    llm = llm or OllamaChatClient(model=settings.ollama_model, host=settings.ollama_host)

    app = FastAPI(title="Fraud Alert Agent", version="1.0.0")
    app.state.settings = settings
    app.state.llm = llm
    # alert_id -> (live Investigation, investigations row id) for
    # drafts awaiting a human decision in this process.
    app.state.pending: dict[str, tuple[Investigation, int]] = {}

    def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
        if settings.api_key and x_api_key != settings.api_key:
            raise HTTPException(status_code=401, detail="missing or invalid API key")

    def _alert_or_404(alert_id: str) -> dict:
        alert = db.get_alert(settings.db_path, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail=f"unknown alert: {alert_id}")
        return alert

    @app.get("/health", response_model=HealthOut)
    def health() -> HealthOut:
        alerts = db.list_alerts(settings.db_path)
        return HealthOut(
            status="ok",
            model=settings.ollama_model,
            ollama_host=settings.ollama_host,
            alerts_total=len(alerts),
            alerts_open=sum(1 for a in alerts if a["status"] == "open"),
            awaiting_decisions=len(app.state.pending),
        )

    @app.get("/alerts", response_model=list[AlertOut])
    def alerts() -> list[dict]:
        return db.list_alerts(settings.db_path)

    @app.get("/alerts/{alert_id}", response_model=AlertDetailOut)
    def alert_detail(alert_id: str) -> AlertDetailOut:
        alert = _alert_or_404(alert_id)
        return AlertDetailOut(
            alert=alert,
            investigation=db.get_latest_investigation(settings.db_path, alert_id),
            decisions=db.list_decisions(settings.db_path, alert_id),
        )

    @app.post(
        "/alerts/{alert_id}/investigate",
        response_model=InvestigationOut,
        dependencies=[Depends(require_api_key)],
    )
    def investigate(alert_id: str) -> InvestigationOut:
        _alert_or_404(alert_id)
        settings.trace_dir.mkdir(parents=True, exist_ok=True)
        tracer = Tracer(settings.trace_dir / f"{alert_id}.jsonl")
        investigation = build_investigation(
            db_path=settings.db_path,
            docs_dir=settings.docs_dir,
            llm=llm,
            tracer=tracer,
            max_steps=settings.max_steps,
            max_tokens=settings.max_tokens,
        )
        logger.info("investigating alert %s", alert_id)
        try:
            result = investigation.run(alert_id)
        except httpx.ConnectError:
            raise HTTPException(
                status_code=503,
                detail="Ollama is unreachable; the investigation cannot run",
            ) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        row_id = db.save_investigation(settings.db_path, result)
        if result["status"] == "awaiting_approval":
            app.state.pending[alert_id] = (investigation, row_id)
        logger.info(
            "alert %s investigation finished: status=%s steps=%s tokens=%s",
            alert_id, result["status"], result["steps"], result["tokens_spent"],
        )
        return InvestigationOut(investigation_id=row_id, **result)

    @app.post(
        "/alerts/{alert_id}/decision",
        response_model=DecisionOut,
        dependencies=[Depends(require_api_key)],
    )
    def decide(alert_id: str, body: DecisionIn) -> DecisionOut:
        _alert_or_404(alert_id)
        pending = app.state.pending.get(alert_id)
        if pending is None:
            raise HTTPException(
                status_code=409,
                detail=f"no investigation of alert {alert_id} is awaiting a decision",
            )
        investigation, row_id = pending
        try:
            if body.decision == "approve":
                result = investigation.approve()
            else:
                result = investigation.reject(reason=body.reason)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        db.update_investigation_status(settings.db_path, row_id, result["status"])
        decision_id = db.record_decision(
            settings.db_path,
            alert_id,
            "approved" if body.decision == "approve" else "rejected",
            body.decided_by,
            body.reason,
        )
        del app.state.pending[alert_id]
        logger.info(
            "alert %s decision=%s by=%s filed=%s",
            alert_id, body.decision, body.decided_by, result["filed"],
        )
        return DecisionOut(
            alert_id=alert_id,
            status=result["status"],
            filed=result["filed"],
            decision_id=decision_id,
        )

    return app


app = create_app()
