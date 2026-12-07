"""Settings, read once from the environment (and from backend/.env if present)."""

import base64
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_env_file() -> None:
    path = BACKEND_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _flag(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class Settings:
    database_url: str
    gemini_api_key: str
    gemini_model: str
    gemini_embedding_model: str
    secret_key: bytes
    frontend_url: str
    cookie_secure: bool
    allow_private_store_urls: bool
    model_calls_per_minute: int


@lru_cache
def settings() -> Settings:
    _load_env_file()
    raw_key = os.environ.get("SECRET_KEY", "")
    try:
        secret_key = base64.b64decode(raw_key)
    except Exception:
        secret_key = b""
    if len(secret_key) != 32:
        raise RuntimeError(
            "SECRET_KEY must be 32 random bytes in base64. See backend/.env.example."
        )
    return Settings(
        database_url=os.environ.get("DATABASE_URL", "postgresql:///agentx"),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
        gemini_embedding_model=os.environ.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
        secret_key=secret_key,
        frontend_url=os.environ.get("FRONTEND_URL", "http://localhost:3001").rstrip("/"),
        cookie_secure=_flag("COOKIE_SECURE", False),
        allow_private_store_urls=_flag("ALLOW_PRIVATE_STORE_URLS", True),
        model_calls_per_minute=int(os.environ.get("MODEL_CALLS_PER_MINUTE", "8")),
    )
