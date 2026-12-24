"""Token prices and cost math. All money is Decimal; floats only at the JSON boundary.

Prices are USD per 1M tokens and live in the LLM config file (config/llm.toml), not in code. They
change often: verify them and add or override entries with MODEL_PRICE_OVERRIDES (JSON).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.core.config import Settings

MILLION = Decimal(1_000_000)
USD_QUANTUM = Decimal("0.00000001")  # 8 decimal places, matches the DB columns


class ModelPrice(BaseModel):
    input: Decimal  # USD per 1M input (prompt) tokens
    output: Decimal  # USD per 1M output (completion) tokens


@dataclass(frozen=True)
class Cost:
    usd: Decimal
    priced: bool  # False when the model is missing from the price table (cost recorded as 0)


def normalize_model(name: str) -> str:
    return name.strip().lower().removeprefix("models/")


def find_price(model: str | None, prices: dict[str, ModelPrice]) -> ModelPrice | None:
    """Exact match first, then the longest table key that prefixes the model name
    (so dated snapshots like ``gpt-4.1-mini-2025-04-14`` use ``gpt-4.1-mini``)."""
    if not model:
        return None
    name = normalize_model(model)
    table = {normalize_model(k): v for k, v in prices.items()}
    if name in table:
        return table[name]
    candidates = [k for k in table if name.startswith(k)]
    return table[max(candidates, key=len)] if candidates else None


def compute_cost(
    model: str | None,
    prompt_tokens: int,
    completion_tokens: int,
    prices: dict[str, ModelPrice],
) -> Cost:
    if prompt_tokens < 0 or completion_tokens < 0:
        raise ValueError("token counts cannot be negative")
    price = find_price(model, prices)
    if price is None:
        return Cost(Decimal(0), priced=False)
    usd = (
        Decimal(prompt_tokens) * price.input + Decimal(completion_tokens) * price.output
    ) / MILLION
    return Cost(usd.quantize(USD_QUANTUM, rounding=ROUND_HALF_UP), priced=True)


def price_table(settings: "Settings | None" = None) -> dict[str, ModelPrice]:
    """The price table from the LLM config file, with MODEL_PRICE_OVERRIDES applied."""
    from app.core.config import get_settings
    from app.llm.router import load_llm_config

    return load_llm_config(settings or get_settings()).prices
