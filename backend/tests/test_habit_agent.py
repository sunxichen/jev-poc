"""HabitAgent 主入口 seam：技能库为空时的 S1 冷启动（慢通道部分；归纳见 test_skill_forge）。

这是主入口测试的范例：只替换大模型（`ScriptedLLM`）和时间（`FakeClock`），
场景、Tool SDK 宿主、慢通道、轨迹存储、事件总线都用真实实现。期望值来自
场景检查器（参考解法）和脚本里写明的字面量。
"""

from __future__ import annotations

import json
from typing import Any

from habit_agent.agent import Request
from habit_agent.metering import TokenUsage
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_llm import Step, answer, call_tool
from tests.support.s1_scripts import S1_COLD_START_STEPS, s1_cold_start_script
from tests.support.s1_skills import forge_reply, s1_skill

PARAMS: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=PARAMS)

USAGES = [
    TokenUsage(input_tokens=1200, output_tokens=80, cached_tokens=0),
    TokenUsage(input_tokens=1450, output_tokens=40, cached_tokens=1152),
    TokenUsage(input_tokens=2100, output_tokens=55, cached_tokens=1408),
    TokenUsage(input_tokens=2300, output_tokens=90, cached_tokens=2048),
    TokenUsage(input_tokens=2500, output_tokens=120, cached_tokens=2304),
    TokenUsage(input_tokens=2700, output_tokens=60, cached_tokens=2432),
]
LATENCIES_MS = [2300, 900, 1100, 1500, 1700, 800]


def cold_start(**kwargs: Any) -> list[Step]:
    """冷启动脚本加一步技能工坊回复：检查器判 pass 的轨迹都会触发归纳。"""
    return s1_cold_start_script(PARAMS, **kwargs) + [forge_reply(s1_skill(PARAMS))]


