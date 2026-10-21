"""HabitAgent 主入口 seam：S3 工单场景的暂存清单（ADR-0004）。

快通道执行技能脚本时，有副作用的工具调用只进暂存清单；D4 通过后提交（每个操作恰好
一次），D4 不通过或执行异常时丢弃，慢通道从头执行，最终工单和通知都只发生一次。
只替换大模型、决策后端和时间；S1/S3 场景、宿主、执行器、技能库都是真实实现。
"""

from __future__ import annotations

from typing import Any

from habit_agent.agent import Request, RequestResult
from habit_agent.clarification import SimulatedUser
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, noul
from tests.support.fake_llm import Step, answer
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import AgentHarness
from tests.support.s1_skills import forge_reply
from tests.support.s3_scripts import s3_cold_start_script
from tests.support.s3_skills import S3_SKILL_NAME, exploding_script, s3_skill

FIRST: dict[str, Any] = {
    "system": "客服系统",
    "status": "待处理",
    "category": "退款",
    "target_group": "二线组",
}
FIRST_REQUEST = Request(
    text="把客服系统里待处理的退款类工单分派给二线组，并通知组长",
    scenario="s3",
    truth=FIRST,
)
SECOND: dict[str, Any] = {
    "system": "客服系统",
    "status": "待处理",
    "category": "物流",
    "target_group": "售后组",
}
SECOND_REQUEST = Request(
    text="请将客服系统中所有待处理的物流工单转交给售后组，同时通知该组组长",
    scenario="s3",
    truth=SECOND,
)
SECOND_LEADER_EMAIL = "sun.li@example.com"  # 售后组组长孙丽
NO_RETRY = AgentConfig(forge_max_retries=0)
FAILED_REPAIR = forge_reply("{}")
"""修复时技能工坊给出无效回复：配合 NO_RETRY，棘轮保持当前版本。"""


def learned(
    harness_factory: HarnessFactory,
    llm_after: list[Step],
    decisions_after: list[DecisionStep],
    *,
    skill: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentHarness:
    """第一条 S3 请求冷启动并归纳出技能；之后的脚本按给出的顺序消耗。"""
    harness = harness_factory(
        s3_cold_start_script(FIRST) + [forge_reply(skill or s3_skill(FIRST)), *llm_after],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}, *decisions_after]),
        with_s3=True,
        **kwargs,
    )
    first = harness.agent.handle(FIRST_REQUEST)
    assert first.path == "slow" and first.check is not None and first.check.passed
    assert harness.library.skill_names() == [S3_SKILL_NAME]
    # 归纳时的重放验证在初始快照上进行：真实状态里只有慢通道的一次执行
    assert harness.s3 is not None
    assert len(harness.s3.notices()) == 1
    harness.events.clear()
    return harness


def events(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


def second_tickets(harness: AgentHarness) -> dict[str, dict[str, Any]]:
    assert harness.s3 is not None
    plan = harness.s3.reference_plan(SECOND)
    by_id = {t["ticket_id"]: t for t in harness.s3.tickets()}
    return {ticket_id: by_id[ticket_id] for ticket_id in plan.ticket_ids}


# ---------------------------------------------------------------- 命中：提交一次


def test_hit_commits_staged_effects_exactly_once(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(S3_SKILL_NAME), enums(SECOND), verified()])

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_hit" and result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    # 工单被修改且只有一次：两张物流工单派给售后组
    for ticket in second_tickets(harness).values():
        assert ticket["assignee_group"] == "售后组" and ticket["status"] == "处理中"
    # 通知被发出且只有一次（另一条是第一条请求发给二线组的）
    assert harness.s3 is not None
    recipients = [n["recipient"] for n in harness.s3.notices()]
    assert recipients.count(SECOND_LEADER_EMAIL) == 1
    assert len(recipients) == 2
    # 暂存的回执作为成功结果返回给了技能脚本
    assert result.fast is not None and result.fast.execution is not None
    assert result.fast.execution.output is not None
    assert result.fast.execution.output["notice_staged"] is True


