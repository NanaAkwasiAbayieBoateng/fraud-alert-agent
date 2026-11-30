# Fraud Alert Agent — FastAPI service image.
#
# The service talks to Ollama over HTTP (OLLAMA_HOST); Ollama itself is
# NOT baked into this image. Run both together with docker-compose.yml,
# or point OLLAMA_HOST at an Ollama already running on the host.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AGENT_DB_PATH=/app/data/fraud.db \
    AGENT_TRACE_DIR=/app/traces

WORKDIR /app

# Dependencies first, so this layer stays cached unless requirements change.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code, the policy docs the agent searches, and the entrypoint.
# The database is NOT copied: it is generated state, seeded by the
# entrypoint on first start (and persisted on a volume under compose).
COPY agent_app/ ./agent_app/
COPY docs/ ./docs/
COPY docker-entrypoint.sh .

# Run as a non-root user; the data and traces dirs must be writable
# for the seeded database and the per-alert trace files.
RUN useradd --create-home appuser \
    && mkdir -p /app/data /app/traces \
    && chown -R appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

ENTRYPOINT ["sh", "docker-entrypoint.sh"]
