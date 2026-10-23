"""主入口 seam：每条请求和每次学习的费用（人民币），随 `metrics_updated` / `forge_finished` 的
cost 下发。只替换大模型、决策后端和时间；金额按 token 和单价表的字面量手算（DeepSeek 高峰价、
Jev 0.042 美元按 6.72 换算），请求内按 agent 模型（deepseek-flash）、学习按 forge 模型
（deepseek-v4-pro）计价。
"""

from __future__ import annotations

from typing import Any

import pytest

from habit_agent.event_schema import EventType, validate_event
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import ScriptedDecisions
from tests.support.fast_path_steps import enums, match, verified
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, s1_skill
from tests.test_fast_path import COLD_START, FIRST, FIRST_REQUEST, SECOND, SECOND_REQUEST
from tests.test_habit_agent import LATENCIES_MS, USAGES

FLASH = (2.0, 0.04, 8.0)
"""deepseek-flash：输入未命中缓存、命中缓存、输出（元 / 百万 token）。"""
PRO = (9.0, 0.30, 27.0)
JEV_CNY_PER_M = 0.042 * 6.72


def llm_cny(tokens: dict[str, int], prices: tuple[float, float, float]) -> float:
    uncached = tokens["input_tokens"] - tokens["cached_tokens"]
    return (
        uncached * prices[0]
        + tokens["cached_tokens"] * prices[1]
        + tokens["output_tokens"] * prices[2]
    ) / 1_000_000


def assert_cny(cost: dict[str, Any], prices: tuple[float, float, float]) -> None:
    cny = cost["cny"]
    assert cny["llm"] == pytest.approx(llm_cny(cost["llm_tokens"], prices))
    assert cny["jev"] == pytest.approx(cost["jev_input_tokens"] * JEV_CNY_PER_M / 1_000_000)
    assert cny["total"] == pytest.approx(cny["llm"] + cny["jev"])


def only(harness: Any, type_: EventType) -> dict[str, Any]:
    [data] = [event.data for event in harness.events if event.type == type_]
    validate_event(type_, data)
    return data


def test_slow_request_and_learning_carry_cny(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(FIRST, usages=USAGES, latencies_ms=LATENCIES_MS)
        + [forge_reply(s1_skill(FIRST))],
        decisions=ScriptedDecisions([*COLD_START]),
    )

    harness.agent.handle(FIRST_REQUEST)

    cost = only(harness, "metrics_updated")["cost"]
    # 12250 输入（其中 9344 命中缓存）、445 输出，全部按 deepseek-flash
    assert cost["cny"]["llm"] == pytest.approx((2906 * 2.0 + 9344 * 0.04 + 445 * 8.0) / 1e6)
    assert cost["cny"]["jev"] == 0
    assert_cny(cost, FLASH)

    learned = only(harness, "forge_finished")["cost"]
    assert learned["llm_tokens"]["input_tokens"] > 0 and learned["jev_input_tokens"] > 0
    assert_cny(learned, PRO)


def test_fast_hit_carries_cny_for_llm_and_jev(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(s1_skill(FIRST))],
        decisions=ScriptedDecisions([*COLD_START, match(S1_SKILL_NAME), enums(SECOND), verified()]),
    )
    harness.agent.handle(FIRST_REQUEST)
    harness.events.clear()

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit"
    cost = only(harness, "metrics_updated")["cost"]
    assert cost["llm_calls"] == 0 and cost["jev_calls"] > 0
    assert cost["cny"]["llm"] == 0
    assert cost["cny"]["jev"] > 0
    assert cost["cny"]["jev"] == pytest.approx(cost["jev_input_tokens"] * 0.042 * 6.72 / 1e6)
    assert_cny(cost, FLASH)