def test_staging_events_and_d4_state(harness_factory: HarnessFactory) -> None:
    harness = learned(harness_factory, [], [match(S3_SKILL_NAME), enums(SECOND), verified()])

    harness.agent.handle(SECOND_REQUEST)

    assert harness.event_types() == [
        "request_received",
        *["decision_made"] * 4,  # D1 + 3 个 D2
        *["decision_made"] * 4,  # D3 × 4
        *["param_filled"] * 4,
        "script_started",
        "script_finished",
        "effects_staged",
        "decision_made",  # D4
        "effects_committed",
        "metrics_updated",
    ]
    [staged] = events(harness, "effects_staged")
    assert [e["tool"] for e in staged["effects"]] == [
        "update_ticket",
        "update_ticket",
        "send_notice",
    ]
    assert staged["skill"] == S3_SKILL_NAME
    [committed] = events(harness, "effects_committed")
    assert committed["ok"] is True and committed["effects"] == staged["effects"]
    # D4 的状态里就是这份暂存清单（"打算执行的副作用"）
    d4_call = harness.decisions.calls[-1]
    assert [q.id for q in d4_call.questions] == ["D4"]
    assert d4_call.state["staged_effects"] == [e["summary"] for e in staged["effects"]]
    assert d4_call.state["skill"] == S3_SKILL_NAME


def test_clarification_happens_before_staging_and_the_hit_still_commits_once(
    harness_factory: HarnessFactory,
) -> None:
    """06 的反问在填参数阶段、脚本执行之前：反问时还没有任何暂存，补全后照常暂存并提交。"""
    harness = learned(
        harness_factory,
        [answer('{"target_group": null}')],
        [match(S3_SKILL_NAME), enums(SECOND, target_group=0.4), enums(SECOND), verified()],
    )
    request = Request(
        text="请将客服系统中所有待处理的物流工单转交出去，同时通知对应的组长",
        scenario="s3",
        truth=SECOND,
    )

    result = harness.agent.handle(request, clarify=SimulatedUser(SECOND))

    assert result.path == "fast_hit" and result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    order = [
        t for t in harness.event_types() if t.startswith(("clarification_", "script_", "effects_"))
    ]
    assert order == [
        "clarification_asked",
        "clarification_answered",
        "script_started",
        "script_finished",
        "effects_staged",
        "effects_committed",
    ]
    [asked] = events(harness, "clarification_asked")
    assert asked["source"] == "fast_path" and asked["params"] == ["target_group"]
    [answered] = events(harness, "clarification_answered")
    assert answered["answer"] == "售后组"
    [staged] = events(harness, "effects_staged")
    assert staged["effects"][-1]["args"]["recipient"] == SECOND_LEADER_EMAIL
    for ticket in second_tickets(harness).values():
        assert ticket["assignee_group"] == "售后组"
    assert harness.s3 is not None
    recipients = [n["recipient"] for n in harness.s3.notices()]
    assert recipients.count(SECOND_LEADER_EMAIL) == 1 and len(recipients) == 2


# ---------------------------------------------------------------- D4 不通过：丢弃


def test_verify_failed_discards_staging_and_slow_path_finishes_exactly_once(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [*s3_cold_start_script(SECOND), FAILED_REPAIR],
        [match(S3_SKILL_NAME), enums(SECOND), verified(0.3)],
        config=NO_RETRY,
    )
    assert harness.s3 is not None
    s3 = harness.s3
    at_discard: dict[str, Any] = {}

    def spy(event: Any) -> None:
        if event.type == "effects_discarded":
            at_discard["tickets"] = {t["ticket_id"]: t for t in s3.tickets()}
            at_discard["notices"] = list(s3.notices())

    harness.bus.subscribe(spy)

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_fallback" and result.fallback_reason == "verify_failed"
    # 丢弃的那一刻：工单和通知与执行前完全一致（快通道没有真正改动任何状态）
    plan = harness.s3.reference_plan(SECOND)
    assert all(
        at_discard["tickets"][t]["assignee_group"] is None
        and at_discard["tickets"][t]["status"] == "待处理"
        for t in plan.ticket_ids
    )
    assert not any(n["recipient"] == SECOND_LEADER_EMAIL for n in at_discard["notices"])
    [discarded] = events(harness, "effects_discarded")
    assert discarded["reason"] == "verify_failed"
    assert [e["tool"] for e in discarded["effects"]] == [
        "update_ticket",
        "update_ticket",
        "send_notice",
    ]
    assert "effects_committed" not in harness.event_types()
    # 慢通道从头完成任务：每个操作最终只发生一次，检查器判 pass
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    recipients = [n["recipient"] for n in harness.s3.notices()]
    assert recipients.count(SECOND_LEADER_EMAIL) == 1
    for ticket in second_tickets(harness).values():
        assert ticket["assignee_group"] == "售后组"
    # verify_failed 触发修复（08）；修复回复无效，棘轮保持 v1
    assert result.forge is not None
    assert (result.forge.operation, result.forge.outcome) == ("repair", "rejected")
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


