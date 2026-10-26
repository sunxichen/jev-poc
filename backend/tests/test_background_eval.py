"""HTTP/SSE seam：后台评测（回合 6）。

通过演示服务的 HTTP 接口启动后台评测、读事件流里的 eval_* 事件、取报告，并验证评测运行时
交互式演示照常可用。HabitAgent、技能库、技能工坊、执行器、S1 场景、检查器、评测运行与报告
都是真实实现；只替换大模型、决策后端和时间：两组各有自己的 Fake 和假时钟（两组在不同线程里
同时跑）。

手算口径同 test_eval_run：慢通道每步 1000 输入 / 50 输出 token、100 ms，冷启动 6 步；技能工坊
每次 6000 / 1800 token、20000 ms；Jev 每次 300 输入 token、250 ms。单价：两个模型输入 100、
输出 200（元 / 百万 token），Jev 输入 5 美元按汇率 2 换成 10 元。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from habit_agent import eval_service
from habit_agent.app import create_app
from habit_agent.decision import DecisionPoints
from habit_agent.demo_service import DemoRuntime, DemoService, RuntimeUnavailable
from habit_agent.eval_service import BackgroundEval, PreparedEval
from habit_agent.evals import (
    EvalCase,
    EvalRun,
    EvalRunner,
    EvalSet,
    EvalSetHeader,
    LaneBackends,
    ModelPrice,
    Pricing,
    build_report,
)
from habit_agent.evals.report import REPORT_FORMAT
from habit_agent.evals.runner import Lane, OnCase
from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.scenarios import CaseKind
from habit_agent.scenarios.registry import REGISTERED
from habit_agent.settings import AgentConfig, Settings
from tests.conftest import HarnessFactory
from tests.support.demo_client import event_stream, read_until, read_until_idle, read_until_type
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, noul
from tests.support.fake_llm import FakeClock, ScriptedLLM, Step, answer
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import FIXED_NOW, AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, s1_skill

PRICING = Pricing(
    models={
        "deepseek-flash": ModelPrice(input_per_m=100, cached_input_per_m=10, output_per_m=200),
        "deepseek-v4-pro": ModelPrice(input_per_m=100, cached_input_per_m=10, output_per_m=200),
    },
    jev_input_usd_per_m=5,
    usd_cny_rate=2,
    source="测试单价",
)
A = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}
B = {"dept": "华南", "month": "2026-08", "metric": "订单数", "output_format": "图表"}
CASES: list[tuple[CaseKind, str, dict[str, Any]]] = [
    ("normal", "统计华东区9月的销售额，做成表格", A),
    ("normal", "请把华南部门8月的订单数整理成图表", B),
    ("trap", "对比华东和华南9月的销售额，做成表格", {"trap": "compare"}),
]
REFUSAL = "这个请求超出了单部门单月统计的范围。"
RUN_ID = "tiny-20261021-093000"
HEARTBEAT_SECONDS = 0.02


def fast_llm() -> list[Step]:
    return [*s1_cold_start_script(A), forge_reply(s1_skill(A)), answer(REFUSAL)]


def fast_decisions() -> list[DecisionStep]:
    return [{"D5": noul(0.9)}, match(S1_SKILL_NAME), enums(B), verified(), no_match()]


def baseline_llm() -> list[Step]:
    return [*s1_cold_start_script(A), *s1_cold_start_script(B), answer(REFUSAL)]


def write_set(
    sets_dir: Path, cases: Sequence[tuple[CaseKind, str, dict[str, Any]]] = CASES
) -> None:
    built = tuple(
        EvalCase(
            index=i,
            id=f"c{i:03d}",
            scenario="s1",
            kind=kind,
            request=text,
            template=text,
            truth=truth,
            checkable=kind in ("normal", "missing_param"),
        )
        for i, (kind, text, truth) in enumerate(cases, start=1)
    )
    kinds: dict[str, int] = {}
    for case in built:
        kinds[case.kind] = kinds.get(case.kind, 0) + 1
    header = EvalSetHeader(
        name="tiny",
        seed=0,
        today=FIXED_NOW.date().isoformat(),
        total=len(built),
        mix={"s1": len(built)},
        requested_mix={"s1": 1},
        kinds=kinds,
        kind_ratios={},
        leading_normals=2,
        rewrite_model=None,
    )
    EvalSet(header=header, cases=built).dump(sets_dir / "tiny.jsonl")


@dataclass
class Backends:
    """两组各自的 Fake 大模型、Fake Jev 和假时钟。"""

    llm: dict[Lane, list[Step]]
    decisions: dict[Lane, list[DecisionStep]]
    built: dict[Lane, tuple[ScriptedLLM, ScriptedDecisions]] = field(default_factory=dict)
    closed: int = 0

    def factory(self, on_case: OnCase) -> PreparedEval:
        lanes: dict[Lane, LaneBackends] = {}
        for lane in ("fast", "baseline"):
            clock = FakeClock()
            llm = ScriptedLLM(list(self.llm[lane]), clock=clock)
            decisions = ScriptedDecisions(list(self.decisions[lane]), clock=clock)
            self.built[lane] = (llm, decisions)
            lanes[lane] = LaneBackends(llm=llm, decision_backend=decisions, clock=clock)
        runner = EvalRunner(
            llm=lanes["fast"].llm,
            decision_backend=lanes["fast"].decision_backend,
            scenario_factories=REGISTERED,
            config=AgentConfig(forge_max_retries=0),
            points=DecisionPoints.load(),
            now=lambda: FIXED_NOW,
            on_case=on_case,
            lane_backends=lanes.__getitem__,
        )

        def close() -> None:
            self.closed += 1

        return PreparedEval(runner=runner, close=close)

    def all_used(self) -> bool:
        return all(llm.remaining == 0 and d.remaining == 0 for llm, d in self.built.values())


def default_backends() -> Backends:
    return Backends(
        llm={"fast": fast_llm(), "baseline": baseline_llm()},
        decisions={"fast": fast_decisions(), "baseline": []},
    )


@dataclass
class Setup:
    client: TestClient
    service: DemoService
    evals: BackgroundEval
    harness: AgentHarness
    runs_dir: Path


def make_setup(
    tmp_path: Path,
    harness: AgentHarness,
    factory: Callable[[OnCase], PreparedEval],
    *,
    featured: str | None = None,
) -> Setup:
    sets_dir = tmp_path / "sets"
    if not sets_dir.exists():
        write_set(sets_dir)
    runs_dir = tmp_path / "evals"
    service = DemoService(
        lambda: DemoRuntime(agent=harness.agent, events=harness.bus), now=lambda: FIXED_NOW
    )
    evals = BackgroundEval(
        factory,
        sets_dir=sets_dir,
        runs_dir=runs_dir,
        publish=service.publish,
        pricing=PRICING,
        now=lambda: FIXED_NOW,
    )
    app = create_app(
        Settings(heartbeat_interval_seconds=HEARTBEAT_SECONDS, featured_eval_run=featured),
        service=service,
        evals=evals,
    )
    return Setup(TestClient(app), service, evals, harness, runs_dir)


def eval_events(envelopes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in envelopes if e["type"].startswith("eval_")]


def progress(envelopes: Sequence[dict[str, Any]], lane: str) -> list[dict[str, Any]]:
    return [
        e["data"] for e in envelopes if e["type"] == "eval_progress" and e["data"]["lane"] == lane
    ]


def until_eval_finished(messages: Iterator[Any]) -> list[dict[str, Any]]:
    return read_until(messages, lambda e: e["type"] == "eval_finished")


@pytest.fixture
def finished(
    tmp_path: Path, harness_factory: HarnessFactory
) -> tuple[Setup, Backends, list[dict[str, Any]]]:
    """用默认评测集跑完一次后台评测，返回事件流里收到的全部业务事件。"""
    backends = default_backends()
    setup = make_setup(tmp_path, harness_factory([]), backends.factory)
    with event_stream(setup.client) as messages:
        response = setup.client.post("/api/evals")
        assert response.status_code == 202, response.text
        envelopes = until_eval_finished(messages)
    assert setup.evals.wait(10)
    return setup, backends, envelopes


# ---------------------------------------------------------------- 启动、进度、报告


def test_background_eval_streams_progress_per_case_then_the_report_summary(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
) -> None:
    setup, backends, envelopes = finished
    events = eval_events(envelopes)
    assert backends.all_used() and backends.closed == 1

    started = events[0]
    assert started["type"] == "eval_started"
    assert started["data"] == {
        "run_id": RUN_ID,
        "eval_set": "tiny",
        "total": 3,
        "lanes": ["fast", "baseline"],
        "kinds": {"normal": 2, "trap": 1},
        "env_changes": [],
        "limit": None,
    }
    assert [e["type"] for e in events[1:-1]] == ["eval_progress"] * 6
    assert events[-1]["type"] == "eval_finished"

    fast, baseline = progress(envelopes, "fast"), progress(envelopes, "baseline")
    assert [(p["done"], p["total"], p["index"], p["path"], p["verdict"]) for p in fast] == [
        (1, 3, 1, "slow", "pass"),
        (2, 3, 2, "fast_hit", "pass"),
        (3, 3, 3, "fast_fallback", None),
    ]
    assert [p["fallback_reason"] for p in fast] == [None, None, "no_match"]
    assert [(p["index"], p["path"], p["verdict"]) for p in baseline] == [
        (1, "slow", "pass"),
        (2, "slow", "pass"),
        (3, "slow", None),
    ]
    # 单次成本：#1 6 步慢通道；#2 3 次 Jev；#3 1 次 Jev + 1 步慢通道
    assert [
        (p["cost"]["llm_tokens"], p["cost"]["jev_input_tokens"], p["cost"]["ms"]) for p in fast
    ] == [
        (6300, 0, 600),
        (0, 900, 750),
        (1050, 300, 350),
    ]
    # 第 1 条之后学习：D5 一次 Jev（300 token、250 ms）+ forge 7800 token、20000 ms
    assert fast[0]["forge"] == {
        "operation": "distill",
        "outcome": "admitted",
        "skill": S1_SKILL_NAME,
        "version": 1,
        "llm_tokens": 7800,
        "jev_input_tokens": 300,
        "ms": 20250,
        "cny": pytest.approx(0.963),
    }
    # 累计总账（含学习）：金额 1.623 1.632 1.745；token 14100 14100 15150；耗时 20850 21600 21950
    assert [
        (p["cumulative"]["cny"], p["cumulative"]["llm_tokens"], p["cumulative"]["ms"]) for p in fast
    ] == [
        (pytest.approx(1.623), 14100, 20850),
        (pytest.approx(1.632), 14100, 21600),
        (pytest.approx(1.745), 15150, 21950),
    ]
    assert fast[-1]["cumulative"]["learning_ms"] == 20250
    assert fast[-1]["cumulative"]["learning_llm_tokens"] == 7800
    assert fast[-1]["cumulative"]["jev_input_tokens"] == 300 + 900 + 300
    assert [
        (p["cumulative"]["cny"], p["cumulative"]["llm_tokens"], p["cumulative"]["ms"])
        for p in baseline
    ] == [
        (pytest.approx(0.66), 6300, 600),
        (pytest.approx(1.32), 12600, 1200),
        (pytest.approx(1.43), 13650, 1300),
    ]
    # 汇总随进度更新：同类请求 2 条命中 1 条；陷阱 1 条被拒
    assert [p["summary"]["hit_rate"] for p in fast] == [0.0, 0.5, 0.5]
    assert fast[-1]["summary"]["trap_rejection_rate"] == 1.0
    assert fast[-1]["summary"]["mismatch_rate"] == 0.0

    finished_data = events[-1]["data"]
    assert finished_data["status"] == "finished" and finished_data["error"] is None
    summary = finished_data["summary"]
    # 学习成本在 3 条内追不回来：三个口径都没有回本
    assert summary["break_even"] == {"cny": None, "llm_tokens": None, "ms": None}
    assert [lane["lane"] for lane in summary["lanes"]] == ["fast", "baseline"]
    assert summary["lanes"][0]["total"] == fast[-1]["cumulative"]
    targets = {t["metric"]: (t["actual"], t["met"]) for t in summary["targets"]}
    assert targets["hit_rate"] == (0.5, False)
    assert targets["trap_rejection_rate"] == (1.0, True)
    assert targets["success_rate"] == (1.0, True)

    current = setup.client.get("/api/evals/current").json()
    assert current["status"] == "finished"
    assert current["done"] == {"fast": 3, "baseline": 3}

    report = setup.client.get(f"/api/evals/runs/{RUN_ID}/report")
    assert report.status_code == 200
    expected = build_report(EvalRun.load(setup.runs_dir / RUN_ID), PRICING)
    assert report.json() == json.loads(json.dumps(expected, ensure_ascii=False))
    markdown = setup.client.get(f"/api/evals/runs/{RUN_ID}/report.md")
    assert markdown.status_code == 200
    assert markdown.text.startswith("# 评测报告：tiny")
    # 3 条内都没收回学习投入；token 和费用按命中 #2 的节省推算还要 1 条命中，耗时推算不出
    assert (
        "| r1 | 大模型 token | 7,800 | 6,300（到第 3 条） | 未收回 | 6,300 | 约 1 条（推算） |"
        in markdown.text
    )
    assert (
        "| r1 | 耗时 | 20.2 秒 | -0.4 秒（到第 3 条） | 未收回 | -0.1 秒 "
        "| 推算不出（命中没有节省） |" in markdown.text
    )


def test_eval_uses_its_own_skill_library_and_leaves_the_demo_untouched(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
) -> None:
    setup, _, _ = finished
    out = setup.runs_dir / RUN_ID
    assert [p.parent.name for p in (out / "fast-r1" / "skills").glob("*/SKILL.md")] == [
        S1_SKILL_NAME
    ]
    assert not any((out / "baseline-r1" / "skills").glob("*/SKILL.md"))
    assert setup.harness.library.skill_names() == []
    assert setup.harness.events == []


def test_report_with_an_old_price_table_is_recomputed_offline(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
) -> None:
    """旧运行的报告还是按美元单价表写的：取报告时按当前单价表从逐条结果重算，不调用模型。"""
    setup, backends, _ = finished
    out = setup.runs_dir / RUN_ID
    stale = json.loads((out / "report.json").read_text(encoding="utf-8"))
    stale["pricing"] = {"unit": "USD / 1M tokens"}
    (out / "report.json").write_text(json.dumps(stale), encoding="utf-8")
    (out / "report.md").write_text("# 旧报告 $0.0100", encoding="utf-8")

    report = setup.client.get(f"/api/evals/runs/{RUN_ID}/report").json()

    assert report["pricing"] == PRICING.to_dict()
    assert report["lanes"][0]["summary"]["total"]["cny"] == pytest.approx(1.745)
    markdown = setup.client.get(f"/api/evals/runs/{RUN_ID}/report.md").text
    assert markdown.startswith("# 评测报告：tiny") and "$" not in markdown
    # 最后一条的累计请求账 ¥0.782、累计学习账 ¥0.963
    assert "| ¥0.7820 | ¥0.9630 |" in markdown
    assert backends.all_used()


def test_report_in_an_older_format_is_rebuilt_offline(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
) -> None:
    """单价表没变、但报告是两本账之前的格式（总账写"其中学习"）：取报告时按新格式重算。"""
    setup, backends, _ = finished
    out = setup.runs_dir / RUN_ID
    stale = json.loads((out / "report.json").read_text(encoding="utf-8"))
    del stale["format"]
    (out / "report.json").write_text(json.dumps(stale), encoding="utf-8")
    (out / "report.md").write_text("# 旧报告 总账（其中学习）", encoding="utf-8")

    report = setup.client.get(f"/api/evals/runs/{RUN_ID}/report").json()

    assert report["format"] == REPORT_FORMAT
    assert "recovery" in report["repeats"][0]["comparison"]
    markdown = setup.client.get(f"/api/evals/runs/{RUN_ID}/report.md").text
    assert "## 学习投入回收点" in markdown and "其中学习" not in markdown
    assert backends.all_used()


def test_sets_lists_the_frozen_eval_sets_with_the_default_first(
    tmp_path: Path, harness_factory: HarnessFactory
) -> None:
    setup = make_setup(tmp_path, harness_factory([]), default_backends().factory)
    assert setup.client.get("/api/evals/sets").json() == [
        {
            "name": "tiny",
            "total": 3,
            "kinds": {"normal": 2, "trap": 1},
            "mix": {"s1": 3},
            "env_changes": 0,
            "default": True,
        }
    ]
    assert setup.client.get("/api/evals/current").json() == {"status": "idle"}


# ---------------------------------------------------------------- 与交互式演示并存


class Gate:
    def __init__(self) -> None:
        self.reached = threading.Event()
        self.release = threading.Event()

    def hold(self, step: Step) -> Callable[[Sequence[ChatMessage]], LLMResponse]:
        def held(messages: Sequence[ChatMessage]) -> LLMResponse:
            self.reached.set()
            assert self.release.wait(10), "测试没有放行"
            return step if isinstance(step, LLMResponse) else step(messages)

        return held


def test_the_interactive_demo_keeps_working_while_the_eval_runs(
    tmp_path: Path, harness_factory: HarnessFactory
) -> None:
    gate = Gate()
    first, *rest = fast_llm()
    backends = Backends(
        llm={"fast": [gate.hold(first), *rest], "baseline": baseline_llm()},
        decisions={"fast": fast_decisions(), "baseline": []},
    )
    setup = make_setup(
        tmp_path, harness_factory([answer("你好，有什么可以帮你？")]), backends.factory
    )
    client = setup.client

    assert client.post("/api/evals", json={"set": "tiny"}).status_code == 202
    assert gate.reached.wait(10)

    # 评测在跑：交互式请求照常处理，忙碌状态只属于交互式演示
    with event_stream(client) as messages:
        assert client.post("/api/requests", json={"text": "你好"}).status_code == 202
        envelopes = read_until_idle(messages)
    demo = [e for e in envelopes if not e["type"].startswith("eval_")]
    assert [e["type"] for e in demo][-3:] == ["llm_step", "metrics_updated", "busy_changed"]
    assert setup.harness.library.skill_names() == []

    # 重复启动：拒绝，并带回进行中的那次运行
    again = client.post("/api/evals", json={"set": "tiny"})
    assert again.status_code == 409
    assert again.json()["error"] == "eval_running"
    assert again.json()["run"]["run_id"] == RUN_ID
    assert again.json()["run"]["status"] == "running"
    assert client.get("/api/evals/current").json()["status"] == "running"
    assert client.get(f"/api/evals/runs/{RUN_ID}/report").status_code == 409

    gate.release.set()
    assert setup.evals.wait(10)
    assert client.get("/api/evals/current").json()["status"] == "finished"
    assert backends.all_used()


def test_reset_keeps_the_eval_events_in_the_history(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
) -> None:
    setup, _, _ = finished
    assert setup.client.post("/api/reset").status_code == 200

    with event_stream(setup.client) as messages:
        envelopes = read_until_type(messages, "demo_reset")
    assert [e["type"] for e in envelopes] == [
        "eval_started",
        *["eval_progress"] * 6,
        "eval_finished",
        "demo_reset",
    ]


# ---------------------------------------------------------------- 读回已完成的运行


def test_a_finished_run_loads_back_as_the_same_progress_records(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
    tmp_path: Path,
    harness_factory: HarnessFactory,
) -> None:
    _, _, envelopes = finished
    # 换一个服务实例（相当于重启后读备份结果）
    restarted = make_setup(tmp_path, harness_factory([]), default_backends().factory)

    runs = restarted.client.get("/api/evals/runs").json()
    assert [(r["run_id"], r["status"], r["done"]) for r in runs] == [
        (RUN_ID, "finished", {"fast": 3, "baseline": 3})
    ]
    snapshot = restarted.client.get(f"/api/evals/runs/{RUN_ID}").json()

    events = eval_events(envelopes)
    assert snapshot["started"] == events[0]["data"]
    assert snapshot["status"] == "finished"
    live = [e["data"] for e in events if e["type"] == "eval_progress"]
    order = {"fast": 0, "baseline": 1}
    assert snapshot["progress"] == sorted(live, key=lambda p: (p["index"], order[p["lane"]]))
    assert snapshot["summary"] == events[-1]["data"]["summary"]
    assert restarted.client.get("/api/evals/runs/nope").status_code == 404
    assert restarted.client.get("/api/evals/runs/..%2Fsets").status_code == 404


def test_the_featured_run_is_marked_in_the_list(
    finished: tuple[Setup, Backends, list[dict[str, Any]]],
    tmp_path: Path,
    harness_factory: HarnessFactory,
) -> None:
    restarted = make_setup(
        tmp_path, harness_factory([]), default_backends().factory, featured=RUN_ID
    )
    assert [
        (r["run_id"], r["featured"]) for r in restarted.client.get("/api/evals/runs").json()
    ] == [(RUN_ID, True)]
    other = make_setup(tmp_path, harness_factory([]), default_backends().factory, featured="nope")
    assert [r["featured"] for r in other.client.get("/api/evals/runs").json()] == [False]


# ---------------------------------------------------------------- 参数与失败


def test_limit_runs_only_the_first_cases(tmp_path: Path, harness_factory: HarnessFactory) -> None:
    backends = Backends(
        llm={
            "fast": [*s1_cold_start_script(A), forge_reply(s1_skill(A))],
            "baseline": s1_cold_start_script(A),
        },
        decisions={"fast": [{"D5": noul(0.9)}], "baseline": []},
    )
    setup = make_setup(tmp_path, harness_factory([]), backends.factory)

    with event_stream(setup.client) as messages:
        response = setup.client.post("/api/evals", json={"set": "tiny", "limit": 1})
        assert response.status_code == 202
        assert response.json()["run_id"] == "tiny-n1-20261021-093000"
        envelopes = until_eval_finished(messages)

    started = eval_events(envelopes)[0]["data"]
    assert (started["total"], started["limit"]) == (1, 1)
    steps = [e["data"] for e in eval_events(envelopes)[1:-1]]
    assert [(p["lane"], p["done"], p["total"]) for p in steps] in (
        [("fast", 1, 1), ("baseline", 1, 1)],
        [("baseline", 1, 1), ("fast", 1, 1)],
    )
    assert backends.all_used()
    snapshot = setup.client.get("/api/evals/runs/tiny-n1-20261021-093000").json()
    assert snapshot["started"]["limit"] == 1


def test_bad_start_requests_are_rejected(tmp_path: Path, harness_factory: HarnessFactory) -> None:
    setup = make_setup(tmp_path, harness_factory([]), default_backends().factory)
    unknown = setup.client.post("/api/evals", json={"set": "nope"})
    assert unknown.status_code == 404
    assert "nope" in unknown.json()["message"]
    assert setup.client.post("/api/evals", json={"limit": 0}).status_code == 422
    assert setup.client.get("/api/evals/current").json() == {"status": "idle"}


def test_unavailable_eval_runtime_returns_503(
    tmp_path: Path, harness_factory: HarnessFactory
) -> None:
    def broken(on_case: OnCase) -> PreparedEval:
        raise RuntimeUnavailable("缺少 TYPESAFE_API_KEY")

    setup = make_setup(tmp_path, harness_factory([]), broken)
    response = setup.client.post("/api/evals")
    assert response.status_code == 503
    assert response.json() == {"error": "unavailable", "message": "缺少 TYPESAFE_API_KEY"}
    assert setup.client.get("/api/evals/current").json() == {"status": "idle"}


def test_an_unexpected_error_in_one_case_is_contained_and_the_run_finishes(
    tmp_path: Path, harness_factory: HarnessFactory
) -> None:
    """一条用例的意外错误记为 path=error 并照常推送，评测跑完（不再拖垮整个运行）。"""
    # 快通道组的脚本只够前两条（冷启动 + 学习、命中），第 3 条陷阱回退慢通道时 Fake 抛错
    backends = Backends(
        llm={
            "fast": [*s1_cold_start_script(A), forge_reply(s1_skill(A))],
            "baseline": baseline_llm(),
        },
        decisions={"fast": fast_decisions(), "baseline": []},
    )
    setup = make_setup(tmp_path, harness_factory([]), backends.factory)

    with event_stream(setup.client) as messages:
        assert setup.client.post("/api/evals").status_code == 202
        envelopes = until_eval_finished(messages)

    fast = progress(envelopes, "fast")
    assert [(p["index"], p["path"]) for p in fast] == [(1, "slow"), (2, "fast_hit"), (3, "error")]
    assert "脚本已用完" in fast[-1]["error"]
    finished_data = eval_events(envelopes)[-1]["data"]
    assert finished_data["status"] == "finished"
    assert [lane["summary"]["cases"] for lane in finished_data["summary"]["lanes"]] == [3, 3]
    assert backends.closed == 1
    assert setup.client.get(f"/api/evals/runs/{RUN_ID}/report.md").status_code == 200


def test_a_failing_eval_finishes_as_failed_with_the_cases_done_so_far(
    tmp_path: Path, harness_factory: HarnessFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """运行级别的失败（报告第一次写出失败）：状态 failed，仍按已完成的用例补一份部分报告。"""
    original = eval_service.write_report
    attempts = 0

    def flaky(run: Any, out_dir: Path, pricing: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("磁盘满了")
        return original(run, out_dir, pricing)

    monkeypatch.setattr(eval_service, "write_report", flaky)
    backends = default_backends()
    setup = make_setup(tmp_path, harness_factory([]), backends.factory)

    with event_stream(setup.client) as messages:
        assert setup.client.post("/api/evals").status_code == 202
        envelopes = until_eval_finished(messages)

    finished_data = eval_events(envelopes)[-1]["data"]
    assert finished_data["status"] == "failed"
    assert "磁盘满了" in finished_data["error"]
    assert [lane["summary"]["cases"] for lane in finished_data["summary"]["lanes"]] == [3, 3]
    assert backends.closed == 1
    assert setup.client.get("/api/evals/current").json()["status"] == "failed"
    runs = setup.client.get("/api/evals/runs").json()
    assert runs[0]["status"] == "failed"
    report = setup.client.get(f"/api/evals/runs/{RUN_ID}/report.md")
    assert report.status_code == 200
