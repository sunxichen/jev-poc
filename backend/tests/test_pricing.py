"""单价表与计价函数：人民币单价、Jev 的美元换算、按 token 拆成大模型与 Jev 两项。"""

from __future__ import annotations

import pytest

from habit_agent.metering import PerRequestCost, TokenUsage
from habit_agent.pricing import DEFAULT_PRICING, ModelPrice, default_pricing, format_cny
from habit_agent.settings import Settings


def test_deepseek_prices_are_peak_cny_per_million() -> None:
    assert DEFAULT_PRICING.models["deepseek-flash"] == ModelPrice(
        input_per_m=2.0, cached_input_per_m=0.04, output_per_m=8.0
    )
    assert DEFAULT_PRICING.models["deepseek-v4-pro"] == ModelPrice(
        input_per_m=9.0, cached_input_per_m=0.30, output_per_m=27.0
    )


def test_jev_is_converted_from_usd_with_default_rate() -> None:
    assert DEFAULT_PRICING.jev_input_usd_per_m == 0.042
    assert DEFAULT_PRICING.usd_cny_rate == 6.72
    assert DEFAULT_PRICING.jev_input_per_m == pytest.approx(0.28224)
    assert DEFAULT_PRICING.jev(1_000_000) == pytest.approx(0.28224)
    assert default_pricing(7.0).jev(1_000_000) == pytest.approx(0.294)


def test_rate_comes_from_settings_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).pricing().usd_cny_rate == 6.72  # pyright: ignore[reportCallIssue]
    monkeypatch.setenv("USD_CNY_RATE", "7.1")
    pricing = Settings(_env_file=None).pricing()  # pyright: ignore[reportCallIssue]
    assert pricing.usd_cny_rate == 7.1
    assert pricing.jev(1_000_000) == pytest.approx(0.042 * 7.1)
    assert "7.1" in pricing.source


def test_cost_splits_cached_input_and_jev() -> None:
    cost = PerRequestCost(
        llm_calls=3,
        llm_tokens=TokenUsage(input_tokens=1_000_000, output_tokens=100_000, cached_tokens=400_000),
        llm_ms=0,
        tool_calls=0,
        tool_ms=0,
        total_ms=0,
        jev_calls=2,
        jev_input_tokens=500_000,
    )

    flash = DEFAULT_PRICING.cost("deepseek-flash", cost)
    pro = DEFAULT_PRICING.cost("deepseek-v4-pro", cost)

    assert flash.llm == pytest.approx(0.6 * 2 + 0.4 * 0.04 + 0.1 * 8)
    assert pro.llm == pytest.approx(0.6 * 9 + 0.4 * 0.30 + 0.1 * 27)
    assert flash.jev == pro.jev == pytest.approx(0.5 * 0.28224)
    assert flash.to_dict() == {"llm": flash.llm, "jev": flash.jev, "total": flash.llm + flash.jev}


def test_unknown_model_with_tokens_is_an_error() -> None:
    with pytest.raises(KeyError):
        DEFAULT_PRICING.llm("gpt-x", TokenUsage(input_tokens=1))
    assert DEFAULT_PRICING.llm("gpt-x", TokenUsage()) == 0.0


@pytest.mark.parametrize(
    ("value", "text"),
    [(0, "¥0"), (0.0213, "¥0.0213"), (0.00028, "¥0.0003"), (0.000028, "¥0.000028"), (1.6, "¥1.60")],
)
def test_format_cny(value: float, text: str) -> None:
    assert format_cny(value) == text
