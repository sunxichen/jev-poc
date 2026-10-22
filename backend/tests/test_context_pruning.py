"""主入口 seam：慢通道的入口裁剪（DESIGN 11；D7 tool.admission）。

HabitAgent 用真实组装（S1 场景与 mock 工具、决策客户端、账本、轨迹），只替换大模型、
决策后端和时间。长工具输出由真实的 `query_sql` 产生：模型写一条递归查询，造出一段
"无关的缓存预热日志 + 一行报错 + 大量重复心跳 + 真正要的订单明细"。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from habit_agent.agent import Request
from habit_agent.app import create_app
from habit_agent.decision import DecisionError, DecisionPoints, Question
from habit_agent.demo_service import DemoRuntime, DemoService
from habit_agent.event_schema import validate_event
from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.metering import Meter
from habit_agent.settings import Settings
from habit_agent.slow_path import slow_path_system_prompt
from habit_agent.tools_sdk import ToolHost
from tests.support.demo_client import event_stream, read_until_idle
from tests.support.fake_decisions import AnswerSpec, ScriptedDecisions, noul
from tests.support.fake_llm import Step, answer, call_tool
from tests.support.harness import FIXED_NOW, AgentHarness, build_harness

WARMUP = "cache warmup entry"
ERROR_LINE = "ERROR loader: failed to read partition 2026-09, retrying"
REPEATED = "heartbeat ok"
WANTED = "华东 2026-09 订单"

LONG_SQL = f"""
WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 150)
SELECT CASE
  WHEN i <= 50 THEN '{WARMUP} ' || i || ': shard=7 key=0123456789abcdef0123456789abcdef ttl=600'
  WHEN i = 51 THEN '{ERROR_LINE}'
  WHEN i <= 110 THEN '{REPEATED}'
  ELSE '{WANTED} ' || i || ' 金额 ' || (i * 10)
