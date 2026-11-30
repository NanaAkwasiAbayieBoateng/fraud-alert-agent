# Fraud Alert Agent — LLM Agent with Tool Use

**Status:** Production-hardened — CLI + FastAPI service, Docker, CI · **Roadmap stage:** Advanced (Project P4)
Part of the [ML / AI Engineer Roadmap](https://github.com/NanaAkwasiAbayieBoateng/ai-ml-engineer-roadmap) — full plan in the roadmap's [P4 deep-dive](https://github.com/NanaAkwasiAbayieBoateng/ai-ml-engineer-roadmap/blob/main/projects/p4-llm-agent.md).

📖 New here? Read [BLOG_POST.md](BLOG_POST.md) — a file-by-file walkthrough of the whole project.

An agent that investigates a fraud alert — gathers evidence with real tools and drafts a case summary for human approval. Bounded job, done safely, with receipts.

## Plan

1. **The job:** given an alert, gather evidence and draft a case summary. One job, done well.
2. **Tools (at least 3),** each with a strict input schema: a read-only SQL tool over a transactions database, document search (from [fraud-docs-rag](https://github.com/NanaAkwasiAbayieBoateng/fraud-docs-rag)), and one external API or stats tool.
3. **Agent loop in LangGraph:** plan → call tools → observe → next step or finish. Hard caps on steps and spend per run.
4. **Error recovery:** retries with backoff, fallbacks when a tool returns nothing, and a defined "give up and say why" path.
5. **Guardrails:** SELECT-only enforcement, PII redaction, tool allowlist.
6. **Human-in-the-loop:** the agent drafts; a human approves before anything is filed or sent.
7. **Tracing:** every step logged — prompts, tool calls, results, latency, cost.
8. **Scenario tests:** 10 end-to-end scenarios including a prompt-injection attempt hidden in a retrieved document, which the agent must not follow.

## Done when

The agent passes the scenario set with full traces, the injection attempt is demonstrably blocked, and the approval step works.

## What's in the project

- `agent_app/llm.py` — Ollama chat client (local, free) + a scripted fake LLM for tests.
- `agent_app/db.py` — SQLite demo database with deterministic synthetic accounts, transactions, and alerts (alert `A1` is the demo case).
- `agent_app/tools.py` — three allowlisted tools with strict schemas: `sql_query` (SELECT-only, enforced in code and via a read-only connection), `doc_search` (keyword search over `docs/`), `account_stats`.
- `agent_app/guardrails.py` — PII redaction (emails, Luhn-checked card numbers, phone numbers) and prompt-injection flagging.
- `agent_app/trace.py` — JSONL tracer: prompts, tool calls, results, and latency for every step, PII-redacted.
- `agent_app/graph.py` — LangGraph state graph: plan → tool loop with hard step and token-spend caps → draft case summary → human approval gate. Nothing is filed until `approve()` is called.
- `agent_app/run.py` — CLI entry point.
- `agent_app/config.py` — one `Settings` object built from the environment (model, paths, caps, optional API key, log level) shared by the CLI and the service, plus the single logging setup.
- `agent_app/api.py` — the FastAPI service: `GET /health`, `GET /alerts`, `GET /alerts/{id}`, `POST /alerts/{id}/investigate`, `POST /alerts/{id}/decision`. The agent only drafts; filing happens exclusively through the decision endpoint. Every investigation and human decision is persisted to audit tables (`investigations`, `decisions`) in the same SQLite database. If `AGENT_API_KEY` is set, the POST endpoints require it as an `X-API-Key` header.
- `docs/` — three short policy documents plus a customer message containing a prompt-injection attempt, which the security test in `tests/test_agent.py` proves the agent does not follow.
- `tests/` — SELECT-only enforcement, PII redaction, step/spend caps, approval gating, a full scripted investigation, the injection test, and the API flow (investigate → approve/reject, audit, API key). The suite runs **without Ollama** (scripted fake LLM).
- `Dockerfile` / `docker-compose.yml` / `.github/workflows/ci.yml` — a slim non-root image whose entrypoint seeds the database on first start (an existing database is migrated, never reseeded); a Compose stack that runs Ollama beside the service with the database on a volume; CI running the tests plus a Docker build and container smoke test on every push.

## Setup

You need Python 3.11+ and [Ollama](https://ollama.com) installed and running (`ollama serve`). Everything is free and local — no API keys. Copy `.env.example` to `.env` if you want to change the model, host, or caps.

## Run commands

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies (runtime only; the Docker image uses this file too)
pip install -r requirements.txt

# 3. Pull the local LLM (Ollama must be installed and running)
ollama pull llama3.1:8b

# 4. Seed the local demo database (synthetic data; safe to re-run)
python -m agent_app.db

# 5. Run an investigation — interactive approval
python -m agent_app.run --alert-id A1

# 6. Run an investigation — auto-approve (demo mode)
python -m agent_app.run --alert-id A1 --auto-approve

# 7. Or run the service and drive it over HTTP
uvicorn agent_app.api:app --port 8000

# 8. Run the test suite (no Ollama needed — tests use a scripted fake LLM)
pip install -r requirements-dev.txt
pytest
```

With the service running:

```bash
curl -s http://localhost:8000/health
curl -s http://localhost:8000/alerts
curl -s -X POST http://localhost:8000/alerts/A1/investigate
curl -s -X POST http://localhost:8000/alerts/A1/decision \
  -H 'Content-Type: application/json' \
  -d '{"decision": "approve", "decided_by": "analyst.jane"}'
```

## Run with Docker

No local Python or Ollama install needed — the Compose stack runs both:

```bash
docker compose up --build
```

First run pulls the model (~5 GB) and seeds the database; the database
persists on the `agent_data` volume, so filed cases and the decision
audit survive restarts. The API is then at http://localhost:8000.

The run prints the investigation plan and the draft case summary, writes a full JSONL trace to `traces/<alert-id>.jsonl`, and — in interactive mode — asks before filing anything. Alerts `A2` and `A3` are also seeded if you want to try other cases.

## Stack

Python · LangGraph · FastAPI · Ollama (local LLM) · SQLite · httpx · pydantic · Docker · GitHub Actions CI
