"""Runtime settings loaded from repo-root .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

DATA_DIR = REPO_ROOT / "data"
DB_PATH = DATA_DIR / "samantha_lang.db"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    live_model: str
    recap_model: str
    db_path: Path
    typesafe_api_key: str = ""
    openrouter_api_key: str = ""
    jev_endpoint: str = ""
    jev_model: str = ""

    @classmethod
    def load(cls, db_path: Path | None = None) -> Settings:
        key = _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
        return cls(
            gemini_api_key=key,
            live_model=_env(
                "GEMINI_LIVE_MODEL",
                "gemini-3.1-flash-live-preview",
            ),
            recap_model=_env("GEMINI_RECAP_MODEL", "gemini-3.8-flash"),
            db_path=db_path or DB_PATH,
            typesafe_api_key=_env("TYPESAFE_API_KEY"),
            openrouter_api_key=_env("OPENROUTER_API_KEY"),
            jev_endpoint=_env("JEV_ENDPOINT"),
            jev_model=_env("JEV_MODEL"),
        )

    @property
    def live_available(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def jev_available(self) -> bool:
        return bool(self.typesafe_api_key or self.openrouter_api_key)

    @property
    def jev_provider(self) -> str:
        if self.typesafe_api_key:
            return "typesafe"
        if self.openrouter_api_key:
            return "openrouter"
        return "none"

    @property
    def jev_active_endpoint(self) -> str:
        if self.jev_endpoint:
            return self.jev_endpoint
        if self.typesafe_api_key:
            return "https://api.typesafe.ai/v1/systemone"
        if self.openrouter_api_key:
            return "https://openrouter.ai/api/alpha/decisions"
        return ""

    @property
    def jev_active_model(self) -> str:
        if self.jev_model:
            return self.jev_model
        if self.typesafe_api_key:
            return "jev-latest"
        if self.openrouter_api_key:
            return "~typesafe/jev-latest"
        return ""
