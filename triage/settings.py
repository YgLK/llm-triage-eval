"""Local settings: secrets from `.env`, and the fixed model endpoints.

The secrets file is optional. A missing secret only fails when the code that
needs it runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

SECRETS_FILE = Path(".env")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# Embeds the runbooks. Rebuild the index after changing it:
# uv run python -m triage.runbooks index
EMBEDDING_MODEL = "openai/text-embedding-3-small"

OPENROUTER_API_KEY = "LLM_TRIAGE_EVAL_OPENROUTER_API_KEY"
POSTGRES_DSN = "LLM_TRIAGE_EVAL_POSTGRES_DSN"
CONTEXT7_API_KEY = "CONTEXT7_API_KEY"


def read_dotenv(path: Path = SECRETS_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    return {
        key: value for key, value in dotenv_values(path).items() if value is not None
    }


@dataclass(frozen=True)
class Settings:
    openrouter_api_key: str | None
    postgres_dsn: str | None
    context7_api_key: str | None
    openrouter_base_url: str = OPENROUTER_BASE_URL
    embedding_model: str = EMBEDDING_MODEL

    @classmethod
    def load(cls, secrets_path: Path = SECRETS_FILE) -> Settings:
        secrets = read_dotenv(secrets_path)
        return cls(
            openrouter_api_key=secrets.get(OPENROUTER_API_KEY) or None,
            postgres_dsn=secrets.get(POSTGRES_DSN) or None,
            context7_api_key=secrets.get(CONTEXT7_API_KEY) or None,
        )

    def require(self, field: str, key: str) -> str:
        value = getattr(self, field)
        if not value:
            raise RuntimeError(f"{key} is not set in {SECRETS_FILE}")
        return str(value)


def normalize_postgres_dsn(dsn: str) -> str:
    """Point a plain Postgres URL at the psycopg 3 driver SQLAlchemy needs."""
    for prefix in ("postgresql://", "postgres://"):
        if dsn.startswith(prefix):
            return "postgresql+psycopg://" + dsn.removeprefix(prefix)
    return dsn
