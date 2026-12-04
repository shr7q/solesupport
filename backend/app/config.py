"""Typed application settings, loaded from environment / .env.

Required-in-production values are validated in `Settings.missing_for_readiness`, so a missing
optional provider never crashes the API but `/readyz` reports which capability is unavailable.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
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
    llm_fallback_provider: str = "anthropic"
    llm_fallback_model: str | None = None
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    llm_fast_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = "low"
    llm_timeout_seconds: float = Field(default=20, gt=0)
    llm_max_attempts: int = Field(default=2, ge=1, le=4)
    anthropic_refusal_fallback: bool = True
    circuit_breaker_threshold: int = Field(default=3, ge=1)
    circuit_breaker_cooldown_seconds: float = Field(default=30, gt=0)

    # Agent loop bounds
    max_tool_calls: int = Field(default=12, ge=1)
    max_planner_iterations: int = Field(default=8, ge=1)
    turn_timeout_seconds: float = Field(default=45, gt=0)
    verifier_timeout_seconds: float = Field(default=10, gt=0)
    verify_max_attempts: int = Field(default=5, ge=1)

    # Voice
    voice_enabled: bool = True
    livekit_url: str | None = None
    livekit_api_key: SecretStr | None = None
    livekit_api_secret: SecretStr | None = None
    livekit_agent_name: str = "solesupport-voice"
    voice_token_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    max_voice_session_seconds: int = 600

    session_ttl_seconds: int = 7200
    demo_failure_injection: bool = True

    # Abuse and spend protection (0 disables a limit)
    rate_limit_messages_per_minute: int = Field(default=8, ge=0)  # per session, chat + voice
    rate_limit_sessions_per_hour: int = Field(default=20, ge=0)  # per client IP
    rate_limit_voice_tokens_per_hour: int = Field(default=12, ge=0)  # per session
    # Stop answering new questions once today's recorded model spend (UTC) reaches this.
    daily_budget_usd: float = Field(default=2.0, ge=0)
    # Read the client IP from X-Forwarded-For (only behind a trusted proxy, e.g. Railway).
    trust_proxy_headers: bool = False

    # Data and retrieval
    policy_rules_path: Path = REPO_ROOT / "data" / "policy_rules.yaml"
    knowledge_base_dir: Path = REPO_ROOT / "data" / "knowledge_base"
    seed_path: Path = REPO_ROOT / "data" / "seed" / "fixtures.json"
    # Anchor for relative fixture dates (YYYY-MM-DD, store timezone). Empty = today.
    demo_base_date: date | None = None
    # "openai" for real embeddings. "hashing" is a deterministic lexical stand-in for tests
    # and keyless local runs only; it is not semantic and is refused in production.
    embedding_provider: Literal["openai", "hashing"] = "openai"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = Field(default=1536, ge=8, le=1536)
    retrieval_top_k: int = Field(default=5, ge=1, le=10)
    retrieval_token_budget: int = Field(default=1800, ge=200)

    @field_validator(
        "demo_base_date", "llm_effort", "llm_fast_effort", "llm_primary_model",
        "llm_fast_model", "llm_fallback_model", mode="before",
    )  # fmt: skip
    @classmethod
    def _empty_none(cls, v: object) -> object:
        return None if v == "" else v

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
        if self.embedding_provider == "openai" and self.openai_api_key is None:
            missing.append("OPENAI_API_KEY")
        if self.is_production and self.embedding_provider != "openai":
            missing.append("EMBEDDING_PROVIDER")
        if self.admin_token is None:
            missing.append("ADMIN_TOKEN")
        if not self.llm_primary_model:
            missing.append("LLM_PRIMARY_MODEL")
        key = {"anthropic": self.anthropic_api_key, "openai": self.openai_api_key}
        if key.get(self.llm_primary_provider) is None:
            missing.append(f"{self.llm_primary_provider.upper()}_API_KEY")
        return missing


@lru_cache
def get_settings() -> Settings:
    return Settings()
