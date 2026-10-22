"""HabitAgent 主入口 seam：账本真实结果回填、shadow / off 模式、降级后端。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；技能库、执行器、
S1 场景与事实提供器、决策客户端、帧组装和 SQLite 账本都用真实实现。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.agent import Request
from habit_agent.decision import DecisionError, DecisionPoints, LedgerEntry, Question
from habit_agent.fast_path import NO_MATCH
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import (
    AnswerSpec,
    DecisionStep,
    ScriptedDecisions,
    choice,
    choice_probs,
    noul,
)
from tests.support.fake_llm import Step
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import FIXED_NOW, AgentHarness, build_harness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, narrow_script, s1_skill

FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
FIRST_REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=FIRST)
SECOND: dict[str, Any] = {**FIRST, "dept": "华南", "month": "2026-08"}
SECOND_REQUEST = Request(text="统计华南区8月的销售额，做成表格", scenario="s1", truth=SECOND)
SKILL = S1_SKILL_NAME
COLD_START: list[DecisionStep] = [{"D5": noul(0.9)}]
"""第一条请求只问 D5（技能库为空，不进快通道，也不问 D6）。"""
SKIP_FORGE: list[DecisionStep] = [{"D5": noul(0.9)}, {"D6": choice("discard", 0.9)}]
"""第二条请求回退后慢通道成功，技能工坊判为与已有技能重复，不再生成。"""


def learned(
    root: Path,
    llm_after: Sequence[Step],
    decisions_after: Sequence[DecisionStep],
    *,
    skill: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentHarness:
    """第一条请求冷启动并归纳出 S1 技能；之后的大模型和决策脚本按给出的顺序消耗。"""
    harness = build_harness(
        root,
        s1_cold_start_script(FIRST) + [forge_reply(skill or s1_skill(FIRST)), *llm_after],
        decisions=ScriptedDecisions([*COLD_START, *decisions_after]),
        **kwargs,
    )
    first = harness.agent.handle(FIRST_REQUEST)
    assert first.path == "slow" and first.fast is None
    assert harness.library.skill_names() == [SKILL]
    harness.events.clear()
    return harness


def entries_for(harness: AgentHarness, request_id: str) -> list[LedgerEntry]:
    return [entry for entry in harness.ledger.entries() if entry.request_id == request_id]


def decision_ids(harness: AgentHarness, request_id: str) -> set[str]:
    return {entry.decision_id for entry in entries_for(harness, request_id)}


def decision_events(harness: AgentHarness) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == "decision_made"]


# ---------------------------------------------------------------- 真实结果回填


def test_the_checker_verdict_is_backfilled_after_the_request(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(s1_cold_start_script(FIRST) + [forge_reply(s1_skill(FIRST))])

    result = harness.agent.handle(FIRST_REQUEST)

    assert result.check is not None and result.check.passed
    [entry] = harness.ledger.entries()
    assert entry.request_id == result.request_id
    assert entry.decision_id == "D5.trace.worth_distill"
    assert (entry.outcome, entry.outcome_reason) == ("pass", None)
    assert entry.outcome_ts == FIXED_NOW.isoformat()


def test_a_failed_request_backfills_the_checker_reasons(tmp_path: Path) -> None:
    """快通道 exec_error 回退 → 慢通道也判 fail，这条请求的账本行都回填 fail。"""
    harness = learned(
        tmp_path / "agent",
        [*s1_cold_start_script(SECOND, value_override=1.0)],
        [match(SKILL), enums(SECOND)],
        skill=s1_skill(FIRST, script=narrow_script("华东")),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_fallback" and result.fallback_reason == "exec_error"
    assert result.check is not None and not result.check.passed
    entries = entries_for(harness, result.request_id)
    assert {entry.decision_id for entry in entries} == {
        "D1.skill.match",
        "D2.skill.precondition",
        "D3.param.enum",
    }
    assert {entry.outcome for entry in entries} == {"fail"}
    assert all(entry.outcome_reason for entry in entries)
    assert all(entry.outcome_ts == FIXED_NOW.isoformat() for entry in entries)


def test_a_request_without_ground_truth_leaves_the_outcome_empty(tmp_path: Path) -> None:
    """没有真实参数就没有检查器结论：账本照常记录，但 outcome 保持为空。"""
    harness = learned(tmp_path / "agent", [], [match(SKILL), enums(SECOND), verified()])

    result = harness.agent.handle(Request(text=SECOND_REQUEST.text, scenario="s1"))

    assert result.check is None
    assert decision_ids(harness, result.request_id) == {
        "D1.skill.match",
        "D2.skill.precondition",
        "D3.param.enum",
        "D4.result.verify",
    }
    entries = entries_for(harness, result.request_id)
    assert all(entry.outcome is None and entry.outcome_ts is None for entry in entries)


# ---------------------------------------------------------------- shadow 与 off


def test_shadow_and_off_reach_the_same_flow_but_only_shadow_is_recorded(tmp_path: Path) -> None:
    """D1 为 shadow 时判定不通过也不影响流程；为 off 时连问都不问。"""
    shadow = learned(
        tmp_path / "shadow",
        [*s1_cold_start_script(SECOND)],
        [blocked_step(SKILL), *SKIP_FORGE],
        points=DecisionPoints.load().with_mode("D1", "shadow"),
    )
    off = learned(
        tmp_path / "off",
        [*s1_cold_start_script(SECOND)],
        list(SKIP_FORGE),
        points=DecisionPoints.load().with_mode("D1", "off"),
    )

    shadow_result = shadow.agent.handle(SECOND_REQUEST)
    off_result = off.agent.handle(SECOND_REQUEST)

    # 两条请求的流程和结果一致：都走慢通道、检查都通过、答案相同
    for result in (shadow_result, off_result):
        assert result.path == "slow"
        assert result.fallback_reason is None
        assert result.fast is not None and not result.fast.hit
        assert result.check is not None and result.check.passed
    assert shadow_result.outcome.answer == off_result.outcome.answer

    # shadow 记了账（判定不通过），但判定不影响流程
    [d1] = [
        e
        for e in entries_for(shadow, shadow_result.request_id)
        if e.decision_id == "D1.skill.match"
    ]
    assert (d1.mode, d1.passed, d1.picked) == ("shadow", False, NO_MATCH)
    assert {entry.mode for entry in entries_for(shadow, shadow_result.request_id)} == {
        "shadow",
        "active",
    }
    # off 不问 D1，也不问 D2（没有 D1 就选不出技能，问了也没用）
    assert decision_ids(off, off_result.request_id) == {
        "D5.trace.worth_distill",
        "D6.skill.dedup",
    }
    asked = [question.id for call in off.decisions.calls[-2:] for question in call.questions]
    assert asked == ["D5", "D6"]
    assert shadow.decisions.remaining == 0 and off.decisions.remaining == 0


def test_shadow_d1_that_would_have_matched_still_goes_to_the_slow_path(tmp_path: Path) -> None:
    """判定通过也不接管：shadow 只记录。"""
    harness = learned(
        tmp_path / "agent",
        [*s1_cold_start_script(SECOND)],
        [match(SKILL), *SKIP_FORGE],
        points=DecisionPoints.load().with_mode("D1", "shadow"),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "slow"
    [d1] = [e for e in entries_for(harness, result.request_id) if e.decision_id == "D1.skill.match"]
    assert (d1.mode, d1.passed, d1.picked) == ("shadow", True, SKILL)
    assert result.fast is not None and result.fast.detail is not None
    assert "D1 不是 active" in result.fast.detail


def test_off_d2_is_not_asked_while_d1_still_selects_the_skill(tmp_path: Path) -> None:
    """D2 为 off 时 D1 照常提问，但账本里没有前置条件的判定，快通道照常命中。"""
    harness = learned(
        tmp_path / "agent",
        [],
        [match(SKILL), enums(SECOND), verified()],
        points=DecisionPoints.load().with_mode("D2", "off"),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit"
    assert result.check is not None and result.check.passed
    assert decision_ids(harness, result.request_id) == {
        "D1.skill.match",
        "D3.param.enum",
        "D4.result.verify",
    }


# ---------------------------------------------------------------- 降级后端


def unavailable(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
    raise DecisionError("TypeSafe 调用失败：连接超时")


def blocked_step(skill: str, p: float = 0.55) -> DecisionStep:
    """D1 选"以上都不匹配"但把握不足（0.55 < 0.8 阈值），D2 全部通过。

    判定不通过，所以在 active 模式下会以 no_match 回退；shadow 模式下只记录。
    """

    def step(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        answers: dict[str, AnswerSpec] = {}
        for question in questions:
            if question.point == "D1":
                answers[question.id] = choice_probs({skill: round(1 - p, 2), NO_MATCH: p})
            else:
                answers[question.id] = noul(0.95)
        return answers

    return step


def test_unavailable_primary_backend_switches_to_the_fallback(
    harness_factory: HarnessFactory,
) -> None:
    primary = ScriptedDecisions([unavailable])
    fallback = ScriptedDecisions(
        [{"D5": noul(0.9)}], name="llm_judge", model_version="deepseek-flash"
    )
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(s1_skill(FIRST))],
        decisions=primary,
        fallback=fallback,
    )

    result = harness.agent.handle(FIRST_REQUEST)

    assert result.check is not None and result.check.passed
    [entry] = harness.ledger.entries()
    assert entry.backend == "llm_judge"
    assert entry.model_version == "deepseek-flash"
    assert entry.degraded is True
    assert entry.passed  # 降级后端给 0.9，D5 阈值 0.6
    assert len(primary.calls) == 1 and len(fallback.calls) == 1
    [event] = decision_events(harness)
    assert (event["degraded"], event["backend"]) == (True, "llm_judge")
    # 降级不改变流程：轨迹照常归纳入库
    assert harness.library.skill_names() == [SKILL]


def test_both_backends_unavailable_keeps_the_flow_without_a_ledger_row(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(s1_skill(FIRST))],
        decisions=ScriptedDecisions([unavailable]),
        fallback=ScriptedDecisions([unavailable], name="llm_judge"),
    )

    result = harness.agent.handle(FIRST_REQUEST)

    assert result.check is not None and result.check.passed
    assert result.forge is not None and result.forge.outcome == "admitted"
    assert harness.library.skill_names() == [SKILL]
    assert harness.ledger.entries() == []  # 两个后端都没答，这次调用不写账本
    steps = [event.data for event in harness.events if event.type == "forge_step"]
    assert steps[0]["stage"] == "decide"
    assert steps[0]["ok"] is False
    assert "决策后端不可用" in steps[0]["errors"][0]


def test_the_fallback_answers_every_question_of_one_call(tmp_path: Path) -> None:
    """快通道一次问 D1 + 全部 D2，降级后端也要答全；之后工坊的 D5/D6 同样降级作答。"""
    harness = learned(
        tmp_path / "agent",
        [*s1_cold_start_script(SECOND)],
        [unavailable, unavailable, unavailable],
        fallback=ScriptedDecisions(
            [blocked_step(SKILL), {"D5": noul(0.9)}, {"D6": choice("discard", 0.9)}],
            name="llm_judge",
            model_version="deepseek-flash",
        ),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_fallback" and result.fallback_reason == "no_match"
    entries = entries_for(harness, result.request_id)
    assert {entry.decision_id for entry in entries} == {
        "D1.skill.match",
        "D2.skill.precondition",
        "D5.trace.worth_distill",
        "D6.skill.dedup",
    }
    assert {entry.backend for entry in entries} == {"llm_judge"}
    assert all(entry.degraded for entry in entries)
    assert len([e for e in entries if e.decision_id == "D2.skill.precondition"]) == 4
    assert {e.outcome for e in entries} == {"pass"}
