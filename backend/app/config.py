"""Typed application settings, loaded from environment / .env.

Required-in-production values are validated in `Settings.missing_for_readiness`, so a missing
optional provider never crashes the API but `/readyz` reports which capability is unavailable.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_demo_mode: bool = True
    app_secret: SecretStr = SecretStr("dev-insecure-secret")
    frontend_origin: str = "http://localhost:3000"
    database_url: SecretStr | None = None
    admin_token: SecretStr | None = None

    # LLMs (model IDs come from env only)
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    llm_primary_provider: str = "anthropic"
    llm_primary_model: str | None = None
    llm_fast_model: str | None = None
    llm_fallback_provider: str = "openai"
    llm_fallback_model: str | None = None

    # Voice
    voice_enabled: bool = True
    livekit_url: str | None = None
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    livekit_agent_name: str = "solesupport-voice"
    voice_token_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    max_voice_session_seconds: int = 600

    session_ttl_seconds: int = 7200

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def livekit_configured(self) -> bool:
        return bool(self.livekit_url and self.livekit_api_key and self.livekit_api_secret)

    def missing_for_readiness(self) -> list[str]:
        """Names of settings whose absence disables an assessment capability.

        Returns env var names only, never values.
        """
        missing: list[str] = []
        if self.database_url is None:
            missing.append("DATABASE_URL")
        if self.voice_enabled and not self.livekit_configured:
            missing += [
                n
                for n, v in (
                    ("LIVEKIT_URL", self.livekit_url),
                    ("LIVEKIT_API_KEY", self.livekit_api_key),
                    ("LIVEKIT_API_SECRET", self.livekit_api_secret),
                )
                if not v
            ]
        if self.is_production and self.app_secret.get_secret_value() == "dev-insecure-secret":
            missing.append("APP_SECRET")
        return missing


@lru_cache
def get_settings() -> Settings:
    return Settings()
