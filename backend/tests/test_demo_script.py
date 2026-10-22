"""HTTP/SSE seam：按剧本驱动演示服务，验证回合 1–5 的事件顺序、反问交互、环境操作、
快通道开关和重置。

HabitAgent 用真实组装（S1 场景与环境变化、技能库、执行器、检查器），只替换大模型、决策
后端和时间。剧本用仓库里真正演示用的 `demo_script.yaml`，Fake 的回答按剧本里的真实参数编排。
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from habit_agent.agent import Request
from habit_agent.app import create_app
from habit_agent.demo_runtime import reset_demo_workdir
from habit_agent.demo_script import (
    AnswerStep,
    DemoScript,
    RequestStep,
    Round,
    load_demo_script,
)
from habit_agent.demo_service import DemoRuntime, DemoService
from habit_agent.llm import LLMResponse
from habit_agent.settings import Settings
from tests.conftest import HarnessFactory
from tests.support.demo_client import (
    Messages,
    event_stream,
    read_until_idle,
    read_until_type,
    types,
)
from tests.support.fake_decisions import ScriptedDecisions, noul
from tests.support.fake_llm import Step, answer, call_tool
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import FIXED_NOW, AgentHarness, build_harness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    S1_SKILL_NAME,
    forge_reply,
    renamed_script,
    s1_skill,
    upgrade_reply,
)

SCRIPT = load_demo_script()
STEPS = [step for _, step in SCRIPT.steps()]
HEARTBEAT_SECONDS = 0.02
SKILL = S1_SKILL_NAME


def truth(index: int) -> dict[str, Any]:
    step = STEPS[index]
    assert isinstance(step, RequestStep) and step.truth is not None
    return step.truth


def make_client(
    factory: Callable[[], DemoRuntime],
    *,
    script: DemoScript | None = SCRIPT,
    reset_environment: Callable[[], str | None] = lambda: None,
    clarification_timeout: float = 10.0,
) -> tuple[TestClient, DemoService]:
    service = DemoService(
        factory,
        script=script,
        reset_environment=reset_environment,
        clarification_timeout=clarification_timeout,
        now=lambda: FIXED_NOW,
    )
    app = create_app(Settings(heartbeat_interval_seconds=HEARTBEAT_SECONDS), service=service)
    return TestClient(app), service


def runtime_of(harness: AgentHarness) -> Callable[[], DemoRuntime]:
    return lambda: DemoRuntime(agent=harness.agent, events=harness.bus, scenarios=harness.scenarios)


def next_step(client: TestClient, text: str | None = None) -> dict[str, Any]:
    response = client.post("/api/script/next", json={"text": text} if text else None)
    assert response.status_code == 200, response.json()
    return response.json()


def story(envelopes: list[dict[str, Any]]) -> list[str]:
    """把事件流缩成观众看到的情节：路径、学习结果、反问、环境变化。"""
    lines: list[str] = []
    for envelope in envelopes:
        data = envelope["data"]
        match envelope["type"]:
            case "metrics_updated":
                reason = data["fallback_reason"]
                lines.append(data["path"] + (f":{reason}" if reason else ""))
            case "skill_admitted":
                lines.append(f"admitted v{data['version']}")
            case "skill_upgraded":
                lines.append(f"{data['operation']} v{data['version']}")
            case "clarification_asked":
                lines.append(f"asked {data['source']}")
            case "clarification_answered":
                lines.append(f"answered {data['answer']}")
            case "env_changed":
                lines.append(f"env {data['change_id']}")
            case _:
                pass
    return lines


# ---------------------------------------------------------------- 剧本：回合 1–5


def rounds_harness(harness_factory: HarnessFactory) -> AgentHarness:
    """Fake 大模型和决策后端按回合 1–5 编排；两份脚本都必须恰好用完。"""
    t1, t2, t4, t5, t6 = truth(0), truth(1), truth(3), truth(6), truth(7)
    llm: list[Step] = [
        # 回合 1：冷启动，慢通道 6 轮 → 归纳
        *s1_cold_start_script(t1),
        forge_reply(s1_skill(t1)),
        # 回合 3：陷阱被前置条件拦下，慢通道直接回答（不判卷，不学习）
        answer("华东区 9 月销售额 52,163.49 元，华南区 48,010.20 元。"),
        # 回合 4：参数填充模型也没能确定部门和交付格式
        answer('{"dept": null, "output_format": null}'),
        # 回合 5：字段改名后慢通道按新字段名完成 → 修复
        *s1_cold_start_script(t5, amount_column="total_amount"),
        upgrade_reply(s1_skill(t5, script=renamed_script())),
    ]
    decisions = ScriptedDecisions(
        [
            {"D5": noul(0.9)},
            *(match(SKILL), enums(t2), verified()),
            match(SKILL, failing={0: 0.05}),
            *(match(SKILL), enums(t4, dept=0.4, output_format=0.4), enums(t4), verified()),
            *(match(SKILL), enums(t5)),
            *(match(SKILL), enums(t6), verified()),
        ]
    )
    return harness_factory(llm, decisions=decisions)


def test_the_script_drives_rounds_1_to_5_through_http(harness_factory: HarnessFactory) -> None:
    harness = rounds_harness(harness_factory)
    client, _ = make_client(runtime_of(harness))

    with event_stream(client) as messages:
        envelopes: list[dict[str, Any]] = []

        def step_until_idle() -> list[dict[str, Any]]:
            next_step(client)
            got = read_until_idle(messages)
            envelopes.extend(got)
            return got

        cold = step_until_idle()  # 回合 1
        assert "forge_started" in types(cold)
        decided = [e["data"]["decision_id"] for e in cold if e["type"] == "decision_made"]
        assert [d.split(".")[0] for d in decided] == ["D5"]  # 技能库为空，不进快通道
        hit = step_until_idle()  # 回合 2
        assert "llm_step" not in types(hit)
        trap = step_until_idle()  # 回合 3
        [fallback] = [e["data"] for e in trap if e["type"] == "fallback"]
        assert fallback["reason"] == "precondition_failed"
        assert "forge_started" not in types(trap)

        # 回合 4：请求在工作线程里停在反问上，界面拿到问题后用剧本预填的回答继续
        state = next_step(client)
        assert STEPS[state["cursor"]].kind == "answer"
        waiting = read_until_type(messages, "clarification_asked")
        envelopes.extend(waiting)
        asked = waiting[-1]["data"]
        assert asked["source"] == "fast_path" and asked["params"] == ["dept", "output_format"]
        prefilled = STEPS[state["cursor"]]
        assert isinstance(prefilled, AnswerStep)
        next_step(client)
        clarified = read_until_idle(messages)
        envelopes.extend(clarified)
        [answered] = [e["data"] for e in clarified if e["type"] == "clarification_answered"]
        assert answered["answer"] == prefilled.text

        # 回合 5：环境操作是剧本的一步，之后的请求触发修复，再一条命中 v2
        next_step(client)
        envelopes.extend(read_until_type(messages, "env_changed"))
        step_until_idle()
        final = step_until_idle()

    assert story(envelopes) == [
        "slow",
        "admitted v1",
        "fast_hit",
        "fast_fallback:precondition_failed",
        "asked fast_path",
        f"answered {prefilled.text}",
        "fast_hit",
        "env rename_amount",
        "fast_fallback:exec_error",
        "repair v2",
        "fast_hit",
    ]
    [started] = [e["data"] for e in final if e["type"] == "script_started"]
    assert started["version"] == 2
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    assert harness.library.get(SKILL).version == 2
    assert client.get("/api/script").json()["done"] is True
    assert client.post("/api/script/next").json()["error"] == "script_done"


def test_the_script_lists_rounds_1_to_5_without_exposing_the_truth() -> None:
    client, _ = make_client(lambda: (_ for _ in ()).throw(AssertionError("不该创建运行时")))

    state = client.get("/api/script").json()

    assert [r["id"] for r in state["rounds"]] == [1, 2, 3, 4, 5]
    assert [r["title"] for r in state["rounds"]] == ["冷启动", "命中", "陷阱", "缺参数", "进化"]
    assert (state["cursor"], state["total"], state["done"]) == (0, len(STEPS), False)
    kinds = [step["kind"] for r in state["rounds"] for step in r["steps"]]
    assert kinds == [
        "request",
        "request",
        "request",
        "request",
        "answer",
        "env",
        "request",
        "request",
    ]
    assert [step["index"] for r in state["rounds"] for step in r["steps"]] == list(
        range(len(STEPS))
    )
    assert "truth" not in str(state)
    env = state["rounds"][4]["steps"][0]
    assert (env["scenario"], env["change"]) == ("s1", "rename_amount")


# ---------------------------------------------------------------- 剧本：步骤的约束

ANSWER_ONLY = DemoScript(
    title="t",
    rounds=(Round(id=1, title="r", goal="g", steps=(AnswerStep(kind="answer", text="华东"),)),),
)


def test_an_answer_step_needs_a_pending_question_and_can_be_skipped(
    harness_factory: HarnessFactory,
) -> None:
    client, _ = make_client(runtime_of(harness_factory([])), script=ANSWER_ONLY)

    rejected = client.post("/api/script/next")
    assert rejected.status_code == 409 and rejected.json()["error"] == "no_clarification"
    assert client.get("/api/script").json()["cursor"] == 0

    assert client.post("/api/script/skip").json()["done"] is True
    assert client.post("/api/script/skip").status_code == 409


def test_a_rejected_request_step_does_not_advance_the_script(
    harness_factory: HarnessFactory,
) -> None:
    release = threading.Event()

    def held(_: Any) -> LLMResponse:
        assert release.wait(10)
        return answer("好的")

    harness = harness_factory([held])
    client, service = make_client(runtime_of(harness))

    assert next_step(client)["cursor"] == 1
    busy = client.post("/api/script/next")
    assert busy.status_code == 409 and busy.json()["error"] == "busy"
    assert client.get("/api/script").json()["cursor"] == 1
    release.set()
    assert service.wait_idle(10)


def test_an_edited_request_replaces_the_prefilled_text(harness_factory: HarnessFactory) -> None:
    client, service = make_client(runtime_of(harness_factory([answer("好的")])))

    next_step(client, text="  统计华东区9月的订单数  ")
    assert service.wait_idle(10)

    with event_stream(client) as messages:
        envelopes = read_until_idle(messages)
    [received] = [e["data"] for e in envelopes if e["type"] == "request_received"]
    assert received["text"] == "统计华东区9月的订单数"


# ---------------------------------------------------------------- 反问：界面输入回答方

ASK = "请问是哪个部门？"


def asking_harness(harness_factory: HarnessFactory) -> AgentHarness:
    """技能库为空：慢通道模型先调 ask_user，拿到结果（回答或错误）后直接回答。"""
    return harness_factory([call_tool("ask_user", {"question": ASK}), answer("好的")])


def ask_user_result(envelopes: list[dict[str, Any]]) -> dict[str, Any]:
    [step] = [e["data"] for e in envelopes if e["type"] == "tool_step"]
    assert step["tool"] == "ask_user"
    return step


def wait_for_question(client: TestClient, messages: Messages) -> dict[str, Any]:
    assert client.post("/api/requests", json={"text": "统计9月的销售额"}).status_code == 202
    return read_until_type(messages, "clarification_asked")[-1]["data"]


def test_the_slow_path_waits_for_an_answer_typed_in_the_ui(
    harness_factory: HarnessFactory,
) -> None:
    client, _ = make_client(runtime_of(asking_harness(harness_factory)))

    with event_stream(client) as messages:
        asked = wait_for_question(client, messages)
        assert (asked["source"], asked["question"]) == ("slow_path", ASK)
        assert client.post("/api/clarification", json={"text": " 华东 "}).status_code == 200
        envelopes = read_until_idle(messages)

    [answered] = [e["data"] for e in envelopes if e["type"] == "clarification_answered"]
    assert answered["answer"] == "华东"
    assert ask_user_result(envelopes)["ok"] is True
    assert envelopes[-1]["data"]["error"] is None


def test_cancelling_a_question_lets_the_request_continue_without_an_answer(
    harness_factory: HarnessFactory,
) -> None:
    client, _ = make_client(runtime_of(asking_harness(harness_factory)))

    with event_stream(client) as messages:
        wait_for_question(client, messages)
        assert client.post("/api/clarification/cancel").status_code == 200
        envelopes = read_until_idle(messages)

    assert "clarification_answered" not in types(envelopes)
    result = ask_user_result(envelopes)
    assert result["ok"] is False and "取消" in result["error"]
    assert [e["data"]["path"] for e in envelopes if e["type"] == "metrics_updated"] == ["slow"]


def test_an_unanswered_question_times_out(harness_factory: HarnessFactory) -> None:
    client, _ = make_client(runtime_of(asking_harness(harness_factory)), clarification_timeout=0.05)

    with event_stream(client) as messages:
        wait_for_question(client, messages)
        envelopes = read_until_idle(messages)

    assert "clarification_answered" not in types(envelopes)
    result = ask_user_result(envelopes)
    assert result["ok"] is False and "没有拿到回答" in result["error"]
    late = client.post("/api/clarification", json={"text": "华东"})
    assert late.status_code == 409 and late.json()["error"] == "no_clarification"


def test_answering_when_nothing_is_asked_is_rejected(harness_factory: HarnessFactory) -> None:
    client, _ = make_client(runtime_of(harness_factory([])))

    assert client.post("/api/clarification", json={"text": "华东"}).status_code == 409
    assert client.post("/api/clarification/cancel").status_code == 409
    assert client.post("/api/clarification", json={"text": "  "}).status_code == 422


# ---------------------------------------------------------------- 环境操作


def test_an_env_change_is_applied_once_and_streamed(harness_factory: HarnessFactory) -> None:
    harness = harness_factory([])
    client, _ = make_client(runtime_of(harness))
    body = {"scenario": "s1", "change": "rename_amount"}

    with event_stream(client) as messages:
        first = client.post("/api/env-changes", json=body)
        second = client.post("/api/env-changes", json=body)
        envelopes = read_until_type(messages, "env_changed") + read_until_type(
            messages, "env_changed"
        )

    assert first.status_code == 200 and first.json()["applied"] is True
    assert second.status_code == 200
    assert [e["data"]["changed"] for e in envelopes] == [True, False]
    assert "total_amount" in envelopes[0]["data"]["title"]
    assert [change.applied for change in harness.s1.env_changes()] == [True]
    unknown = client.post("/api/env-changes", json={"scenario": "s1", "change": "nope"})
    assert unknown.status_code == 404
    assert (
        client.post("/api/env-changes", json={"scenario": "s9", "change": "x"}).status_code == 404
    )


# ---------------------------------------------------------------- 快通道开关


def test_with_the_fast_path_switched_off_a_known_request_takes_the_slow_path_and_is_not_learned(
    harness_factory: HarnessFactory,
) -> None:
    t1, t2 = truth(0), truth(1)
    harness = harness_factory(
        [*s1_cold_start_script(t1), forge_reply(s1_skill(t1)), *s1_cold_start_script(t2)],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}]),
    )
    harness.agent.handle(Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=t1))
    client, _ = make_client(runtime_of(harness))

    assert client.get("/api/switches").json() == {"fast_path": True, "pruning": False}
    assert client.put("/api/switches", json={"fast_path": False}).json() == {
        "fast_path": False,
        "pruning": False,
    }
    with event_stream(client) as messages:
        body = {"text": "统计华南区8月的销售额，做成表格", "scenario": "s1", "truth": t2}
        assert client.post("/api/requests", json=body).status_code == 202
        envelopes = read_until_idle(messages)

    order = types(envelopes)
    assert "decision_made" not in order and "forge_started" not in order
    assert [e["data"]["path"] for e in envelopes if e["type"] == "metrics_updated"] == ["slow"]
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


# ---------------------------------------------------------------- 重置


def test_reset_starts_a_fresh_environment_and_rewinds_the_script(tmp_path: Path) -> None:
    built: list[AgentHarness] = []
    counter = itertools.count(1)

    def factory() -> DemoRuntime:
        harness = build_harness(tmp_path / f"agent{next(counter)}", [answer("好的")])
        built.append(harness)
        return runtime_of(harness)()

    client, service = make_client(factory, reset_environment=lambda: "demo-archive/x")
    next_step(client)
    assert service.wait_idle(10)
    client.put("/api/switches", json={"fast_path": False})

    state = client.post("/api/reset").json()

    assert (state["cursor"], state["done"]) == (0, False)
    assert client.get("/api/switches").json() == {"fast_path": True, "pruning": False}
    with event_stream(client) as messages:
        [reset] = read_until_type(messages, "demo_reset")
        assert reset["data"] == {"archived_to": "demo-archive/x"}
        next_step(client)
        envelopes = read_until_idle(messages)
    [received] = [e["data"] for e in envelopes if e["type"] == "request_received"]
    assert received["request_id"] == "req_0001"  # 新的运行时，从第一条请求重新编号
    assert len(built) == 2


def test_reset_is_rejected_while_busy(harness_factory: HarnessFactory) -> None:
    release = threading.Event()

    def held(_: Any) -> LLMResponse:
        assert release.wait(10)
        return answer("好的")

    client, service = make_client(runtime_of(harness_factory([held])))
    next_step(client)
    response = client.post("/api/reset")
    assert response.status_code == 409 and response.json()["activity"] == "request"
    release.set()
    assert service.wait_idle(10)
    assert client.get("/api/script").json()["cursor"] == 1


def test_resetting_the_demo_workdir_archives_it(tmp_path: Path) -> None:
    settings = Settings(runtime_dir=tmp_path)
    now = lambda: datetime(2026, 10, 21, 9, 30, tzinfo=UTC)  # noqa: E731

    assert reset_demo_workdir(settings, now=now) is None
    for expected in ("demo-archive/20261021-093000", "demo-archive/20261021-093000-2"):
        (tmp_path / "demo" / "skills").mkdir(parents=True)
        (tmp_path / "demo" / "skills" / "marker").write_text("x", encoding="utf-8")
        assert reset_demo_workdir(settings, now=now) == expected
        assert not (tmp_path / "demo").exists()
        assert (tmp_path / expected / "skills" / "marker").is_file()
