from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(slots=True)
class ClientConfig:
    """HTTP client behaviour. Keep secrets out of repr/logs."""

    cookie: str = ""
    user_agent: str = DEFAULT_USER_AGENT
    rate: float = 1.0  # requests per second
    timeout: float = 25.0
    max_retries: int = 4
    verbose: bool = False


def default_db_path() -> Path:
    return Path(os.getenv("BCA_DB", "data/bca.db"))


def env_cookie() -> str:
    return os.getenv("BILI_COOKIE", "").strip()


def redact_cookie(cookie: str) -> str:
    """Only for diagnostics; never print the raw value."""
    if not cookie:
        return "<empty>"
    return f"<{len(cookie)} chars, redacted>"
