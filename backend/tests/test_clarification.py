"""HabitAgent 主入口 seam：反问（DESIGN 7.2、16，ADR-0010）。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；技能库、执行器、
S1 场景与事实提供器、技能脚本执行器、决策客户端和账本都用真实实现。反问回答方用真实的
两个适配器：演示回答方（`PrefilledResponder`）和模拟用户（`SimulatedUser`）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from habit_agent.agent import Request
from habit_agent.clarification import (
    ASK_USER_TOOL,
    ClarificationError,
    ClarificationResponder,
    PrefilledResponder,
    SimulatedUser,
)
from habit_agent.fast_path import NOT_STATED
from habit_agent.metering import PerRequestCost
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, choice, noul
from tests.support.fake_llm import FakeClock, Step, answer, call_tool
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, s1_skill

TRUTH: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
SKILL = S1_SKILL_NAME
COMPLETE_REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=TRUTH)
MISSING_DEPT_REQUEST = Request(text="统计9月的销售额，做成表格", scenario="s1", truth=TRUTH)
COLD_START: list[DecisionStep] = [{"D5": noul(0.9)}]
"""第一条请求只问 D5（技能库为空，不进快通道，也不问 D6）。"""
SKIP_FORGE: list[DecisionStep] = [{"D5": noul(0.9)}, {"D6": choice("discard", 0.9)}]
"""回退后慢通道成功，技能工坊判为与已有技能重复，不再生成。"""


def learned(
    harness_factory: HarnessFactory,
    llm_after: Sequence[Step],
    decisions_after: Sequence[DecisionStep],
    **kwargs: Any,
) -> AgentHarness:
    """第一条请求冷启动并归纳出 S1 技能；之后的大模型和决策脚本按给出的顺序消耗。"""
    harness = harness_factory(
        s1_cold_start_script(TRUTH) + [forge_reply(s1_skill(TRUTH)), *llm_after],
        decisions=ScriptedDecisions([*COLD_START, *decisions_after]),
        **kwargs,
    )
    first = harness.agent.handle(COMPLETE_REQUEST)
    assert first.path == "slow" and first.fast is None
    assert harness.library.skill_names() == [SKILL]
    harness.events.clear()
    return harness


def events(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


@dataclass
class SlowTypist:
    """演示者打字要花时间：回答前把假时钟推进 `typing_ms`。`gives_up` 时打完字仍拿不到回答。"""

    inner: ClarificationResponder
    clock: FakeClock
    typing_ms: int
    gives_up: bool = False

    def answer(self, question: str) -> str:
        self.clock.advance_ms(self.typing_ms)
        if self.gives_up:
            raise ClarificationError("演示者取消了这次反问")
        return self.inner.answer(question)


def agent_ms(cost: dict[str, Any]) -> int:
    """假时钟只在模型、决策后端和工具调用时前进，agent 自己的耗时就是这三项之和。"""
    return int(cost["llm_ms"] + cost["jev_ms"] + cost["tool_ms"])


def filler_prompts(harness: AgentHarness) -> list[str]:
    """参数填充模型收到的用户消息（最后两次是反问前后的两次填充）。"""
    return [request.messages[-1].content or "" for request in harness.llm.requests[-2:]]


# ---------------------------------------------------------------- 快通道反问


def test_missing_department_asks_once_and_still_hits_the_fast_path(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), answer('{"dept": "华东"}')],
        [match(SKILL), enums(TRUTH, dept=0.4), enums(TRUTH, dept=0.4), verified()],
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=SimulatedUser(TRUTH))

    assert result.path == "fast_hit"
    assert result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    # 技能不变：D1 + D2 只问了一次，反问之后只重新填参数
    asked = [question.id for call in harness.decisions.calls for question in call.questions]
    assert asked.count("D1") == 1
    [question] = events(harness, "clarification_asked")
    assert question["source"] == "fast_path"
    assert question["skill"] == SKILL and question["params"] == ["dept"]
    assert "dept" in question["question"] and "华东" in question["question"]
    [answered] = events(harness, "clarification_answered")
    assert answered["answer"] == "华东" and answered["superfluous"] is False
    # 回答拼接到原请求后，D3、参数填充模型和 D4 看到的是补充后的文本
    assert "补充说明：华东" in harness.decisions.calls[3].state["request"]
    [d4] = harness.decisions.calls[4].questions
    assert d4.id == "D4"
    assert "补充说明：华东" in harness.decisions.calls[4].state["request"]
    before, after = filler_prompts(harness)
    assert before.split("## 待填参数")[0].endswith(f"{MISSING_DEPT_REQUEST.text}\n\n")
    assert MISSING_DEPT_REQUEST.text in after and "补充说明：华东" in after
    assert (result.cost.clarifications, result.cost.superfluous_clarifications) == (1, 0)
    metrics = events(harness, "metrics_updated")[-1]
    assert metrics["cost"]["clarifications"] == 1
    assert metrics["cost"]["superfluous_clarifications"] == 0
    assert result.fast is not None and result.fast.hit
    assert {param.name: param.value for param in result.fast.params} == TRUTH


def test_a_department_the_request_does_not_state_is_asked_for_instead_of_guessed(
    harness_factory: HarnessFactory,
) -> None:
    # 真实 Jev 对缺部门的请求在只有部门取值的选项里会以 0.85–0.91 猜"华东"；有了"没有说明"
    # 的选项，它以 1.00 选这一项，必填参数于是算缺失、走反问，也不交给参数填充模型去猜。
    harness = learned(
        harness_factory,
        [],
        [match(SKILL), enums(TRUTH, not_stated=("dept",)), enums(TRUTH), verified()],
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=SimulatedUser(TRUTH))

    assert result.path == "fast_hit"
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    d3 = {question.id: question for question in harness.decisions.calls[2].questions}
    assert d3["D3.dept"].options is not None and NOT_STATED in d3["D3.dept"].options
    [question] = events(harness, "clarification_asked")
    assert question["params"] == ["dept"]
    assert "补充说明：华东" in harness.decisions.calls[3].state["request"]
    assert result.fast is not None
    assert {param.name: param.value for param in result.fast.params} == TRUTH
    assert {param.name: param.source for param in result.fast.params}["dept"] == "jev_choice"


def test_configured_fallback_returns_param_missing_without_asking(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), *s1_cold_start_script(TRUTH)],
        [match(SKILL), enums(TRUTH, dept=0.4), *SKIP_FORGE],
        config=AgentConfig(on_missing_param="fallback"),
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=SimulatedUser(TRUTH))

    assert result.path == "fast_fallback"
    assert result.fallback_reason == "param_missing"
    assert result.fast is not None and "缺少必填参数：dept" in (result.fast.detail or "")
    assert events(harness, "clarification_asked") == []
    assert events(harness, "clarification_answered") == []
    assert (result.cost.clarifications, result.cost.superfluous_clarifications) == (0, 0)
    assert result.check is not None
    assert result.check.passed, result.check.reasons


def test_without_a_responder_a_missing_param_still_falls_back(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), *s1_cold_start_script(TRUTH)],
        [match(SKILL), enums(TRUTH, dept=0.4), *SKIP_FORGE],
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST)

    assert result.fallback_reason == "param_missing"
    assert events(harness, "clarification_asked") == []
    assert result.cost.clarifications == 0


def test_the_demo_responder_answers_from_the_prefilled_script(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), answer('{"dept": "华东"}')],
        [match(SKILL), enums(TRUTH, dept=0.4), enums(TRUTH, dept=0.4), verified()],
    )
    responder = PrefilledResponder(["华东"])

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=responder)

    assert result.path == "fast_hit"
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert len(responder.questions) == 1 and "dept" in responder.questions[0]
    assert responder.answers == []


def test_an_exhausted_demo_responder_falls_back(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), *s1_cold_start_script(TRUTH)],
        [match(SKILL), enums(TRUTH, dept=0.4), *SKIP_FORGE],
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=PrefilledResponder([]))

    assert result.fallback_reason == "param_missing"
    assert events(harness, "clarification_asked") != []
    assert events(harness, "clarification_answered") == []
    assert result.cost.clarifications == 0


def test_fast_path_cost_excludes_the_time_spent_waiting_for_the_answer(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), answer('{"dept": "华东"}')],
        [match(SKILL), enums(TRUTH, dept=0.4), enums(TRUTH, dept=0.4), verified()],
    )
    typist = SlowTypist(SimulatedUser(TRUTH), harness.clock, typing_ms=18_000)

    started = harness.clock()
    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=typist)
    wall_ms = round((harness.clock() - started) * 1000)

    assert result.path == "fast_hit"
    cost = events(harness, "metrics_updated")[-1]["cost"]
    assert cost["wait_ms"] == 18_000
    assert cost["total_ms"] == wall_ms - 18_000 == agent_ms(cost)
    assert (result.cost.wait_ms, result.cost.total_ms) == (18_000, wall_ms - 18_000)


def test_a_cancelled_fast_path_clarification_still_counts_as_waiting(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [answer('{"dept": null}'), *s1_cold_start_script(TRUTH)],
        [match(SKILL), enums(TRUTH, dept=0.4), *SKIP_FORGE],
    )
    typist = SlowTypist(SimulatedUser(TRUTH), harness.clock, typing_ms=7_000, gives_up=True)

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=typist)

    assert result.fallback_reason == "param_missing"
    cost = events(harness, "metrics_updated")[-1]["cost"]
    assert cost["wait_ms"] == 7_000
    assert cost["total_ms"] == agent_ms(cost)


# ---------------------------------------------------------------- 慢通道反问


def test_slow_path_cost_excludes_the_time_spent_waiting_for_the_answer(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        [
            call_tool(ASK_USER_TOOL, {"question": "请问是哪个部门？"}),
            *s1_cold_start_script(TRUTH),
        ],
        decisions=ScriptedDecisions([{"D5": noul(0.2)}]),
    )
    typist = SlowTypist(SimulatedUser(TRUTH), harness.clock, typing_ms=12_500)

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=typist)

    assert result.path == "slow"
    assert result.cost.clarifications == 1
    cost = events(harness, "metrics_updated")[-1]["cost"]
    assert cost["wait_ms"] == 12_500
    assert cost["total_ms"] == agent_ms(cost) > 0
    assert result.cost.wait_ms == 12_500


def test_requests_without_clarification_wait_nothing(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(TRUTH) + [forge_reply(s1_skill(TRUTH))],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}]),
    )

    result = harness.agent.handle(COMPLETE_REQUEST, clarify=SimulatedUser(TRUTH))

    cost = events(harness, "metrics_updated")[-1]["cost"]
    assert cost["wait_ms"] == 0 and result.cost.wait_ms == 0
    assert cost["total_ms"] == agent_ms(cost)


def test_a_cost_recorded_before_waits_were_metered_reads_back_with_no_wait() -> None:
    old = {
        "llm_calls": 1,
        "llm_tokens": {"input_tokens": 900, "output_tokens": 150, "cached_tokens": 0},
        "llm_ms": 600,
        "tool_calls": 2,
        "tool_ms": 50,
        "total_ms": 18_900,
        "jev_calls": 3,
        "jev_input_tokens": 190,
        "jev_ms": 980,
        "clarifications": 1,
        "superfluous_clarifications": 0,
    }

    cost = PerRequestCost.from_dict(old)

    assert (cost.total_ms, cost.wait_ms) == (18_900, 0)
    assert PerRequestCost.from_dict(cost.to_dict()) == cost


def test_slow_path_asks_the_user_when_the_library_is_empty(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        [
            call_tool(ASK_USER_TOOL, {"question": "请问是哪个部门？"}),
            *s1_cold_start_script(TRUTH),
        ],
        decisions=ScriptedDecisions([{"D5": noul(0.2)}]),
    )
    assert harness.library.is_empty()

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=SimulatedUser(TRUTH))

    assert result.path == "slow"
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    assert (result.cost.clarifications, result.cost.superfluous_clarifications) == (1, 0)
    # 反问工具不属于任何场景，由慢通道自己提供
    first = harness.llm.requests[0]
    assert ASK_USER_TOOL in {tool.name for tool in first.tools}
    assert "ask_user" in (first.messages[0].content or "")
    [asked] = events(harness, "clarification_asked")
    assert asked["source"] == "slow_path" and asked["question"] == "请问是哪个部门？"
    [answered] = events(harness, "clarification_answered")
    assert answered["superfluous"] is False
    # 回答作为工具结果交还模型，模型据此继续完成任务
    assert "华东" in (harness.llm.requests[1].messages[-1].content or "")
    assert events(harness, "metrics_updated")[-1]["cost"]["superfluous_clarifications"] == 0


def test_clarification_on_a_complete_request_counts_as_superfluous(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        [
            call_tool(ASK_USER_TOOL, {"question": "请补充 dept（部门）的取值"}),
            *s1_cold_start_script(TRUTH),
        ],
        decisions=ScriptedDecisions([{"D5": noul(0.2)}]),
    )

    result = harness.agent.handle(COMPLETE_REQUEST, clarify=SimulatedUser(TRUTH))

    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert (result.cost.clarifications, result.cost.superfluous_clarifications) == (1, 1)
    [answered] = events(harness, "clarification_answered")
    assert answered["answer"] == "华东" and answered["superfluous"] is True
    assert events(harness, "metrics_updated")[-1]["cost"]["superfluous_clarifications"] == 1


def test_a_failed_clarification_is_reported_to_the_model(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        [
            call_tool(ASK_USER_TOOL, {"question": "请问是哪个部门？"}),
            call_tool(ASK_USER_TOOL, {"question": "那月份呢？"}),
            *s1_cold_start_script(TRUTH),
        ],
        decisions=ScriptedDecisions([{"D5": noul(0.2)}]),
    )

    result = harness.agent.handle(MISSING_DEPT_REQUEST, clarify=PrefilledResponder([]))

    assert result.check is not None
    assert result.check.passed, result.check.reasons
    tool_results = [event for event in result.trace.events if event["type"] == "tool_result"]
    assert [event["ok"] for event in tool_results[:2]] == [False, False]
    assert len(events(harness, "clarification_asked")) == 2
    assert events(harness, "clarification_answered") == []
    assert result.cost.clarifications == 0


def test_slow_path_clarifications_are_not_counted_when_library_has_no_responder(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        s1_cold_start_script(TRUTH) + [forge_reply(s1_skill(TRUTH))],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}]),
    )

    result = harness.agent.handle(COMPLETE_REQUEST)

    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert result.cost.clarifications == 0
    assert events(harness, "clarification_asked") == []
    assert harness.llm.remaining == 0
    assert ASK_USER_TOOL not in {tool.name for tool in harness.llm.requests[0].tools}
    assert "ask_user" not in (harness.llm.requests[0].messages[0].content or "")
