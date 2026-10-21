"""共享事件定义 seam：每个 EventType 都有一份载荷定义，真实发出的事件都符合它，
前端的 TypeScript 类型由这份定义生成且与仓库里的文件一致。"""

from __future__ import annotations

from typing import Any, get_args

import pytest
from pydantic import ValidationError

from habit_agent.agent import Request
from habit_agent.clarification import ASK_USER_TOOL, SimulatedUser
from habit_agent.event_schema import (
    EVENT_SCHEMAS,
    GENERATED_TS_PATH,
    render_typescript,
    validate_event,
)
from habit_agent.events import EventType
from habit_agent.scenarios.s1_report import RENAME_AMOUNT
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import ScriptedDecisions, choice, noul
from tests.support.fake_llm import answer, call_tool
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    S1_SKILL_NAME,
    forge_reply,
    miscalculating_script,
    narrow_script,
    renamed_script,
    s1_skill,
    upgrade_reply,
)
from tests.support.s3_scripts import s3_cold_start_script
from tests.support.s3_skills import S3_SKILL_NAME, s3_skill

FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
SECOND: dict[str, Any] = {
    "dept": "华南",
    "month": "2026-08",
    "metric": "订单数",
    "output_format": "图表",
}
THIRD: dict[str, Any] = {
    "dept": "华北",
    "month": "2026-07",
    "metric": "客单价",
    "output_format": "表格",
}


def _request(text: str, truth: dict[str, Any], scenario: str = "s1") -> Request:
    return Request(text=text, scenario=scenario, truth=truth)


def test_every_event_type_has_exactly_one_payload_definition() -> None:
    assert set(EVENT_SCHEMAS) == set(get_args(EventType))


def test_events_from_cold_start_hit_and_fallback_match_the_definitions(
    harness_factory: HarnessFactory,
) -> None:
    harness: AgentHarness = harness_factory(
        [
            *s1_cold_start_script(FIRST),
            forge_reply(s1_skill(FIRST)),
            # 第三条：D3 把握不足，部门交给参数填充模型；之后 D1 不匹配的回退见第四条
            answer('{"dept": "华北"}'),
            *s1_cold_start_script(THIRD),
        ],
        decisions=ScriptedDecisions(
            [
                {"D5": noul(0.9)},
                match(S1_SKILL_NAME),
                enums(SECOND),
                verified(),
                match(S1_SKILL_NAME),
                enums(THIRD, dept=0.4),
                verified(),
                no_match(),
                {"D5": noul(0.9)},
                {"D6": choice("discard", 0.9)},
            ]
        ),
    )
    harness.agent.handle(_request("统计华东区9月的销售额，做成表格", FIRST))
    harness.agent.handle(_request("请把华南部门8月的订单数整理成图表", SECOND))
    harness.agent.handle(_request("华北部门7月的客单价做成表格", THIRD))
    harness.agent.handle(_request("华北部门7月的客单价做成表格", THIRD))

    seen = {event.type for event in harness.events}
    assert {
        "request_received",
        "llm_step",
        "tool_step",
        "metrics_updated",
        "forge_started",
        "forge_step",
        "forge_finished",
        "skill_admitted",
        "decision_made",
        "param_filled",
        "script_started",
        "script_finished",
        "fallback",
    } <= seen
    for event in harness.events:
        validate_event(event.type, event.data)


def test_rejected_skill_events_match_the_definitions(harness_factory: HarnessFactory) -> None:
    bad = forge_reply(s1_skill(FIRST, script=miscalculating_script()))
    harness = harness_factory([*s1_cold_start_script(FIRST), bad, bad, bad])

    harness.agent.handle(_request("统计华东区9月的销售额，做成表格", FIRST))

    assert "skill_rejected" in harness.event_types()
    for event in harness.events:
        validate_event(event.type, event.data)


REPAIR_SECOND = dict(SECOND, metric="销售额", output_format="表格")


def _repair_run(harness_factory: HarnessFactory, replies: list[Any]) -> AgentHarness:
    """v1 入库 → 金额字段改名 → 第二条请求 exec_error 回退，慢通道按新列名完成，进入修复。"""
    harness = harness_factory(
        [
            *s1_cold_start_script(FIRST),
            forge_reply(s1_skill(FIRST)),
            *s1_cold_start_script(REPAIR_SECOND, amount_column="total_amount"),
            *replies,
        ],
        decisions=ScriptedDecisions(
            [{"D5": noul(0.9)}, match(S1_SKILL_NAME), enums(REPAIR_SECOND)]
        ),
    )
    harness.agent.handle(_request("统计华东区9月的销售额，做成表格", FIRST))
    harness.events.clear()
    harness.s1.apply_env_change(RENAME_AMOUNT)
    result = harness.agent.handle(_request("统计华南区8月的销售额，做成表格", REPAIR_SECOND))
    assert result.forge is not None
    return harness


def test_repair_events_match_the_definitions(harness_factory: HarnessFactory) -> None:
    """修复成功：skill_upgraded、forge_step 的 regression 阶段、forge_finished 的版本字段。"""
    harness = _repair_run(
        harness_factory, [upgrade_reply(s1_skill(REPAIR_SECOND, script=renamed_script()))]
    )

    assert harness.events and "skill_upgraded" in harness.event_types()
    assert any(
        event.type == "forge_step" and event.data["stage"] == "regression"
        for event in harness.events
    )
    for event in harness.events:
        validate_event(event.type, event.data)