END AS line FROM n
"""

REQUEST = Request(text="列出华东区9月的全部订单明细")
D7_ID = "D7.tool.admission"
BLOB = re.compile(r"#(blob_\d+)")


def keep_unless_warmup(
    state: Mapping[str, Any], questions: Sequence[Question]
) -> dict[str, AnswerSpec]:
    """Jev 的替身：只有缓存预热日志与任务无关。"""
    p = 0.05 if WARMUP in state["chunk"] else 0.9
    return {question.id: noul(p) for question in questions}


def jev(**kwargs: Any) -> ScriptedDecisions:
    return ScriptedDecisions(default=keep_unless_warmup, **kwargs)


def harness_at(root: Path, script: list[Step], **kwargs: Any) -> AgentHarness:
    kwargs.setdefault("decisions", jev())
    return build_harness(root, script, **kwargs)


def query_then_answer() -> list[Step]:
    return [call_tool("query_sql", {"sql": LONG_SQL}), answer("明细如上。")]


def raw_output(harness: AgentHarness) -> str:
    """不经过裁剪时，同一个工具调用交给模型的原文。"""
    return (
        ToolHost(harness.scenarios.tools(), meter=Meter())
        .call("query_sql", {"sql": LONG_SQL})
        .content()
    )


def context_after_tool(harness: AgentHarness, call_index: int = 1) -> str:
    """第 `call_index` 次模型调用看到的最后一条工具结果。"""
    message = harness.llm.requests[call_index].messages[-1]
    assert message.role == "tool"
    return message.content or ""


def events_of(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


def d7_rows(harness: AgentHarness) -> list[Any]:
    return [row for row in harness.ledger.entries() if row.decision_id == D7_ID]


# ---------------------------------------------------------------- 开启裁剪


def test_pruning_replaces_irrelevant_chunks_keeps_error_lines_and_folds_repeats(
    tmp_path: Path,
) -> None:
    harness = harness_at(tmp_path, query_then_answer())

    result = harness.agent.handle(REQUEST, pruning=True)

    raw = raw_output(harness)
    context = context_after_tool(harness)
    assert len(raw) > 4000
    assert result.outcome.answer == "明细如上。"
    # 无关块换成一行指针
    assert WARMUP not in context
    pointers = [line for line in context.splitlines() if line.startswith("[已存档 #blob_")]
    assert pointers and all("expand(" in line for line in pointers)
    # 报错行由规则强制保留，不交给 Jev
    assert ERROR_LINE in context
    # 完全重复的行折叠成一行
    assert context.count(REPEATED) == 1
    assert "已折叠" in context
    # 真正要的明细都还在
    for i in (111, 130, 150):
        assert f"{WANTED} {i} 金额 {i * 10}" in context
    assert len(context) < len(raw) / 2

    # 每块问一次 D7，状态只有帧里声明的字段
    asked = harness.decisions.calls
    assert asked and all([q.point for q in call.questions] == ["D7"] for call in asked)
    for call in asked:
        assert set(call.state) == {"task", "tool", "position", "chunk"}
        assert call.state["task"] == REQUEST.text
        assert call.state["tool"].startswith("query_sql(")
        assert len(call.state["chunk"]) <= 4000
    # 规则处理的行不交给 Jev：报错行不在任何块里，重复行折叠后才切块
    assert not any(ERROR_LINE in call.state["chunk"] for call in asked)
    assert all(call.state["chunk"].count(REPEATED) <= 1 for call in asked)

    # D7 进账本：每次提问一行，被移出的块判定不通过
    rows = d7_rows(harness)
    assert len(rows) == len(asked)
    assert {row.mode for row in rows} == {"active"}
    assert {row.threshold for row in rows} == {0.50}
    assert sum(not row.passed for row in rows) >= len(pointers)
    assert {row.request_id for row in rows} == {result.request_id}
    assert {row.trace_id for row in rows} == {result.trace.trace_id}

    # 计量：裁剪事件给出节省的字符和 token
    [pruned] = events_of(harness, "context_pruned")
    validate_event("context_pruned", pruned)
    assert (pruned["step"], pruned["tool"]) == (1, "query_sql")
    assert pruned["original_chars"] == len(raw)
    assert pruned["pruned_chars"] == len(context)
    assert pruned["saved_tokens"] == pruned["original_tokens"] - pruned["pruned_tokens"] > 0
    assert len(pruned["archived"]) == len(pointers)
    assert pruned["folded_lines"] == 58
    assert pruned["forced_lines"] == 1
    assert pruned["asked"] == len(asked)
    # D7 的提问计入单次计量的 Jev 部分
    assert result.cost.jev_calls == len(asked)
    for event in harness.events:
        validate_event(event.type, event.data)

    # 轨迹仍记录工具输出原文：技能工坊看到的是完整结果
    [tool_result] = [e for e in result.trace.events if e["type"] == "tool_result"]
    assert harness.traces.read_blob(tool_result["output_ref"]) == raw
    [step] = events_of(harness, "tool_step")
    assert step["output_chars"] == len(context)


def test_the_slow_path_can_expand_an_archived_chunk(tmp_path: Path) -> None:
    def expand_first_pointer(messages: Sequence[ChatMessage]) -> LLMResponse:
        match = BLOB.search(messages[-1].content or "")
        assert match is not None
        return call_tool("expand", {"blob_id": match.group(1)})

    harness = harness_at(
        tmp_path,
        [
            call_tool("query_sql", {"sql": LONG_SQL}),
            expand_first_pointer,
            call_tool("expand", {"blob_id": "blob_999"}),
            answer("好的"),
        ],
    )

    harness.agent.handle(REQUEST, pruning=True)

    first = harness.llm.requests[0]
    assert "expand" in {tool.name for tool in first.tools}
    assert "expand" in (first.messages[0].content or "")
    expanded = context_after_tool(harness, 2)
    assert f"{WARMUP} 1:" in expanded and f"{WARMUP} 50:" in expanded
    assert "[已存档" not in expanded
    missing = context_after_tool(harness, 3)
    assert "blob_999" in missing and "error" in missing
    steps = events_of(harness, "tool_step")
    assert [(s["tool"], s["ok"]) for s in steps] == [
        ("query_sql", True),
        ("expand", True),
        ("expand", False),
    ]
    # 取回的内容不再裁剪，也不再问 D7
    assert len(events_of(harness, "context_pruned")) == 1
    for event in harness.events:
        validate_event(event.type, event.data)


def test_expanded_text_is_the_archived_chunk_verbatim(tmp_path: Path) -> None:
    def expand_first(messages: Sequence[ChatMessage]) -> LLMResponse:
        ids = BLOB.findall(messages[-1].content or "")
        return call_tool("expand", {"blob_id": ids[0]})

    harness = harness_at(
        tmp_path, [call_tool("query_sql", {"sql": LONG_SQL}), expand_first, answer("好的")]
    )
    harness.agent.handle(REQUEST, pruning=True)

    [pruned] = events_of(harness, "context_pruned")
    first = pruned["archived"][0]
    expanded = context_after_tool(harness, 2)
    lines = expanded.splitlines()
    assert len(lines) == first["lines"]
    assert len(expanded) == first["chars"]
    assert f'["{WARMUP} 1:' in lines[1:4] or any(
        line.startswith(f'["{WARMUP} 1:') for line in lines
    )


# ---------------------------------------------------------------- 关闭开关


def test_with_pruning_off_the_slow_path_is_exactly_as_before(tmp_path: Path) -> None:
    default = harness_at(tmp_path / "default", query_then_answer())
    switched_off = harness_at(tmp_path / "off", query_then_answer())

    default.agent.handle(REQUEST)
    switched_off.agent.handle(REQUEST, pruning=False)

    for harness in (default, switched_off):
        first = harness.llm.requests[0]
        assert [tool.name for tool in first.tools] == [
            tool.name for tool in harness.scenarios.tools()
        ]
        assert first.messages[0].content == slow_path_system_prompt(FIXED_NOW.date())
        assert context_after_tool(harness) == raw_output(harness)
        assert harness.decisions.calls == []
        assert harness.ledger.entries() == []
        assert harness.event_types() == [
            "request_received",
            "llm_step",
            "tool_step",
            "llm_step",
            "metrics_updated",
        ]
    assert [e.data for e in default.events] == [e.data for e in switched_off.events]
    assert not (tmp_path / "default" / "traces" / "context").exists()


def test_short_tool_outputs_are_untouched_even_with_pruning_on(tmp_path: Path) -> None:
    harness = harness_at(tmp_path, [call_tool("list_tables", {}), answer("好的")])

    harness.agent.handle(REQUEST, pruning=True)

    expected = ToolHost(harness.scenarios.tools(), meter=Meter()).call("list_tables", {})
    assert context_after_tool(harness) == expected.content()
    assert harness.decisions.calls == []
    assert "context_pruned" not in harness.event_types()


# ---------------------------------------------------------------- 决策模式与后端不可用


def test_shadow_d7_is_asked_and_recorded_but_nothing_is_archived(tmp_path: Path) -> None:
    points = DecisionPoints.load().with_mode("D7", "shadow")
    harness = harness_at(tmp_path, query_then_answer(), points=points)

    harness.agent.handle(REQUEST, pruning=True)

    context = context_after_tool(harness)
    assert WARMUP in context and "[已存档" not in context
    # 规则兜底照常：重复行由代码折叠
    assert context.count(REPEATED) == 1
    rows = d7_rows(harness)
    assert rows and {row.mode for row in rows} == {"shadow"}
    assert any(not row.passed for row in rows)
    [pruned] = events_of(harness, "context_pruned")
    assert pruned["archived"] == [] and pruned["asked"] == len(rows)


def test_off_d7_only_applies_the_rules(tmp_path: Path) -> None:
    points = DecisionPoints.load().with_mode("D7", "off")
    harness = harness_at(tmp_path, query_then_answer(), points=points)

    harness.agent.handle(REQUEST, pruning=True)

    context = context_after_tool(harness)
    assert WARMUP in context and "[已存档" not in context
    assert context.count(REPEATED) == 1
    assert harness.decisions.calls == [] and d7_rows(harness) == []


def test_when_jev_keeps_every_chunk_the_output_is_unchanged_but_reported(
    tmp_path: Path,
) -> None:
    sql = "SELECT * FROM orders LIMIT 200"
    harness = harness_at(
        tmp_path,
        [call_tool("query_sql", {"sql": sql}), answer("好的")],
        decisions=ScriptedDecisions.permissive(),
    )

    harness.agent.handle(REQUEST, pruning=True)

    raw = ToolHost(harness.scenarios.tools(), meter=Meter()).call("query_sql", {"sql": sql})
    assert len(raw.content()) > 4000
    assert context_after_tool(harness) == raw.content()
    [pruned] = events_of(harness, "context_pruned")
    assert pruned["asked"] == len(harness.decisions.calls) > 0
    assert (pruned["archived"], pruned["folded_lines"], pruned["saved_tokens"]) == ([], 0, 0)
    assert pruned["pruned_chars"] == pruned["original_chars"]


def test_unavailable_jev_keeps_every_chunk(tmp_path: Path) -> None:
    def down(state: Mapping[str, Any], questions: Sequence[Question]) -> dict[str, AnswerSpec]:
        raise DecisionError("TypeSafe 调用失败：连接超时")

    harness = harness_at(tmp_path, query_then_answer(), decisions=ScriptedDecisions(default=down))

    result = harness.agent.handle(REQUEST, pruning=True)

    context = context_after_tool(harness)
    assert WARMUP in context and ERROR_LINE in context and "[已存档" not in context
    assert result.outcome.answer == "明细如上。"


# ---------------------------------------------------------------- 界面开关（HTTP）


def test_the_pruning_switch_turns_pruning_on_for_the_next_request(tmp_path: Path) -> None:
    harness = harness_at(tmp_path, [*query_then_answer(), *query_then_answer()])
    service = DemoService(
        lambda: DemoRuntime(agent=harness.agent, events=harness.bus, scenarios=harness.scenarios),
        now=lambda: FIXED_NOW,
    )
    client = TestClient(create_app(Settings(heartbeat_interval_seconds=0.02), service=service))

    assert client.get("/api/switches").json() == {"fast_path": True, "pruning": False}
    with event_stream(client) as messages:
        assert client.post("/api/requests", json={"text": REQUEST.text}).status_code == 202
        before = read_until_idle(messages)
        switched = client.put("/api/switches", json={"pruning": True}).json()
        assert switched == {"fast_path": True, "pruning": True}
        assert client.post("/api/requests", json={"text": REQUEST.text}).status_code == 202
        after = read_until_idle(messages)

    assert not any(e["type"] == "context_pruned" for e in before)
    [pruned] = [e["data"] for e in after if e["type"] == "context_pruned"]
    assert pruned["archived"] and pruned["saved_tokens"] > 0
    assert client.put("/api/switches", json={"fast_path": False}).json() == {
        "fast_path": False,
        "pruning": True,
    }
    assert client.post("/api/reset").json()["cursor"] == 0
    assert client.get("/api/switches").json() == {"fast_path": True, "pruning": False}
    service.close()
