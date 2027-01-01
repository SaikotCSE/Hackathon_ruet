"""Settings, read once from the environment (or `.env` at the repo root)."""

import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Values are pasted into web forms, so a space or a line break at the end must not break a key.
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore", str_strip_whitespace=True)

    # Byte City: the only two values that differ between Test Runner and Evaluator.
    city_url: str = "http://localhost:12027"
    city_key: str = Field(default="", repr=False)

    # Gemini, most capable model first.
    gemini_api_keys: str = Field(default="", repr=False)
    gemini_primary_model: str = "gemini-3.8-flash"
    gemini_fallback_models: str = "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    gemini_thinking_level: str = "LOW"

    database_url: str = Field(default="postgresql+asyncpg://postgres@localhost:5432/golden_hour", repr=False)

    cors_origins: str = "http://localhost:5173"
    # The first logins, created once. Passwords are never written to logs or to the repo.
    seed_admin_email: str = ""
    seed_admin_password: str = Field(default="", repr=False)
    seed_bcb_email: str = ""
    seed_bcb_password: str = Field(default="", repr=False)
    seed_neon_email: str = ""
    seed_neon_password: str = Field(default="", repr=False)
    jwt_secret: str = Field(default="", repr=False)
    jwt_expire_minutes: int = 720
    # Set by Render. Shown in the admin panel, so anyone can check which commit is running.
    render_git_commit: str = "local"

    @field_validator("city_url", "city_key")
    @classmethod
    def first_word(cls, value: str) -> str:
        """The next line of a file is easily pasted along, and then no request would work."""
        return next(iter(value.split()), "")

    @field_validator("city_url")
    @classmethod
    def without_last_slash(cls, url: str) -> str:
        """The address names the server that a run belongs to, so it must always look the same."""
        return url.rstrip("/")

    @field_validator("database_url")
    @classmethod
    def use_async_driver(cls, url: str) -> str:
        """Render and Neon hand out `postgres://...?sslmode=require`; asyncpg wants other words."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+asyncpg://" + url.removeprefix(prefix)
        return url.replace("sslmode=", "ssl=").replace("&channel_binding=require", "")

    @property
    def gemini_keys(self) -> list[str]:
        """The first word of each part, without the quotes, comment or next line that came along with it."""
        words = (re.search(r"[\w.-]+", part, re.ASCII) for part in self.gemini_api_keys.split(","))
        return [word[0] for word in words if word]

    @property
    def gemini_models(self) -> list[str]:
        """Models in the order we try them, without repeats."""
        return list(dict.fromkeys([self.gemini_primary_model, *_split(self.gemini_fallback_models)]))

    @property
    def allowed_origins(self) -> list[str]:
        return _split(self.cors_origins)


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
