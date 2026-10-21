"""HTTP/SSE seam：用 FastAPI 测试客户端提交请求、读事件流，验证事件顺序与格式、
忙碌时拒绝新请求。HabitAgent 用真实组装，只替换大模型、决策后端和时间。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from habit_agent.agent import Request
from habit_agent.app import create_app
from habit_agent.demo_service import DemoRuntime, DemoService, RuntimeUnavailable
from habit_agent.event_schema import EventEnvelope, validate_event
from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.settings import Settings
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import ScriptedDecisions, noul
from tests.support.fake_llm import Step, answer
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import FIXED_NOW, AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, s1_skill

FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
FIRST_BODY = {"text": "统计华东区9月的销售额，做成表格", "scenario": "s1", "truth": FIRST}
SECOND: dict[str, Any] = {
    "dept": "华南",
    "month": "2026-08",
    "metric": "订单数",
    "output_format": "图表",
}
SECOND_BODY = {"text": "请把华南部门8月的订单数整理成图表", "scenario": "s1", "truth": SECOND}

HEARTBEAT_SECONDS = 0.02
MAX_HEARTBEATS = 500
"""读流时最多容忍的心跳数（约 10 秒），防止期望的事件一直不来时测试卡死。"""


def make_client(harness: AgentHarness) -> tuple[TestClient, DemoService]:
    service = DemoService(
        lambda: DemoRuntime(agent=harness.agent, events=harness.bus), now=lambda: FIXED_NOW
    )
    app = create_app(Settings(heartbeat_interval_seconds=HEARTBEAT_SECONDS), service=service)
    return TestClient(app), service


@contextmanager
def event_stream(client: TestClient) -> Iterator[Iterator[tuple[str, str | None, dict[str, Any]]]]:
    """逐条产出 (SSE 事件名, id, JSON 载荷)。"""
    with client.stream("GET", "/api/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        def messages() -> Iterator[tuple[str, str | None, dict[str, Any]]]:
            name: str | None = None
            event_id: str | None = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("id: "):
                    event_id = line.removeprefix("id: ")
                elif line.startswith("data: "):
                    assert name is not None
                    yield name, event_id, json.loads(line.removeprefix("data: "))
                    name, event_id = None, None

        yield messages()


def read_until_idle(
    messages: Iterator[tuple[str, str | None, dict[str, Any]]], *, idle_count: int = 1
) -> list[dict[str, Any]]:
    """读到第 `idle_count` 次"空闲"为止，返回业务事件（不含心跳），并校验格式。"""
    envelopes: list[dict[str, Any]] = []
    heartbeats = 0
    for name, event_id, payload in messages:
        if name == "heartbeat":
            heartbeats += 1
            assert heartbeats < MAX_HEARTBEATS, f"等不到请求结束，已收到 {envelopes}"
            continue
        envelope = EventEnvelope.model_validate(payload, strict=True)
        assert name == envelope.type
        assert event_id == str(envelope.seq)
        validate_event(envelope.type, envelope.data)
        envelopes.append(payload)
        if envelope.type == "busy_changed" and not envelope.data["busy"]:
            idle_count -= 1
            if idle_count == 0:
                return envelopes
    raise AssertionError("事件流提前结束")


def types(envelopes: Sequence[dict[str, Any]]) -> list[str]:
    return [envelope["type"] for envelope in envelopes]


class Gate:
    """让 Fake 大模型的某一步停在那里，直到测试放行。"""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.release = threading.Event()

    def hold(self, step: Step) -> Callable[[Sequence[ChatMessage]], LLMResponse]:
        def held(messages: Sequence[ChatMessage]) -> LLMResponse:
            self.reached.set()
            assert self.release.wait(10), "测试没有放行"
            return step if isinstance(step, LLMResponse) else step(messages)

        return held


# ---------------------------------------------------------------- 事件顺序与格式


def test_cold_start_streams_request_steps_result_metrics_then_learning(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory([*s1_cold_start_script(FIRST), forge_reply(s1_skill(FIRST))])
    client, _ = make_client(harness)

    with event_stream(client) as messages:
        response = client.post("/api/requests", json=FIRST_BODY)
        assert response.status_code == 202
        assert response.json() == {"accepted": True}
        envelopes = read_until_idle(messages)

    order = types(envelopes)
    assert order[0] == "busy_changed" and envelopes[0]["data"] == {
        "busy": True,
        "activity": "request",
        "request_id": None,
        "error": None,
    }
    assert order[1] == "request_received"
    assert envelopes[1]["data"]["text"] == FIRST_BODY["text"]
    metrics = order.index("metrics_updated")
    assert set(order[2:metrics]) == {"llm_step", "tool_step"}
    assert order[2] == "llm_step"
    assert envelopes[metrics]["data"]["path"] == "slow"
    # 结果（计量）之后才是技能工坊；工坊开始时忙碌原因切换为"学习中"
    assert order[metrics + 1 : metrics + 3] == ["forge_started", "busy_changed"]
    assert envelopes[metrics + 2]["data"]["activity"] == "forge"
    assert order[-3:] == ["skill_admitted", "forge_finished", "busy_changed"]
    assert envelopes[-1]["data"] == {
        "busy": False,
        "activity": None,
        "request_id": "req_0001",
        "error": None,
    }
    assert [envelope["seq"] for envelope in envelopes] == list(range(1, len(envelopes) + 1))
    assert {envelope["ts"] for envelope in envelopes} == {"2026-10-21T09:30:00.000+00:00"}
    request_ids = {e["data"]["request_id"] for e in envelopes if e["type"] != "busy_changed"}
    assert request_ids == {"req_0001"}


def test_fast_hit_streams_decisions_params_script_then_metrics(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(
        [*s1_cold_start_script(FIRST), forge_reply(s1_skill(FIRST))],
        decisions=ScriptedDecisions(
            [{"D5": noul(0.9)}, match(S1_SKILL_NAME), enums(SECOND), verified()]
        ),
    )
    harness.agent.handle(Request(text=FIRST_BODY["text"], scenario="s1", truth=FIRST))
    client, _ = make_client(harness)

    with event_stream(client) as messages:
        assert client.post("/api/requests", json=SECOND_BODY).status_code == 202
        envelopes = read_until_idle(messages)

    order = types(envelopes)
    assert order[:3] == ["busy_changed", "request_received", "decision_made"]
    decisions = [e["data"]["decision_id"] for e in envelopes if e["type"] == "decision_made"]
    assert decisions[0] == "D1.skill.match" and decisions[-1] == "D4.result.verify"
    script = order.index("script_started")
    assert "param_filled" in order[:script]
    assert order[script + 1] == "script_finished"
    assert order[-2:] == ["metrics_updated", "busy_changed"]
    assert envelopes[-2]["data"]["path"] == "fast_hit"
    assert "llm_step" not in order


def test_a_new_subscriber_first_receives_the_history(harness_factory: HarnessFactory) -> None:
    harness = harness_factory([answer("好的")])
    client, service = make_client(harness)

    assert client.post("/api/requests", json={"text": "你好"}).status_code == 202
    assert service.wait_idle(10)
    with event_stream(client) as messages:
        envelopes = read_until_idle(messages)

    assert types(envelopes) == [
        "busy_changed",
        "request_received",
        "llm_step",
        "metrics_updated",
        "busy_changed",
    ]


# ---------------------------------------------------------------- 忙碌


def test_submit_while_handling_a_request_is_rejected_as_busy(
    harness_factory: HarnessFactory,
) -> None:
    gate = Gate()
    harness = harness_factory([gate.hold(answer("第一条")), answer("第三条")])
    client, service = make_client(harness)

    assert client.post("/api/requests", json={"text": "第一条"}).status_code == 202
    assert gate.reached.wait(10)
    busy = client.post("/api/requests", json={"text": "第二条"})
    assert busy.status_code == 409
    assert busy.json()["error"] == "busy"
    assert busy.json()["activity"] == "request"

    gate.release.set()
    assert service.wait_idle(10)
    assert client.post("/api/requests", json={"text": "第三条"}).status_code == 202
    assert service.wait_idle(10)
    with event_stream(client) as messages:
        envelopes = read_until_idle(messages, idle_count=2)
    texts = [e["data"]["text"] for e in envelopes if e["type"] == "request_received"]
    assert texts == ["第一条", "第三条"]  # 被拒绝的请求没有进入中间件


def test_submit_while_the_skill_forge_works_is_rejected_as_busy(
    harness_factory: HarnessFactory,
) -> None:
    gate = Gate()
    harness = harness_factory(
        [*s1_cold_start_script(FIRST), gate.hold(forge_reply(s1_skill(FIRST)))]
    )
    client, service = make_client(harness)

    assert client.post("/api/requests", json=FIRST_BODY).status_code == 202
    assert gate.reached.wait(10)
    busy = client.post("/api/requests", json=SECOND_BODY)
    assert busy.status_code == 409
    assert busy.json()["activity"] == "forge"
    assert "学习" in busy.json()["message"]

    gate.release.set()
    assert service.wait_idle(10)
    assert harness.library.skill_names() == [S1_SKILL_NAME]


def test_a_failing_request_ends_busy_with_an_error_and_accepts_the_next(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory([])  # 脚本为空：第一次调用大模型就抛错
    client, service = make_client(harness)

    assert client.post("/api/requests", json={"text": "会失败"}).status_code == 202
    assert service.wait_idle(10)
    with event_stream(client) as messages:
        envelopes = read_until_idle(messages)
    last = envelopes[-1]["data"]
    assert last["busy"] is False and last["request_id"] == "req_0001"
    assert "脚本已用完" in last["error"]

    harness.llm.steps.append(answer("好的"))
    assert client.post("/api/requests", json={"text": "再来"}).status_code == 202
    assert service.wait_idle(10)


# ---------------------------------------------------------------- 输入与依赖


def test_blank_text_is_rejected(harness_factory: HarnessFactory) -> None:
    client, _ = make_client(harness_factory([]))
    assert client.post("/api/requests", json={"text": "   "}).status_code == 422


def test_unavailable_runtime_returns_503_and_stays_idle() -> None:
    def broken() -> DemoRuntime:
        raise RuntimeUnavailable("缺少 DEEPSEEK_API_KEY")

    service = DemoService(broken, now=lambda: FIXED_NOW)
    client = TestClient(create_app(Settings(heartbeat_interval_seconds=0.01), service=service))

    response = client.post("/api/requests", json={"text": "你好"})
    assert response.status_code == 503
    assert response.json() == {"error": "unavailable", "message": "缺少 DEEPSEEK_API_KEY"}
    assert service.busy_state() == {
        "busy": False,
        "activity": None,
        "request_id": None,
        "error": None,
    }


def test_truth_needs_a_scenario(harness_factory: HarnessFactory) -> None:
    client, _ = make_client(harness_factory([]))
    response = client.post("/api/requests", json={"text": "x", "truth": {"dept": "华东"}})
    assert response.status_code == 422