# ---------------------------------------------------------------- 执行异常：丢弃


def test_exec_error_discards_staging(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        [*s3_cold_start_script(SECOND), FAILED_REPAIR],
        [match(S3_SKILL_NAME), enums(SECOND)],  # 执行异常，不问 D4
        skill=s3_skill(FIRST, script=exploding_script()),
        config=NO_RETRY,
    )
    assert harness.s3 is not None
    s3 = harness.s3
    at_discard: dict[str, Any] = {}

    def spy(event: Any) -> None:
        if event.type == "effects_discarded":
            at_discard["tickets"] = {t["ticket_id"]: t for t in s3.tickets()}

    harness.bus.subscribe(spy)

    result: RequestResult = harness.agent.handle(SECOND_REQUEST)

    assert result.path == "fast_fallback" and result.fallback_reason == "exec_error"
    # 脚本在暂存一次 update 后崩溃：丢弃时那张工单仍是原样
    first_ticket = harness.s3.reference_plan(SECOND).ticket_ids[0]
    assert at_discard["tickets"][first_ticket]["assignee_group"] is None
    [discarded] = events(harness, "effects_discarded")
    assert discarded["reason"] == "exec_error"
    assert [e["tool"] for e in discarded["effects"]] == ["update_ticket"]
    assert "effects_committed" not in harness.event_types()
    # 慢通道完成后检查器判 pass，通知只有一次
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    recipients = [n["recipient"] for n in harness.s3.notices()]
    assert recipients.count(SECOND_LEADER_EMAIL) == 1
    assert result.forge is not None and result.forge.operation == "repair"
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


# ---------------------------------------------------------------- S1 不受影响


def test_s1_hit_has_no_staging_events(harness_factory: HarnessFactory) -> None:
    """S1 的工具都没有副作用：快通道命中时不发任何暂存事件（行为与 05 完全一致）。"""
    from tests.support.fast_path_steps import enums as s1_enums
    from tests.support.fast_path_steps import match as s1_match
    from tests.support.fast_path_steps import verified as s1_verified
    from tests.support.s1_scripts import s1_cold_start_script
    from tests.support.s1_skills import S1_SKILL_NAME, s1_skill

    p1 = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}
    p2 = {"dept": "华南", "month": "2026-08", "metric": "订单数", "output_format": "图表"}
    harness = harness_factory(
        s1_cold_start_script(p1) + [forge_reply(s1_skill(p1))],
        decisions=ScriptedDecisions(
            [{"D5": noul(0.9)}, s1_match(S1_SKILL_NAME), s1_enums(p2), s1_verified()]
        ),
    )
    first = harness.agent.handle(
        Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=p1)
    )
    assert first.path == "slow"
    harness.events.clear()

    result = harness.agent.handle(
        Request(text="请把华南部门8月的订单数整理成图表", scenario="s1", truth=p2)
    )

    assert result.path == "fast_hit"
    assert result.check is not None and result.check.passed
    assert not {
        "effects_staged",
        "effects_committed",
        "effects_discarded",
    } & set(harness.event_types())
    # D4 状态里没有暂存清单字段
    assert "staged_effects" not in harness.decisions.calls[-1].state