def test_cold_start_takes_slow_path_and_passes_checker(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(cold_start())
    assert harness.library.is_empty()

    result = harness.agent.handle(REQUEST)

    assert result.path == "slow"
    assert result.fallback_reason is None
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    assert harness.llm.remaining == 0


def test_trace_follows_design_format(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(cold_start(usages=USAGES, latencies_ms=LATENCIES_MS))

    result = harness.agent.handle(REQUEST)
    lines = result.trace_path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]

    trace_id = result.trace.trace_id
    assert [event["trace_id"] for event in events] == [trace_id] * len(events)
    assert [event["seq"] for event in events] == list(range(len(events)))
    assert [event["type"] for event in events] == [
        "request",
        *["llm_call", "tool_call", "tool_result"] * 5,
        "llm_call",
        "final",
    ]
    assert events[0] == {"trace_id": trace_id, "seq": 0, "type": "request", "content": REQUEST.text}

    llm_calls = [event for event in events if event["type"] == "llm_call"]
    assert [{k: v for k, v in e.items() if k not in ("trace_id", "seq")} for e in llm_calls] == [
        {
            "type": "llm_call",
            "model": "deepseek-flash",
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cached_tokens": usage.cached_tokens,
            "latency_ms": latency,
        }
        for usage, latency in zip(USAGES, LATENCIES_MS, strict=True)
    ]

    tool_calls = [event for event in events if event["type"] == "tool_call"]
    assert set(tool_calls[1]) == {"trace_id", "seq", "type", "tool", "args"}
    assert tool_calls[1]["tool"] == "describe_table"
    assert tool_calls[1]["args"] == {"table": "orders"}

    tool_results = [event for event in events if event["type"] == "tool_result"]
    for event in tool_results:
        assert set(event) == {"trace_id", "seq", "type", "tool", "ok", "output_ref", "output_chars"}
        assert event["ok"] is True
        assert event["output_ref"].startswith("blob://")
        blob = harness.traces.read_blob(event["output_ref"])
        assert len(blob) == event["output_chars"]
    described = json.loads(harness.traces.read_blob(tool_results[1]["output_ref"]))
    assert {column["name"] for column in described["columns"]} >= {"dept", "amount", "status"}

    final = events[-1]
    assert set(final) == {"trace_id", "seq", "type", "content", "checker"}
    assert final["checker"] == "pass"
    assert [artifact["kind"] for artifact in final["content"]["artifacts"]] == ["table"]
    assert harness.traces.load(trace_id) == result.trace


def test_per_request_cost_separates_tokens_and_latency(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(cold_start(usages=USAGES, latencies_ms=LATENCIES_MS))

    cost = harness.agent.handle(REQUEST).cost

    assert cost.llm_calls == S1_COLD_START_STEPS
    assert cost.llm_tokens == TokenUsage(input_tokens=12250, output_tokens=445, cached_tokens=9344)
    assert cost.llm_ms == 8300
    assert cost.tool_calls == 5
    assert cost.total_ms == 8300  # 假时钟只在模型调用时前进


def test_events_report_each_llm_and_tool_step(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(cold_start())

    result = harness.agent.handle(REQUEST)

    types = harness.event_types()
    assert types[0] == "request_received"
    assert types.index("metrics_updated") < types.index("forge_started")
    assert types[-1] == "forge_finished"
    assert types.count("llm_step") == S1_COLD_START_STEPS
    assert [e.data["tool"] for e in harness.events if e.type == "tool_step"] == [
        "list_tables",
        "describe_table",
        "query_sql",
        "query_sql",
        "write_excel",
    ]
    assert {event.data["request_id"] for event in harness.events} == {result.request_id}
    assert [event.seq for event in harness.events] == sorted(e.seq for e in harness.events)
    first_step = next(e for e in harness.events if e.type == "llm_step")
    assert first_step.data["tool_calls"] == [{"name": "list_tables", "args": {}}]
    assert first_step.data["input_tokens"] == 1000
    metrics = next(e for e in harness.events if e.type == "metrics_updated")
    assert metrics.data["cost"]["llm_calls"] == S1_COLD_START_STEPS
    assert metrics.data["check"] == {"verdict": "pass", "reasons": []}


def test_wrong_export_is_judged_fail_with_reason(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS, value_override=1.0))

    result = harness.agent.handle(REQUEST)

    assert result.path == "slow"
    assert result.check is not None
    assert not result.check.passed
    assert any("数值" in reason for reason in result.check.reasons)
    assert result.trace.events[-1]["checker"] == "fail"
    # 判卷结论随请求结束事件发出，界面能看到 pass / fail 和理由
    [metrics] = [e for e in harness.events if e.type == "metrics_updated"]
    assert metrics.data["check"] == {"verdict": "fail", "reasons": result.check.reasons}
    assert "forge_started" not in harness.event_types()


def test_tool_error_is_returned_to_the_model(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        [
            call_tool("query_sql", {"sql": "SELECT no_such_column FROM orders"}),
            *cold_start(),
        ]
    )

    result = harness.agent.handle(REQUEST)

    failed = result.trace.events[3]
    assert (failed["type"], failed["tool"], failed["ok"]) == ("tool_result", "query_sql", False)
    second_request = harness.llm.requests[1]
    assert "no_such_column" in (second_request.messages[-1].content or "")
    assert result.check is not None and result.check.passed


def test_model_receives_request_and_scenario_tools(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(cold_start())

    harness.agent.handle(REQUEST)

    first = harness.llm.requests[0]
    assert first.model.name == "deepseek-flash"
    assert first.messages[-1].role == "user"
    assert first.messages[-1].content == REQUEST.text
    assert {tool.name for tool in first.tools} == {
        "list_tables",
        "describe_table",
        "query_sql",
        "write_excel",
        "make_chart",
    }


def test_slow_path_stops_after_max_steps(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        [call_tool("list_tables") for _ in range(3)],
        config=AgentConfig(slow_path_max_steps=3),
    )

    result = harness.agent.handle(REQUEST)

    assert result.outcome.answer is None
    assert [e["type"] for e in result.trace.events].count("llm_call") == 3
    assert result.check is not None and not result.check.passed


def test_request_without_truth_is_not_checked(harness_factory: HarnessFactory) -> None:
    harness = harness_factory([answer("你好，请问需要统计哪个部门？")])

    result = harness.agent.handle(Request(text="你好"))

    assert result.check is None
    assert result.outcome.answer == "你好，请问需要统计哪个部门？"
    assert result.trace.events[-1]["checker"] is None


def test_each_request_gets_its_own_trace(harness_factory: HarnessFactory) -> None:
    harness = harness_factory([answer("一"), answer("二")])

    first = harness.agent.handle(Request(text="第一条"))
    second = harness.agent.handle(Request(text="第二条"))

    assert first.request_id != second.request_id
    assert first.trace.trace_id != second.trace.trace_id
    assert harness.traces.load(second.trace.trace_id).events[0]["content"] == "第二条"
