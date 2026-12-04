"""Versioned price table and cost estimates. Unknown model or missing usage -> None (shown as
"unavailable"), never a guessed number."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.config import REPO_ROOT

DEFAULT_PRICING_PATH = REPO_ROOT / "data" / "pricing.yaml"


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(ge=0)
    cache_read_per_mtok: Decimal | None = Field(default=None, ge=0)
    cache_write_per_mtok: Decimal | None = Field(default=None, ge=0)


class PriceTable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pricing_version: str
    currency: str
    models: dict[str, ModelPrice]

    def cost_usd(
        self,
        model: str,
        input_tokens: int | None,
        output_tokens: int | None,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float | None:
        price = self.models.get(model)
        if price is None or input_tokens is None or output_tokens is None:
            return None
        if (cache_read_tokens and price.cache_read_per_mtok is None) or (
            cache_write_tokens and price.cache_write_per_mtok is None
        ):
            return None  # cached tokens we cannot price: unknown, not a guess
        cost = (
            input_tokens * price.input_per_mtok
            + output_tokens * price.output_per_mtok
            + cache_read_tokens * (price.cache_read_per_mtok or 0)
            + cache_write_tokens * (price.cache_write_per_mtok or 0)
        ) / 10**6
        return float(cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def load_prices(path: Path | str | None = None) -> PriceTable:
    p = Path(path) if path else DEFAULT_PRICING_PATH
    return PriceTable.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))


@lru_cache
def get_prices() -> PriceTable:
    return load_prices()
