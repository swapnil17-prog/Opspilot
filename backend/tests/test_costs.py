"""Cost math: per-model prices, rounding, unknown models, overrides."""

from decimal import Decimal

import pytest

from app.core.config import Settings
from app.observability.costs import (
    ModelPrice,
    compute_cost,
    find_price,
    price_table,
)

PRICES = {
    "gpt-4.1-mini": ModelPrice(input=Decimal("0.40"), output=Decimal("1.60")),
    "gpt-4.1": ModelPrice(input=Decimal("2.00"), output=Decimal("8.00")),
    "llama-3.3-70b-versatile": ModelPrice(input=Decimal("0.59"), output=Decimal("0.79")),
}


@pytest.mark.parametrize(
    ("model", "prompt", "completion", "expected"),
    [
        # 1M in + 1M out = input price + output price
        ("gpt-4.1-mini", 1_000_000, 1_000_000, Decimal("2.00000000")),
        # 1,234 in * 0.59/1M + 567 out * 0.79/1M = 0.00072806 + 0.00044793
        ("llama-3.3-70b-versatile", 1_234, 567, Decimal("0.00117599")),
        ("gpt-4.1", 0, 0, Decimal("0")),
        # 1 token of gpt-4.1-mini input = 0.0000004, exactly representable at 8 dp
        ("gpt-4.1-mini", 1, 0, Decimal("0.00000040")),
    ],
)
def test_compute_cost(model: str, prompt: int, completion: int, expected: Decimal) -> None:
    cost = compute_cost(model, prompt, completion, PRICES)
    assert cost.priced is True
    assert cost.usd == expected


def test_cost_is_exact_decimal_not_float() -> None:
    # Summing many small float costs drifts; Decimal sums stay exact.
    one = compute_cost("gpt-4.1-mini", 3, 7, PRICES).usd  # 0.0000012 + 0.0000112
    assert one == Decimal("0.00001240")
    assert sum([one] * 1000, Decimal(0)) == Decimal("0.01240000")


def test_rounding_is_half_up_to_8_places() -> None:
    prices = {"m": ModelPrice(input=Decimal("0.005"), output=Decimal(0))}
    # 1 token * 0.005 / 1M = 0.000000005 → rounds half-up to 0.00000001
    assert compute_cost("m", 1, 0, prices).usd == Decimal("0.00000001")


def test_unknown_model_costs_zero_and_is_flagged() -> None:
    cost = compute_cost("mystery-model", 1000, 1000, PRICES)
    assert cost.usd == 0 and cost.priced is False
    assert compute_cost(None, 10, 10, PRICES).priced is False


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("gpt-4.1-mini", "gpt-4.1-mini"),
        ("GPT-4.1-MINI", "gpt-4.1-mini"),
        ("gpt-4.1-mini-2025-04-14", "gpt-4.1-mini"),  # dated snapshot → longest prefix
        ("gpt-4.1-2025-04-14", "gpt-4.1"),  # must not pick gpt-4.1-mini
        ("models/llama-3.3-70b-versatile", "llama-3.3-70b-versatile"),
    ],
)
def test_find_price_matching(name: str, expected: str) -> None:
    assert find_price(name, PRICES) == PRICES[expected]


def test_negative_tokens_rejected() -> None:
    with pytest.raises(ValueError):
        compute_cost("gpt-4.1", -1, 0, PRICES)


def test_overrides_from_settings_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "MODEL_PRICE_OVERRIDES",
        '{"gpt-4.1-mini": {"input": "0.10", "output": "0.20"},'
        ' "my-model": {"input": "1", "output": "1"}}',
    )
    table = price_table(Settings())
    assert table["gpt-4.1-mini"].input == Decimal("0.10")
    assert table["my-model"].output == Decimal("1")
    assert table["gpt-4.1"] == price_table(Settings(model_price_overrides={}))["gpt-4.1"]


def test_every_routable_model_has_a_price() -> None:
    """Prices come from the config file; every model the router can pick must be priced."""
    from app.llm.router import load_llm_config

    config = load_llm_config(Settings(model_price_overrides={}))
    for specs in config.roles.values():
        for spec in specs:
            assert find_price(spec.model, config.prices) is not None, spec
