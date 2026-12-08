"""Settings from environment variables (.env in development). No secrets in code."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv


def _req(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Setting {name} is missing. Copy .env.example to .env and fill it in.")
    return value


@dataclass(frozen=True)
class Settings:
    llm_api_key: str
    llm_model: str
    local_llm_base: str
    local_llm_model: str
    embedding_model: str
    telegram_bot_token: str
    telegram_api_base: str
    smtp_host: str
    smtp_port: int
    smtp_from: str
    review_reminder_minutes: int
    exports_dir: Path
    company_dir: Path
    data_dir: Path
    app_secret_key: str
    vault_key: str
    app_base_url: str
    app_port: int
    today: date

    def __repr__(self) -> str:  # never print secrets in logs or tracebacks
        return f"Settings(llm_model={self.llm_model!r}, telegram_api_base={self.telegram_api_base!r}, ...)"


def load(env_file: str | os.PathLike | None = ".env") -> Settings:
    if env_file and Path(env_file).exists():
        load_dotenv(env_file, override=False)
    return Settings(
        llm_api_key=_req("LLM_API_KEY"),
        llm_model=_req("LLM_MODEL"),
        local_llm_base=os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434").rstrip("/"),
        local_llm_model=os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b"),
        embedding_model=_req("EMBEDDING_MODEL"),
        telegram_bot_token=_req("TELEGRAM_BOT_TOKEN"),
        telegram_api_base=os.environ.get("TELEGRAM_API_BASE", "http://127.0.0.1:8082").rstrip("/"),
        smtp_host=os.environ.get("SMTP_HOST", "127.0.0.1"),
        smtp_port=int(os.environ.get("SMTP_PORT", "1026")),
        smtp_from=os.environ.get("SMTP_FROM", "noreply@example.test"),
        review_reminder_minutes=int(os.environ.get("REVIEW_REMINDER_MINUTES", "120")),
        exports_dir=Path(_req("EXPORTS_DIR")),
        company_dir=Path(_req("COMPANY_DIR")),
        data_dir=Path(os.environ.get("DATA_DIR", "data")),
        app_secret_key=_req("APP_SECRET_KEY"),
        vault_key=_req("VAULT_KEY"),
        app_base_url=os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000").rstrip("/"),
        app_port=int(os.environ.get("APP_PORT", "5000")),
        today=date.fromisoformat(os.environ.get("TODAY", "2026-11-20")),
    )


def load_paths(env_file: str | os.PathLike | None = ".env") -> tuple[Path, Path, Path]:
    """Only the folders, for offline commands (ingest) that need no keys. Returns exports, company, data."""
    if env_file and Path(env_file).exists():
        load_dotenv(env_file, override=False)
    return (Path(_req("EXPORTS_DIR")), Path(_req("COMPANY_DIR")), Path(os.environ.get("DATA_DIR", "data")))
