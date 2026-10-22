"""HabitAgent 主入口 seam：快通道命中、六种回退原因、参数填充来源、停用规则。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；技能库、执行器、
S1 场景与事实提供器、决策客户端、帧组装和账本都用真实实现。第一条请求先冷启动归纳出
S1 技能，之后的请求才进入快通道。
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from habit_agent.agent import Request, RequestResult
from habit_agent.decision import Question
from habit_agent.fast_path import NO_MATCH, NOT_STATED
from habit_agent.library import SkillLibrary
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import (
    AnswerSpec,
    DecisionStep,
    ScriptedDecisions,
    choice,
    noul,
)
from tests.support.fake_llm import Step, answer
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import FIXED_NOW, AgentHarness
from tests.support.s1_scripts import S1_COLD_START_STEPS, s1_cold_start_script
from tests.support.s1_skills import (
    S1_PARAMS_SCHEMA,
    S1_SKILL_NAME,
    forge_reply,
    narrow_script,
    s1_skill,
)
from tests.test_s1_scenario import DEPARTMENTS_FACT, METRIC_FACT

FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
FIRST_REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=FIRST)
SECOND: dict[str, Any] = {
    "dept": "华南",
    "month": "2026-08",
    "metric": "订单数",
    "output_format": "图表",
}
SECOND_REQUEST = Request(text="请把华南部门8月的订单数整理成图表", scenario="s1", truth=SECOND)
SECOND_FACTS = [
    "Data exists for the requested month 2026-08 (the database covers 2026-01 to 2026-09).",
    "The request mentions exactly one department: 华南.",
    METRIC_FACT,
    DEPARTMENTS_FACT,
]
SKILL = S1_SKILL_NAME
COLD_START: list[DecisionStep] = [{"D5": noul(0.9)}]
"""第一条请求只问 D5（技能库为空，不进快通道，也不问 D6）。"""
SKIP_FORGE: list[DecisionStep] = [{"D5": noul(0.9)}, {"D6": choice("discard", 0.9)}]
"""回退后慢通道成功，技能工坊判为与已有技能重复，不再生成。"""
REPAIRS = ("exec_error", "verify_failed")
"""这两种回退之后，慢通道成功会触发修复（不问 D5 / D6）。"""
NO_RETRY = AgentConfig(forge_max_retries=0)
FAILED_REPAIR = forge_reply("{}")
"""修复时技能工坊给出无效回复：配合 NO_RETRY，棘轮保持当前版本。"""


def learned(
    harness_factory: HarnessFactory,
    llm_after: Sequence[Step],
    decisions_after: Sequence[DecisionStep],
    *,
    skill: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentHarness:
    """第一条请求冷启动并归纳出 S1 技能；之后的大模型和决策脚本按给出的顺序消耗。"""
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(skill or s1_skill(FIRST)), *llm_after],
        decisions=ScriptedDecisions([*COLD_START, *decisions_after]),
        **kwargs,
    )
    first = harness.agent.handle(FIRST_REQUEST)
    assert first.path == "slow" and first.fast is None
    assert harness.library.skill_names() == [SKILL]
    harness.events.clear()
    return harness


def git_log(root: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "-C", str(root), "log", "--format=%s"], check=True, capture_output=True, text=True
    )
    return completed.stdout.splitlines()


def events(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


# ---------------------------------------------------------------- 命中


def test_same_kind_of_request_hits_the_fast_path(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(SKILL), enums(SECOND), verified()])

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit"
    assert result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert result.forge is None
    assert harness.llm.remaining == 0  # 参数全部由规则和 D3 填好，没有调用任何大模型
    assert harness.decisions.remaining == 0
    assert [artifact["kind"] for artifact in result.outcome.artifacts] == ["chart"]
    cost = result.cost
    assert (cost.llm_calls, cost.jev_calls, cost.jev_input_tokens) == (0, 3, 900)
    assert cost.jev_ms == 750  # 三次 Fake 决策调用，每次 250 ms
    assert result.fast is not None and result.fast.hit
    assert (result.fast.skill, result.fast.skill_version) == (SKILL, 1)


def test_per_request_switches_turn_off_what_the_config_turns_on(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(harness_factory, s1_cold_start_script(SECOND), [])

    result = harness.agent.handle(SECOND_REQUEST, fast_path=False, forge=False)

    assert result.path == "slow" and result.fast is None
    assert result.check is not None and result.check.passed
    assert result.forge is None
    assert len(harness.decisions.calls) == 1  # 只有第一条请求的 D5：快通道和技能工坊都没问
    assert "forge_started" not in harness.event_types()


def test_per_request_switches_turn_on_what_the_config_turns_off(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(s1_skill(FIRST))],
        decisions=ScriptedDecisions([*COLD_START, match(SKILL), enums(SECOND), verified()]),
        config=AgentConfig(fast_path_enabled=False, forge_enabled=False),
    )

    first = harness.agent.handle(FIRST_REQUEST, forge=True)
    second = harness.agent.handle(SECOND_REQUEST, fast_path=True)

    assert first.forge is not None and first.forge.outcome == "admitted"
    assert second.path == "fast_hit"
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


def test_one_jev_call_asks_d1_and_every_precondition(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(SKILL), enums(SECOND), verified()])

    harness.agent.handle(SECOND_REQUEST)

    match_call, enum_call, verify_call = harness.decisions.calls[1:]
    assert [q.id for q in match_call.questions] == ["D1"] + [f"D2.{SKILL}.{i}" for i in range(4)]
    d1 = match_call.questions[0]
    assert d1.primitive == "choice"
    assert list(d1.options or {}) == [SKILL, NO_MATCH]
    assert d1.options is not None
    option = d1.options[SKILL] or ""
    assert s1_skill(FIRST)["when_to_use"] in option and s1_skill(FIRST)["not_for"] in option
    assert [q.text for q in match_call.questions[1:]] == s1_skill(FIRST)["preconditions"]
    assert match_call.state == {
        "request": SECOND_REQUEST.text,
        "parsed": {"months": "2026-08"},
        "facts": SECOND_FACTS,
    }
    # month 由规则填好，只问三个枚举参数；D3 的状态只有请求原文
    assert [q.id for q in enum_call.questions] == ["D3.dept", "D3.metric", "D3.output_format"]
    assert enum_call.state == {"request": SECOND_REQUEST.text}
    assert list(enum_call.questions[0].options or {}) == [
        *S1_PARAMS_SCHEMA["properties"]["dept"]["enum"],
        NOT_STATED,
    ]
    [d4] = verify_call.questions
    assert d4.primitive == "noul"
    assert verify_call.state["skill"] == SKILL
    assert verify_call.state["request"] == SECOND_REQUEST.text
    assert "华南" in verify_call.state["summary"] and "2026-08" in verify_call.state["summary"]


def test_fill_sources_are_recorded_and_emitted(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(SKILL), enums(SECOND, p=0.93), verified()])

    result = harness.agent.handle(SECOND_REQUEST)

    expected = [
        {"name": "month", "value": "2026-08", "source": "rule", "prob": None},
        {"name": "dept", "value": "华南", "source": "jev_choice", "prob": 0.93},
        {"name": "metric", "value": "订单数", "source": "jev_choice", "prob": 0.93},
        {"name": "output_format", "value": "图表", "source": "jev_choice", "prob": 0.93},
    ]
    assert result.fast is not None
    assert [param.to_dict() for param in result.fast.params] == expected
    assert [
        {k: v for k, v in data.items() if k not in ("request_id", "skill")}
        for data in events(harness, "param_filled")
    ] == expected
    assert {data["skill"] for data in events(harness, "param_filled")} == {SKILL}


def test_open_and_unsure_params_go_to_the_param_filler_model(
    harness_factory: HarnessFactory,
) -> None:
    schema = json.loads(json.dumps(S1_PARAMS_SCHEMA))
    schema["properties"]["title"] = {
        "type": "string",
        "description": "报表标题",
        "x-fill-by": "llm",
    }
    harness = learned(
        harness_factory,
        [answer('{"dept": "华南", "title": "华南 8 月订单数"}')],
        [match(SKILL), enums(SECOND, dept=0.5), verified()],
        skill=s1_skill(FIRST, params_schema=schema),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit"
    assert result.check is not None and result.check.passed
    assert result.fast is not None
    sources = {param.name: (param.source, param.value) for param in result.fast.params}
    assert sources == {
        "month": ("rule", "2026-08"),
        "metric": ("jev_choice", "订单数"),
        "output_format": ("jev_choice", "图表"),
        "dept": ("llm", "华南"),
        "title": ("llm", "华南 8 月订单数"),
    }
    filler = harness.llm.requests[-1]
    assert filler.model.name == "deepseek-flash" and filler.tools == []
    prompt = filler.messages[-1].content or ""
    assert SECOND_REQUEST.text in prompt
    assert '"dept"' in prompt and '"title"' in prompt and '"month"' not in prompt
    assert "x-fill-by" not in prompt
    assert result.cost.llm_calls == 1


def test_a_hit_updates_the_skill_stats_and_commits(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(SKILL), enums(SECOND), verified()])

    result = harness.agent.handle(SECOND_REQUEST)

    meta = harness.library.meta(SKILL)
    assert meta["status"] == "active"
    assert meta["stats"] == {
        "matched": 1,
        "succeeded": 1,
        "exec_error": 0,
        "verify_failed": 0,
        "last_used": FIXED_NOW.isoformat(),
        "recent": ["succeeded"],
    }
    assert meta["utility"] == pytest.approx(2 / 3, abs=1e-4)
    assert git_log(harness.library.root)[0] == f"usage {SKILL}: succeeded"
    metrics = events(harness, "metrics_updated")[-1]
    assert (metrics["path"], metrics["fallback_reason"]) == ("fast_hit", None)
    assert metrics["skill_usage"]["stats"]["succeeded"] == 1
    assert result.fast is not None and result.fast.usage is not None


def test_fast_path_events_and_trace(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(SKILL), enums(SECOND), verified()])

    result = harness.agent.handle(SECOND_REQUEST)

    assert harness.event_types() == [
        "request_received",
        *["decision_made"] * 5,  # D1 + 4 个 D2
        "param_filled",  # month（规则）
        *["decision_made"] * 3,  # D3
        *["param_filled"] * 3,
        "script_started",
        "script_finished",
        "decision_made",  # D4
        "metrics_updated",
    ]
    started, finished = events(harness, "script_started")[0], events(harness, "script_finished")[0]
    assert started["params"] == {**SECOND}
    assert (finished["ok"], finished["error"], finished["tool_calls"]) == (True, None, 2)
    trace = result.trace
    assert [event["type"] for event in trace.events] == [
        "request",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "final",
    ]
    assert [e["tool"] for e in trace.events if e["type"] == "tool_call"] == [
        "query_sql",
        "make_chart",
    ]
    assert trace.events[-1]["checker"] == "pass"
    assert harness.traces.load(trace.trace_id) == trace
    entries = harness.ledger.entries()
    fast_entries = [e for e in entries if e.request_id == result.request_id]
    assert {e.trace_id for e in fast_entries} == {trace.trace_id}
    assert [e.decision_id for e in fast_entries] == [
        "D1.skill.match",
        *["D2.skill.precondition"] * 4,
        *["D3.param.enum"] * 3,
        "D4.result.verify",
    ]


# ---------------------------------------------------------------- 回退


FALLBACK_CASES: dict[
    str, tuple[list[DecisionStep], list[Step], dict[str, Any] | None, dict[str, int]]
] = {
    # 回退原因: (快通道的决策步骤, 快通道的大模型步骤, 技能覆盖, 期望的技能统计)
    "no_match": ([no_match()], [], None, {"matched": 0}),
    "low_confidence": ([match(SKILL, 0.6)], [], None, {"matched": 0}),
    "precondition_failed": ([match(SKILL, failing={0: 0.2})], [], None, {"matched": 0}),
    "param_invalid": (
        [match(SKILL), enums(SECOND, dept=0.4)],
        [answer('{"dept": "华南区"}')],
        None,
        {"matched": 1},
    ),
    "exec_error": (
        [match(SKILL), enums(SECOND)],
        [],
        {"script": narrow_script("华东")},
        {"matched": 1, "exec_error": 1},
    ),
    "verify_failed": (
        [match(SKILL), enums(SECOND), verified(0.3)],
        [],
        None,
        {"matched": 1, "verify_failed": 1},
    ),
}


@pytest.mark.parametrize("reason", list(FALLBACK_CASES))
def test_fallback_reason_and_slow_path_from_scratch(
    harness_factory: HarnessFactory, reason: str
) -> None:
    fast_decisions, fast_llm, overrides, stats = FALLBACK_CASES[reason]
    repairs = reason in REPAIRS
    harness = learned(
        harness_factory,
        [*fast_llm, *s1_cold_start_script(SECOND), *([FAILED_REPAIR] if repairs else [])],
        [*fast_decisions, *([] if repairs else SKIP_FORGE)],
        skill=s1_skill(FIRST, **(overrides or {})),
        config=NO_RETRY,
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_fallback"
    assert result.fallback_reason == reason
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    [fallback] = events(harness, "fallback")
    assert fallback["reason"] == reason and fallback["detail"]
    # 慢通道从头执行：新的轨迹、新的对话、新的宿主（快通道的产物不会混进结果）
    assert result.fast is not None
    assert result.trace.trace_id != result.fast.trace_id
    assert [e["type"] for e in result.trace.events].count("llm_call") == S1_COLD_START_STEPS
    slow_first = harness.llm.requests[-S1_COLD_START_STEPS - (1 if repairs else 0)]
    assert [m.role for m in slow_first.messages] == ["system", "user"]
    assert [artifact["kind"] for artifact in result.outcome.artifacts] == ["chart"]
    fast_trace = harness.traces.load(result.fast.trace_id)
    assert fast_trace.events[-1]["content"]["fallback_reason"] == reason
    assert result.forge is not None
    expected = ("repair", "rejected") if repairs else ("distill", "discarded")
    assert (result.forge.operation, result.forge.outcome) == expected
    full = {"matched": 0, "succeeded": 0, "exec_error": 0, "verify_failed": 0, **stats}
    meta_stats = harness.library.meta(SKILL)["stats"]
    assert {key: meta_stats[key] for key in full} == full
    assert events(harness, "metrics_updated")[-1]["fallback_reason"] == reason


def test_exec_error_detail_carries_the_exception(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), FAILED_REPAIR],
        [match(SKILL), enums(SECOND)],
        skill=s1_skill(FIRST, script=narrow_script("华东")),
        config=NO_RETRY,
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.fast is not None and result.fast.execution is not None
    assert result.fast.execution.error is not None
    assert result.fast.execution.error.type == "KeyError"
    assert result.fast.detail is not None and "华南" in result.fast.detail
    finished = events(harness, "script_finished")[0]
    assert finished["ok"] is False and finished["error"]["kind"] == "exception"
    assert "decision_made" in harness.event_types()[: harness.event_types().index("fallback")]


def test_month_without_data_fails_the_precondition(harness_factory: HarnessFactory) -> None:
    def data_aware(
        state: Mapping[str, Any], questions: Sequence[Question]
    ) -> dict[str, AnswerSpec]:
        """D2 的数据前置条件只看事实提供器写进状态的结论。"""
        answers = match(SKILL)(state, questions)
        no_data = any(fact.startswith("No data exists") for fact in state["facts"])
        answers[f"D2.{SKILL}.3"] = noul(0.05 if no_data else 0.95)
        return answers

    request = Request(text="统计华南区11月的销售额，做成表格", scenario="s1")
    harness = learned(harness_factory, [answer("华南区 2026 年 11 月还没有数据。")], [data_aware])

    result = harness.agent.handle(request)

    assert result.path == "fast_fallback"
    assert result.fallback_reason == "precondition_failed"
    state = harness.decisions.calls[1].state
    assert state["facts"] == [
        "No data exists for the requested month 2026-11: it is later than the latest month "
        "with data (2026-09).",
        "The request mentions exactly one department: 华南.",
        METRIC_FACT,
        DEPARTMENTS_FACT,
    ]
    assert state["parsed"] == {"months": "2026-11"}
    assert result.fast is not None and result.fast.detail is not None
    assert "does data exist for the requested month" in result.fast.detail
    d2 = harness.ledger.entries(decision_id="D2.skill.precondition")
    assert [entry.passed for entry in d2] == [True, True, True, False]
    assert result.outcome.answer == "华南区 2026 年 11 月还没有数据。"
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


# ---------------------------------------------------------------- 停用规则与上限


def test_skill_is_disabled_after_too_many_recent_failures(
    harness_factory: HarnessFactory,
) -> None:
    failing = [match(SKILL), enums(SECOND), verified(0.2)]
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), FAILED_REPAIR] * 4 + s1_cold_start_script(SECOND),
        failing * 4 + [{"D5": noul(0.2)}],
        config=NO_RETRY,
    )

    statuses = []
    for _ in range(4):
        result = harness.agent.handle(SECOND_REQUEST)
        assert result.fallback_reason == "verify_failed"
        statuses.append(harness.library.status(SKILL))
    assert statuses == ["active", "active", "active", "disabled"]
    disabled = events(harness, "fallback")[-1]
    assert (disabled["skill_status"], disabled["skill_disabled"]) == ("disabled", True)
    meta = harness.library.meta(SKILL)
    assert meta["stats"]["recent"] == ["verify_failed"] * 4
    # 停用之后，这次请求的修复没有通过验证，技能保持停用
    assert git_log(harness.library.root)[:2] == [
        f"keep {SKILL} v1 (repair from {result.trace.trace_id} failed verification)",
        f"disable {SKILL} (4/10 recent runs failed)",
    ]
    changelog = (harness.library.root / SKILL / "CHANGELOG.md").read_text("utf-8")
    assert "停用" in changelog

    calls_before = len(harness.decisions.calls)
    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "slow" and result.fast is None
    assert harness.library.active_skills() == []
    asked = [q.id for call in harness.decisions.calls[calls_before:] for q in call.questions]
    assert asked == ["D5"]  # 停用的技能不再参与 D1
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


def test_successes_keep_the_failure_rate_under_the_rule(harness_factory: HarnessFactory) -> None:
    fail = [match(SKILL), enums(SECOND), verified(0.2)]
    hit = [match(SKILL), enums(SECOND), verified()]
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), FAILED_REPAIR] * 3,
        fail * 3 + hit,
        config=NO_RETRY,
    )

    for _ in range(4):
        harness.agent.handle(SECOND_REQUEST)

    meta = harness.library.meta(SKILL)
    assert meta["status"] == "active"  # 3/10 失败不超过 30%
    assert meta["stats"]["recent"] == ["verify_failed"] * 3 + ["succeeded"]


def test_admitted_skills_beyond_the_active_limit_are_candidates(
    harness_factory: HarnessFactory, tmp_path: Path
) -> None:
    other = {**SECOND, "dept": "华北"}
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(other), forge_reply(s1_skill(other, name="other_report"))],
        [no_match(), {"D5": noul(0.9)}, {"D6": choice("new", 0.9)}, no_match()],
        library=SkillLibrary(tmp_path / "capped", max_active=1),
    )
    other_request = Request(text="请把华北部门8月的订单数整理成图表", scenario="s1", truth=other)

    result: RequestResult = harness.agent.handle(other_request)

    assert result.forge is not None and result.forge.skill is not None
    assert result.forge.skill.status == "candidate"
    assert harness.library.status("other_report") == "candidate"
    assert events(harness, "skill_admitted")[0]["status"] == "candidate"
    assert harness.library.active_names() == [SKILL]

    harness.llm.steps += s1_cold_start_script(SECOND)
    harness.decisions.steps += [{"D5": noul(0.2)}]
    harness.agent.handle(SECOND_REQUEST)
    d1 = harness.decisions.calls[-2].questions[0]
    assert list(d1.options or {}) == [SKILL, NO_MATCH]