def test_rejected_upgrade_events_match_the_definitions(harness_factory: HarnessFactory) -> None:
    """修复没通过回归：skill_rejected 带 operation / kept_version / commit（棘轮保持 v1）。"""
    replies = [upgrade_reply(s1_skill(REPAIR_SECOND, script=narrow_script("华南")))] * 3
    harness = _repair_run(harness_factory, replies)

    assert harness.events and "skill_rejected" in harness.event_types()
    for event in harness.events:
        validate_event(event.type, event.data)


def test_fast_path_clarification_events_match_the_definitions(
    harness_factory: HarnessFactory,
) -> None:
    """快通道缺部门：反问一次，回答拼到请求后重新填参数，仍然命中。"""
    harness = harness_factory(
        [
            *s1_cold_start_script(FIRST),
            forge_reply(s1_skill(FIRST)),
            answer('{"dept": null}'),
            answer('{"dept": "华东"}'),
        ],
        decisions=ScriptedDecisions(
            [
                {"D5": noul(0.9)},
                match(S1_SKILL_NAME),
                enums(FIRST, dept=0.4),
                enums(FIRST, dept=0.4),
                verified(),
            ]
        ),
    )
    harness.agent.handle(_request("统计华东区9月的销售额，做成表格", FIRST))
    harness.events.clear()
    result = harness.agent.handle(
        _request("统计9月的销售额，做成表格", FIRST), clarify=SimulatedUser(FIRST)
    )

    assert result.path == "fast_hit"
    asked = [event.data for event in harness.events if event.type == "clarification_asked"]
    assert [(data["source"], data["params"]) for data in asked] == [("fast_path", ["dept"])]
    assert "clarification_answered" in harness.event_types()
    for event in harness.events:
        validate_event(event.type, event.data)


def test_slow_path_clarification_events_match_the_definitions(
    harness_factory: HarnessFactory,
) -> None:
    """慢通道模型调用 ask_user：反问事件没有 skill / params。"""
    harness = harness_factory(
        [call_tool(ASK_USER_TOOL, {"question": "请问是哪个部门？"}), *s1_cold_start_script(FIRST)],
        decisions=ScriptedDecisions([{"D5": noul(0.2)}]),
    )

    harness.agent.handle(_request("统计9月的销售额，做成表格", FIRST), clarify=SimulatedUser(FIRST))

    asked = [event.data for event in harness.events if event.type == "clarification_asked"]
    assert [data["source"] for data in asked] == ["slow_path"]
    assert "clarification_answered" in harness.event_types()
    for event in harness.events:
        validate_event(event.type, event.data)


S3_FIRST: dict[str, Any] = {
    "system": "客服系统",
    "status": "待处理",
    "category": "退款",
    "target_group": "二线组",
}
S3_SECOND: dict[str, Any] = {
    "system": "客服系统",
    "status": "待处理",
    "category": "物流",
    "target_group": "售后组",
}


def _s3_learned(
    harness_factory: HarnessFactory, llm_after: list[Any], d4: float, **kwargs: Any
) -> AgentHarness:
    """S3 冷启动归纳出技能，第二条请求走快通道；D4 给 `d4`。"""
    harness = harness_factory(
        [*s3_cold_start_script(S3_FIRST), forge_reply(s3_skill(S3_FIRST)), *llm_after],
        decisions=ScriptedDecisions(
            [{"D5": noul(0.9)}, match(S3_SKILL_NAME), enums(S3_SECOND), verified(d4)]
        ),
        with_s3=True,
        **kwargs,
    )
    harness.agent.handle(
        _request("把客服系统里待处理的退款类工单分派给二线组，并通知组长", S3_FIRST, "s3")
    )
    harness.events.clear()
    harness.agent.handle(
        _request(
            "请将客服系统中所有待处理的物流工单转交给售后组，同时通知该组组长", S3_SECOND, "s3"
        )
    )
    return harness


def test_staged_and_committed_effects_match_the_definitions(
    harness_factory: HarnessFactory,
) -> None:
    """S3 命中：暂存清单经 D4 通过后提交。"""
    harness = _s3_learned(harness_factory, [], d4=0.9)

    assert {"effects_staged", "effects_committed"} <= set(harness.event_types())
    for event in harness.events:
        validate_event(event.type, event.data)


def test_discarded_effects_match_the_definitions(harness_factory: HarnessFactory) -> None:
    """S3 的 D4 不通过：暂存清单被丢弃，慢通道从头完成，再进入修复。"""
    harness = _s3_learned(
        harness_factory,
        [*s3_cold_start_script(S3_SECOND), forge_reply("{}")],
        d4=0.3,
        config=AgentConfig(forge_max_retries=0),
    )

    discarded = [event.data for event in harness.events if event.type == "effects_discarded"]
    assert [data["reason"] for data in discarded] == ["verify_failed"]
    assert "effects_committed" not in harness.event_types()
    for event in harness.events:
        validate_event(event.type, event.data)


def test_unknown_fields_and_wrong_types_are_rejected() -> None:
    with pytest.raises(ValidationError):
        validate_event(
            "request_received", {"request_id": "r", "text": "x", "scenario": None, "x": 1}
        )
    with pytest.raises(ValidationError):
        validate_event("busy_changed", {"busy": "yes", "activity": None, "request_id": None})


def test_generated_typescript_is_up_to_date() -> None:
    expected = render_typescript()
    actual = GENERATED_TS_PATH.read_text(encoding="utf-8") if GENERATED_TS_PATH.exists() else ""
    assert actual == expected, "前端事件类型已过期：在仓库根目录运行 make gen-events"
