"""Service configuration: one place where environment becomes settings.

Every module that needs a setting takes it from here instead of reading
``os.environ`` ad hoc — the CLI and the API service therefore run with
identical configuration, and tests can build a ``Settings`` object
directly without touching the environment.

Also home to ``configure_logging``: one logging setup for the whole
service (level from ``LOG_LEVEL``), called once at process start.
Library modules just ``logging.getLogger(__name__)``.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    db_path: Path = REPO_ROOT / "data" / "fraud.db"
    docs_dir: Path = REPO_ROOT / "docs"
    trace_dir: Path = REPO_ROOT / "traces"
    max_steps: int = 8
    max_tokens: int = 20_000
    # When set, POST endpoints require this value in the X-API-Key
    # header. Unset (the local default) means no key check — the demo
    # binds to localhost; any real deployment should set it (and put
    # the service behind a proper gateway).
    api_key: str | None = None
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            ollama_host=os.environ.get("OLLAMA_HOST", cls.ollama_host),
            ollama_model=os.environ.get("OLLAMA_MODEL", cls.ollama_model),
            db_path=Path(os.environ.get("AGENT_DB_PATH", cls.db_path)),
            docs_dir=Path(os.environ.get("AGENT_DOCS_DIR", cls.docs_dir)),
            trace_dir=Path(os.environ.get("AGENT_TRACE_DIR", cls.trace_dir)),
            max_steps=int(os.environ.get("AGENT_MAX_STEPS", cls.max_steps)),
            max_tokens=int(os.environ.get("AGENT_MAX_TOKENS", cls.max_tokens)),
            api_key=os.environ.get("AGENT_API_KEY") or None,
            log_level=os.environ.get("LOG_LEVEL", cls.log_level),
        )


def configure_logging(level: str = "INFO") -> None:
    """One consistent log format for the service; safe to call twice."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
