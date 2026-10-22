"""HabitAgent 主入口 seam：S2 文档字段抽取的冷启动 → 命中，以及脚本里的模型子调用计量。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；S2 场景与事实提供器、
Tool SDK 宿主、执行器、技能库、检查器都用真实实现。第一条请求走慢通道并归纳出技能，
第二条同类请求走快通道命中；技能脚本对每份文档调用一次 `sdk.llm()`，这类子调用经宿主
计量、计入该请求的单次成本（DESIGN 8.4）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import pytest

from habit_agent.agent import Request
from habit_agent.clarification import PrefilledResponder
from habit_agent.decision import Question
from habit_agent.executor import SkillExecutor
from habit_agent.llm import ChatMessage, LLMError, LLMResponse
from habit_agent.metering import Meter, TokenUsage
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.settings import AgentConfig
from habit_agent.tools_sdk import ToolHost
from habit_agent.trace import Trace
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import (
    AnswerSpec,
    DecisionStep,
    ScriptedDecisions,
    choice,
    noul,
)
from tests.support.fake_llm import DEFAULT_USAGE, Step, answer
from tests.support.fast_path_steps import match, verified
from tests.support.harness import AgentHarness
from tests.support.s1_skills import FORGE_USAGE, forge_reply
from tests.support.s2_scripts import (
    S2_SLOW_PATH_EXTRA_STEPS,
    documents_for,
    s2_cold_start_script,
)
from tests.support.s2_skills import S2_SKILL_NAME, extraction_steps, s2_skill

FIRST: dict[str, Any] = {
    "directory": "contracts",
    "doc_type": "合同",
    "fields": ["甲方", "金额", "日期"],
}
FIRST_REQUEST = Request(
    text="把contracts文件夹里所有合同的甲方、金额、日期整理成表",
    scenario="s2",
    truth=FIRST,
)
SECOND: dict[str, Any] = {
    "directory": "archive",
    "doc_type": "发票",
    "fields": ["编号", "金额"],
}
SECOND_REQUEST = Request(
    text="帮我从archive文件夹的发票里提取编号、金额，导出成表格",
    scenario="s2",
    truth=SECOND,
)
SKILL = S2_SKILL_NAME
FIRST_DOCS = len(documents_for(FIRST))  # contracts 里 6 份合同
SECOND_DOCS = len(documents_for(SECOND))  # archive 里 2 份发票
COLD_START: list[DecisionStep] = [{"D5": noul(0.9)}]
"""第一条请求只问 D5：技能库为空，快通道不接手，工坊也不问 D6。"""
_VALUE = re.compile(r'value "([^"]*)"')


def d3_answers(values: dict[str, Any], p: float = 0.95, **probs: float) -> DecisionStep:
    """D3：单选枚举选目标取值；多选枚举按候选值是否属于目标列表回答 Noul 的 yes / no。"""

    def step(state: Any, questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        answers: dict[str, AnswerSpec] = {}
        for question in questions:
            name = question.id.split(".")[1]
            prob = probs.get(name, p)
            if question.primitive == "noul":
                value = _VALUE.search(question.text)
                assert value is not None, question.text
                wanted = value.group(1) in values[name]
                answers[question.id] = noul(prob if wanted else 1 - prob)
            else:
                answers[question.id] = choice(str(values[name]), prob)
        return answers

    return step


def learned(
    harness_factory: HarnessFactory,
    llm_after: Sequence[Step],
    decisions_after: Sequence[DecisionStep],
    *,
    skill: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentHarness:
    """第一条 S2 请求冷启动并归纳出技能；之后的脚本按给出的顺序消耗。"""
    harness = harness_factory(
        [
            *s2_cold_start_script(FIRST),
            forge_reply(skill or s2_skill(FIRST)),
            *extraction_steps(FIRST_DOCS),  # 重放验证时每份文档一次模型子调用
            *llm_after,
        ],
        decisions=ScriptedDecisions([*COLD_START, *decisions_after]),
        with_s2=True,
        **kwargs,
    )
    first = harness.agent.handle(FIRST_REQUEST)
    assert first.path == "slow" and first.fast is None
    assert first.check is not None
    assert first.check.passed, first.check.reasons
    assert first.forge is not None and first.forge.outcome == "admitted"
    assert harness.library.skill_names() == [SKILL]
    harness.events.clear()
    return harness


def events(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


def sub_calls(trace: Trace) -> list[dict[str, Any]]:
    return [
        event for event in trace.events if event["type"] == "tool_call" and event["tool"] == "llm"
    ]


# ---------------------------------------------------------------- 冷启动 → 命中


def test_cold_start_then_hit_counts_the_model_sub_calls(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        extraction_steps(SECOND_DOCS),
        [match(SKILL), d3_answers(SECOND), verified()],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit" and result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    # 技能脚本对每份文档各调用一次模型：这些子调用计入本请求的单次成本
    assert result.fast is not None and result.fast.execution is not None
    assert result.fast.execution.output is not None
    assert result.fast.execution.output["documents"] == SECOND_DOCS
    assert result.cost.llm_calls == SECOND_DOCS
    assert result.cost.llm_tokens == TokenUsage(
        input_tokens=DEFAULT_USAGE.input_tokens * SECOND_DOCS,
        output_tokens=DEFAULT_USAGE.output_tokens * SECOND_DOCS,
        cached_tokens=0,
    )
    # 导出的是 archive 里的两份发票
    [artifact] = result.outcome.artifacts
    assert artifact["columns"] == ["编号", "金额"]
    assert artifact["rows"] == [["FP-2024-021", 98600.0], ["FP-2024-022", 54300.0]]


def test_sub_calls_are_traced_and_reported_in_the_metering(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        extraction_steps(SECOND_DOCS),
        [match(SKILL), d3_answers(SECOND), verified()],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    # 每次子调用都写在轨迹里：既是一次工具调用，也是一次大模型调用
    assert len(sub_calls(result.trace)) == SECOND_DOCS
    llm_calls = [event for event in result.trace.events if event["type"] == "llm_call"]
    assert len(llm_calls) == SECOND_DOCS
    assert all(event["model"] == "deepseek-flash" for event in llm_calls)
    [metrics] = events(harness, "metrics_updated")
    assert metrics["path"] == "fast_hit"
    assert metrics["cost"]["llm_calls"] == SECOND_DOCS
    assert metrics["cost"]["llm_tokens"]["input_tokens"] == (
        DEFAULT_USAGE.input_tokens * SECOND_DOCS
    )


def test_the_forge_replay_pays_for_the_sub_calls_too(harness_factory: HarnessFactory) -> None:
    """重放验证和快通道执行一样要跑技能脚本，子调用因此也出现在技能工坊的成本里。"""
    harness = harness_factory(
        [
            *s2_cold_start_script(FIRST),
            forge_reply(s2_skill(FIRST)),
            *extraction_steps(FIRST_DOCS),
        ],
        decisions=ScriptedDecisions(COLD_START),
        with_s2=True,
    )

    result = harness.agent.handle(FIRST_REQUEST)

    assert result.forge is not None and result.forge.outcome == "admitted"
    assert result.forge.cost.llm_calls == FIRST_DOCS + 1  # 归纳生成 1 次 + 重放时每份文档 1 次
    assert result.forge.cost.llm_tokens.input_tokens == (
        FORGE_USAGE.input_tokens + DEFAULT_USAGE.input_tokens * FIRST_DOCS
    )
    # 技能工坊的成本不进单次成本；单次成本只有慢通道自己的模型调用
    assert result.cost.llm_calls == FIRST_DOCS + S2_SLOW_PATH_EXTRA_STEPS


# ---------------------------------------------------------------- 参数填充


def test_multi_select_fields_are_asked_as_separate_noul_questions(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        extraction_steps(SECOND_DOCS),
        [match(SKILL), d3_answers(SECOND), verified()],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    enum_call = harness.decisions.calls[2]  # 0 = D5，1 = D1 + D2，2 = D3
    assert [q.id for q in enum_call.questions] == [
        "D3.doc_type",
        *[f"D3.fields.{index}" for index in range(5)],
    ]
    assert [q.primitive for q in enum_call.questions] == ["choice", *["noul"] * 5]
    assert [q.text for q in enum_call.questions if q.id.startswith("D3.fields.")] == [
        f'Does the user\'s request ask for the value "{field}" of the skill parameter "fields"?'
        for field in ("甲方", "乙方", "编号", "金额", "日期")
    ]
    assert enum_call.state == {"request": SECOND_REQUEST.text}
    assert result.fast is not None
    filled = {param.name: param for param in result.fast.params}
    assert filled["directory"].source == "rule" and filled["directory"].value == "archive"
    assert filled["doc_type"].source == "jev_choice" and filled["doc_type"].value == "发票"
    assert filled["fields"].source == "jev_choice" and filled["fields"].value == ["编号", "金额"]
    assert [
        {key: value for key, value in data.items() if key != "request_id"}
        for data in events(harness, "param_filled")
    ] == [
        {"skill": SKILL, "name": "directory", "value": "archive", "source": "rule", "prob": None},
        {"skill": SKILL, "name": "doc_type", "value": "发票", "source": "jev_choice", "prob": 0.95},
        {
            "skill": SKILL,
            "name": "fields",
            "value": ["编号", "金额"],
            "source": "jev_choice",
            "prob": 0.95,
        },
    ]


def test_fields_below_the_threshold_go_to_the_param_filler_model(
    harness_factory: HarnessFactory,
) -> None:
    """多选参数每个候选值的把握都不足时，整个参数交给生成模型（DESIGN 7）。"""
    harness = learned(
        harness_factory,
        [answer('{"fields": ["编号", "金额"]}'), *extraction_steps(SECOND_DOCS)],
        [match(SKILL), d3_answers(SECOND, fields=0.5), verified()],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit" and result.check is not None and result.check.passed
    assert result.fast is not None
    filled = {param.name: param for param in result.fast.params}
    assert filled["fields"].source == "llm" and filled["fields"].value == ["编号", "金额"]
    # 参数填充的模型调用也计入单次成本：1 次生成 + 每份文档 1 次子调用
    assert result.cost.llm_calls == SECOND_DOCS + 1


def test_a_partially_unsure_multi_select_goes_to_the_param_filler_model(
    harness_factory: HarnessFactory,
) -> None:
    """D3 对某个候选值没把握（yes 落在阈值和 1-阈值之间）时，整个参数交给模型。

    只采用"要"的那些会把没把握的字段静默漏掉（真实运行里出现过：编号 0.70 < 0.75，
    结果只提取了金额，结果确认随即失败）。
    """
    harness = learned(
        harness_factory,
        [answer('{"fields": ["编号", "金额"]}'), *extraction_steps(SECOND_DOCS)],
        [match(SKILL), partial_fields(SECOND), verified()],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit" and result.check is not None and result.check.passed
    assert result.fast is not None
    filled = {param.name: param for param in result.fast.params}
    assert filled["fields"].source == "llm" and filled["fields"].value == ["编号", "金额"]


def partial_fields(values: dict[str, Any]) -> DecisionStep:
    """fields：编号 给 0.70（没把握），金额 给 0.82（要），其余给 0.06（不要）。"""
    probs = {"编号": 0.70, "金额": 0.82, "甲方": 0.06, "乙方": 0.07, "日期": 0.05}

    def step(state: Any, questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        answers: dict[str, AnswerSpec] = {}
        for question in questions:
            name = question.id.split(".")[1]
            if question.primitive != "noul":
                answers[question.id] = choice(str(values[name]), 0.95)
                continue
            match = _VALUE.search(question.text)
            assert match is not None, question.text
            answers[question.id] = noul(probs.get(match.group(1), 0.5))
        return answers

    return step


def test_a_missing_field_asks_the_user_and_then_still_hits(
    harness_factory: HarnessFactory,
) -> None:
    """请求没提字段、D3 也没把握时反问一次，用回答补齐字段后照常命中。"""
    harness = learned(
        harness_factory,
        [
            answer('{"fields": null}'),
            answer('{"fields": ["编号", "金额"]}'),
            *extraction_steps(SECOND_DOCS),
        ],
        [match(SKILL), d3_answers(SECOND, fields=0.5), d3_answers(SECOND, fields=0.5), verified()],
    )
    request = Request(text="帮我从archive文件夹的发票里整理一份表", scenario="s2", truth=SECOND)

    result = harness.agent.handle(request, clarify=PrefilledResponder(["编号、金额"]))

    assert result.path == "fast_hit" and result.check is not None and result.check.passed
    [asked] = events(harness, "clarification_asked")
    assert asked["source"] == "fast_path" and asked["params"] == ["fields"]
    # 反问里把多选参数的可选值列出来（DESIGN 13.1）
    assert "可选：甲方、乙方、编号、金额、日期" in asked["question"]
    [answered] = events(harness, "clarification_answered")
    assert answered["answer"] == "编号、金额" and answered["superfluous"] is False
    assert result.cost.clarifications == 1
    assert harness.decisions.remaining == 0 and harness.llm.remaining == 0


# ---------------------------------------------------------------- 检查器与子调用失败


def test_a_wrong_value_from_the_slow_path_fails_the_checker_and_learns_nothing(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        s2_cold_start_script(FIRST, amount_factor=1.1),
        decisions=COLD_START,
        with_s2=True,
    )

    result = harness.agent.handle(FIRST_REQUEST)

    assert result.path == "slow"
    assert result.check is not None and not result.check.passed
    assert any("金额" in reason for reason in result.check.reasons), result.check.reasons
    assert result.forge is None
    assert harness.library.is_empty()
    assert harness.llm.remaining == 0


class FailingLLM:
    """模型子调用失败的替身：脚本应该收到工具错误。"""

    def complete(self, messages: Any, *, model: Any, tools: Any = ()) -> Any:
        raise LLMError("模型服务不可用")


class RecordingLLM:
    """记录每次子调用用的模型名和提示。"""

    def __init__(self) -> None:
        self.models: list[str] = []
        self.prompts: list[str] = []

    def complete(self, messages: Sequence[ChatMessage], *, model: Any, tools: Any = ()) -> Any:
        self.models.append(model.name)
        self.prompts.append(messages[-1].content or "")
        return LLMResponse(
            model=model.name,
            content="{}",
            tool_calls=(),
            reasoning_content=None,
            usage=TokenUsage(input_tokens=7, output_tokens=3, cached_tokens=0),
            latency_ms=5,
            finish_reason="stop",
        )


def test_a_failing_model_sub_call_is_reported_to_the_script(s2: S2Scenario) -> None:
    script = (
        "def run(params, sdk):\n"
        "    try:\n"
        "        sdk.llm(prompt='抽取字段')\n"
        "    except sdk.ToolCallError as exc:\n"
        "        return {'error': str(exc), 'summary': 'reported'}\n"
        "    return {'summary': 'unexpected success'}\n"
    )
    host = ToolHost(
        s2.tools(), meter=Meter(), llm=FailingLLM(), llm_model=AgentConfig().models.script
    )

    result = SkillExecutor(timeout_seconds=30).run(script, {}, host)

    assert result.ok and result.output is not None
    assert "模型子调用失败" in result.output["error"]


def test_a_model_sub_call_requires_a_model_config(s2: S2Scenario) -> None:
    with pytest.raises(ValueError, match="llm_model"):
        ToolHost(s2.tools(), meter=Meter(), llm=FailingLLM())


def test_the_sub_call_uses_the_configured_script_model_and_is_metered(s2: S2Scenario) -> None:
    llm = RecordingLLM()
    meter = Meter()
    host = ToolHost(s2.tools(), meter=meter, llm=llm, llm_model=AgentConfig().models.script)

    result = host.call("llm", {"prompt": "抽取字段"})

    assert result.ok and result.output == "{}"
    assert llm.models == ["deepseek-flash"] and llm.prompts == ["抽取字段"]
    cost = meter.snapshot(total_ms=0)
    assert cost.llm_calls == 1 and cost.llm_tokens.input_tokens == 7
    # 子调用经宿主执行，也计一次工具调用
    assert cost.tool_calls == 1


def test_the_llm_tool_is_only_registered_for_skill_scripts(s2: S2Scenario) -> None:
    """模型子调用只在技能脚本里可用：慢通道的宿主不注册它。"""
    host = ToolHost(s2.tools(), meter=Meter())

    assert [tool.name for tool in host.tools] == ["list_files", "read_file", "write_csv"]
