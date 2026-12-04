"""Typed, validated view of `data/policy_rules.yaml` (the canonical policy constants)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import REPO_ROOT

DEFAULT_POLICY_RULES_PATH = REPO_ROOT / "data" / "policy_rules.yaml"


class Tier(StrEnum):
    standard = "standard"
    gold = "gold"
    elite = "elite"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_range(v: tuple[int, int]) -> tuple[int, int]:
    lo, hi = v
    if lo < 0 or hi < lo:
        raise ValueError(f"invalid range {v}")
    return v


class TierRules(_Strict):
    monthly_fee_cents: int = Field(ge=0)
    return_days: int = Field(ge=0)
    return_fee_cents: int = Field(ge=0)
    exchange_fee_cents: int = Field(ge=0)
    refund_business_days: tuple[int, int]
    warranty_days: int = Field(ge=0)
    requires_active_contract: bool
    shipping_business_days: tuple[int, int]
    express_fee_cents: int = Field(ge=0)
    priority_support: bool

    @field_validator("refund_business_days", "shipping_business_days")
    @classmethod
    def _ranges(cls, v: tuple[int, int]) -> tuple[int, int]:
        return _check_range(v)


class ReturnRules(_Strict):
    require_delivered: bool
    window_inclusive: bool
    final_sale_allowed: bool
    customized_allowed: bool
    require_condition_attestation: bool
    outbound_shipping_refundable: bool
    refund_after_inspection: bool
    max_quantity_per_action: int = Field(ge=1)


class PolicyRules(_Strict):
    policy_version: str = Field(min_length=1)
    effective_from: date
    store_timezone: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    membership: dict[Tier, TierRules]
    returns: ReturnRules
    confirmation_ttl_seconds: int = Field(ge=60, le=3600)

    @field_validator("store_timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {v!r}") from exc
        return v

    @model_validator(mode="after")
    def _consistency(self) -> PolicyRules:
        missing = set(Tier) - set(self.membership)
        if missing:
            raise ValueError(f"membership rules missing tiers: {sorted(missing)}")
        std = self.membership[Tier.standard]
        if std.requires_active_contract or std.monthly_fee_cents != 0:
            raise ValueError("standard tier must be free and need no contract")
        for tier in (Tier.gold, Tier.elite):
            r = self.membership[tier]
            if not r.requires_active_contract:
                raise ValueError(f"{tier} must require an active contract")
            # A paid tier must never be worse than Standard on the rules we quote.
            if r.return_days < std.return_days or r.warranty_days < std.warranty_days:
                raise ValueError(f"{tier} benefits are below standard")
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.store_timezone)

    def tier(self, tier: Tier | str) -> TierRules:
        return self.membership[Tier(tier)]


def load_policy_rules(path: Path | str | None = None) -> PolicyRules:
    p = Path(path) if path else DEFAULT_POLICY_RULES_PATH
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    return PolicyRules.model_validate(raw)


@lru_cache
def get_policy_rules() -> PolicyRules:
    from app.config import get_settings

    return load_policy_rules(get_settings().policy_rules_path)
