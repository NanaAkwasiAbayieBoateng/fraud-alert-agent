"""Tests for the FastAPI service (agent_app.api).

Same pattern as the rest of the suite: a seeded temp database and a
ScriptedFakeLLM, so the full investigate → decide flow runs through
HTTP with no Ollama. Each test builds a fresh app, because a scripted
LLM is consumed one investigation at a time.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_app import db
from agent_app.api import create_app
from agent_app.config import Settings
from agent_app.llm import ScriptedFakeLLM

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"


def tool_json(tool, args):
    return json.dumps({"action": "tool", "tool": tool, "args": args})


def finish_json(summary):
    return json.dumps({"action": "finish", "summary": summary})


SCRIPT = [
    "Plan: inspect the flagged transaction, compare with the account baseline, check policy.",
    tool_json("sql_query", {
        "query": "SELECT txn_id, amount, merchant, ts FROM transactions "
                 "WHERE account_id = 'ACC-1001' ORDER BY ts DESC LIMIT 5",
    }),
    tool_json("account_stats", {"account_id": "ACC-1001"}),
    tool_json("doc_search", {"query": "high value new merchant review policy"}),
    finish_json(
        "Alert A1: a $2,450 ElectroWorld Online purchase at 03:12, preceded by two "
        "small test charges. Recommend: hold pending customer contact."
    ),
]


def make_client(tmp_path, responses=SCRIPT, **overrides):
    db_path = db.seed(tmp_path / "test.db")
    settings = Settings(
        db_path=db_path,
        docs_dir=DOCS_DIR,
        trace_dir=tmp_path / "traces",
        **overrides,
    )
    app = create_app(settings=settings, llm=ScriptedFakeLLM(list(responses)))
    return TestClient(app), db_path


def test_health_reports_seeded_alerts(tmp_path):
    client, _ = make_client(tmp_path)
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["alerts_total"] == 3
    assert body["alerts_open"] == 3
    assert body["awaiting_decisions"] == 0


def test_list_and_get_alert(tmp_path):
    client, _ = make_client(tmp_path)
    alerts = client.get("/alerts").json()
    assert [a["alert_id"] for a in alerts] == ["A2", "A3", "A1"]  # by created_at
    detail = client.get("/alerts/A1").json()
    assert detail["alert"]["rule"] == "high_value_new_merchant"
    assert detail["investigation"] is None
    assert detail["decisions"] == []


def test_unknown_alert_is_404(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get("/alerts/NOPE").status_code == 404
    assert client.post("/alerts/NOPE/investigate").status_code == 404


def test_investigate_then_approve_files_the_case(tmp_path):
    client, db_path = make_client(tmp_path)
    resp = client.post("/alerts/A1/investigate")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "awaiting_approval"
    assert body["filed"] is False
    assert "ElectroWorld" in body["draft"]
    assert body["investigation_id"] is not None

    assert client.get("/health").json()["awaiting_decisions"] == 1
    detail = client.get("/alerts/A1").json()
    assert detail["investigation"]["status"] == "awaiting_approval"

    decision = client.post(
        "/alerts/A1/decision",
        json={"decision": "approve", "decided_by": "analyst.jane"},
    )
    assert decision.status_code == 200
    assert decision.json()["filed"] is True
    assert decision.json()["status"] == "filed"

    assert db.get_alert(db_path, "A1")["status"] == "filed"
    detail = client.get("/alerts/A1").json()
    assert detail["investigation"]["status"] == "filed"
    assert detail["decisions"][0]["decision"] == "approved"
    assert detail["decisions"][0]["decided_by"] == "analyst.jane"

    # A decided case cannot be decided again.
    again = client.post(
        "/alerts/A1/decision",
        json={"decision": "approve", "decided_by": "analyst.jane"},
    )
    assert again.status_code == 409


def test_investigate_then_reject_records_reason(tmp_path):
    client, db_path = make_client(tmp_path)
    client.post("/alerts/A1/investigate")
    decision = client.post(
        "/alerts/A1/decision",
        json={"decision": "reject", "decided_by": "analyst.john",
              "reason": "customer confirmed the purchase"},
    )
    assert decision.status_code == 200
    assert decision.json()["filed"] is False
    assert decision.json()["status"] == "rejected"
    assert db.get_alert(db_path, "A1")["status"] == "open"
    decisions = db.list_decisions(db_path, "A1")
    assert decisions[0]["decision"] == "rejected"
    assert decisions[0]["reason"] == "customer confirmed the purchase"


def test_decision_without_investigation_is_409(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.post(
        "/alerts/A1/decision",
        json={"decision": "approve", "decided_by": "analyst.jane"},
    )
    assert resp.status_code == 409


def test_api_key_required_for_posts_when_configured(tmp_path):
    client, _ = make_client(tmp_path, api_key="s3cret")
    assert client.get("/health").status_code == 200  # reads stay open
    assert client.post("/alerts/A1/investigate").status_code == 401
    ok = client.post("/alerts/A1/investigate", headers={"X-API-Key": "s3cret"})
    assert ok.status_code == 200


def test_trace_file_written_for_investigation(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("/alerts/A1/investigate")
    trace = tmp_path / "traces" / "A1.jsonl"
    assert trace.is_file()
    events = [json.loads(line)["event"] for line in trace.read_text().splitlines()]
    assert "investigation_started" in events
    assert "draft_ready" in events
