"""HTTP seam：技能库面板和技能进化区域读取的技能列表、版本时间线和两个版本之间的 diff。

数据全部来自技能库本身（每个技能的 meta.json 与 `versions/v<N>/` 快照，都在技能库自己的
git 仓库里），接口不另存任何东西。请求经演示服务的 HTTP 接口真实执行：S1 场景（含环境
变化）、执行器、技能库、检查器都是真实实现，只替换大模型、决策后端和时间。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi.testclient import TestClient

from habit_agent.app import create_app
from habit_agent.demo_service import DemoRuntime, DemoService
from habit_agent.settings import AgentConfig, Settings
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, noul
from tests.support.fake_llm import Step
from tests.support.fast_path_steps import enums, match, verified
from tests.support.harness import FIXED_NOW, AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    S1_SKILL_NAME,
    forge_reply,
    narrow_script,
    renamed_script,
    s1_skill,
    upgrade_reply,
)

SKILL = S1_SKILL_NAME
NOW = FIXED_NOW.isoformat()
PITFALL = "orders 表的金额字段已改名为 total_amount，查询前以 describe_table 的结果为准。"
FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
SECOND: dict[str, Any] = {
    "dept": "华南",
    "month": "2026-08",
    "metric": "销售额",
    "output_format": "图表",
}
THIRD: dict[str, Any] = {
    "dept": "华北",
    "month": "2026-07",
    "metric": "客单价",
    "output_format": "表格",
}
BODIES = [
    {"text": "统计华东区9月的销售额，做成表格", "scenario": "s1", "truth": FIRST},
    {"text": "请把华南部门8月的销售额整理成图表", "scenario": "s1", "truth": SECOND},
    {"text": "统计华北区7月的客单价，做成表格", "scenario": "s1", "truth": THIRD},
]
RENAME = {"scenario": "s1", "change": "rename_amount"}


def make_client(harness: AgentHarness) -> tuple[TestClient, DemoService]:
    service = DemoService(
        lambda: DemoRuntime(
            agent=harness.agent,
            events=harness.bus,
            scenarios=harness.scenarios,
            library=harness.library,
        ),
        now=lambda: FIXED_NOW,
    )
    app = create_app(Settings(heartbeat_interval_seconds=0.02), service=service)
    return TestClient(app), service


def run_requests(
    client: TestClient, service: DemoService, bodies: Sequence[dict[str, Any]]
) -> None:
    for body in bodies:
        assert client.post("/api/requests", json=body).status_code == 202
        assert service.wait_idle(timeout=30)


def get(client: TestClient, path: str, status: int = 200) -> dict[str, Any]:
    response = client.get(path)
    assert response.status_code == status, response.json()
    return response.json()


def repaired(
    harness_factory: HarnessFactory, upgrade: Sequence[Step], *more: DecisionStep, **kw: Any
) -> AgentHarness:
    """冷启动学会 v1 → 金额字段改名 → 第二条请求：快通道 exec_error，慢通道完成后修复。"""
    return harness_factory(
        [
            *s1_cold_start_script(FIRST),
            forge_reply(s1_skill(FIRST)),
            *s1_cold_start_script(SECOND, amount_column="total_amount"),
            *upgrade,
        ],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}, match(SKILL), enums(SECOND), *more]),
        **kw,
    )


def test_an_empty_library_lists_no_skills(harness_factory: HarnessFactory) -> None:
    client, _ = make_client(harness_factory([]))

    assert get(client, "/api/skills") == {"skills": []}
    assert get(client, f"/api/skills/{SKILL}/history", 404)["error"] == "unknown_skill"


def test_skills_history_and_diff_follow_a_repair(harness_factory: HarnessFactory) -> None:
    harness = repaired(
        harness_factory,
        [upgrade_reply(s1_skill(SECOND, script=renamed_script()), pitfall=PITFALL)],
        match(SKILL),
        enums(THIRD),
        verified(),
    )
    client, service = make_client(harness)

    run_requests(client, service, BODIES[:1])
    [learned] = get(client, "/api/skills")["skills"]
    assert learned == {
        "name": SKILL,
        "version": 1,
        "status": "active",
        "versions": [1],
        "when_to_use": s1_skill(FIRST)["when_to_use"],
        "matched": 0,
        "succeeded": 0,
        "exec_error": 0,
        "verify_failed": 0,
        "utility": None,
        "last_used": None,
        "needs_review": False,
        "cases": 1,
    }

    assert client.post("/api/env-changes", json=RENAME).status_code == 200
    run_requests(client, service, BODIES[1:])

    [skill] = get(client, "/api/skills")["skills"]
    # 第二条执行出错（修复出 v2），第三条命中 v2 并成功
    assert {key: skill[key] for key in ("version", "status", "versions", "cases")} == {
        "version": 2,
        "status": "active",
        "versions": [1, 2],
        "cases": 2,
    }
    assert (skill["matched"], skill["succeeded"], skill["exec_error"]) == (2, 1, 1)
    assert skill["utility"] == 0.5 and skill["last_used"] == NOW

    history = get(client, f"/api/skills/{SKILL}/history")
    assert {key: history[key] for key in ("name", "version", "status", "versions")} == {
        "name": SKILL,
        "version": 2,
        "status": "active",
        "versions": [1, 2],
    }
    assert [
        (e["kind"], e["version"], e["operation"], e["source_trace"]) for e in history["history"]
    ] == [("admitted", 1, "distill", "trace_0001"), ("upgraded", 2, "repair", "trace_0003")]
    # trace_0002 是快通道那次失败的执行，trace_0003 是慢通道随后的成功轨迹
    assert history["history"][1]["at"] == NOW

    diff = get(client, f"/api/skills/{SKILL}/diff")  # 默认：上一个版本 → 当前版本
    assert (diff["name"], diff["from_version"], diff["to_version"]) == (SKILL, 1, 2)
    files = {item["path"]: item for item in diff["files"]}
    assert [path for path, item in files.items() if item["changed"]] == [
        "SKILL.md",
        "run.py",
        "tests/cases.jsonl",
    ]
    assert files["params.schema.json"]["diff"] == ""
    script = files["run.py"]["diff"]
    assert script.startswith("--- v1/run.py\n+++ v2/run.py\n")
    assert "-" in script and "+" in script and "total_amount" in script
    removed = [
        line for line in script.splitlines() if line.startswith("-") and not line.startswith("---")
    ]
    added = [
        line for line in script.splitlines() if line.startswith("+") and not line.startswith("+++")
    ]
    assert any("amount" in line and "total_amount" not in line for line in removed)
    assert any("total_amount" in line for line in added)
    assert PITFALL in files["SKILL.md"]["diff"]
    assert '"dept": "华南"' in files["tests/cases.jsonl"]["diff"]

    explicit = get(client, f"/api/skills/{SKILL}/diff?from_version=1&to_version=2")
    assert explicit == diff
    assert get(client, f"/api/skills/{SKILL}/diff?from_version=1&to_version=3", 404)["error"] == (
        "unknown_version"
    )
    assert get(client, "/api/skills/nope/diff", 404)["error"] == "unknown_skill"

    current = get(client, f"/api/skills/{SKILL}/files")  # 默认：当前版本
    assert {key: current[key] for key in ("name", "version", "current_version", "versions")} == {
        "name": SKILL,
        "version": 2,
        "current_version": 2,
        "versions": [1, 2],
    }
    contents = {item["path"]: item["content"] for item in current["files"]}
    assert list(contents) == ["SKILL.md", "params.schema.json", "run.py", "tests/cases.jsonl"]
    assert "total_amount" in contents["run.py"] and PITFALL in contents["SKILL.md"]
    assert "## v1 · 归纳" in current["changelog"] and "## v2 · 修复" in current["changelog"]
    first = get(client, f"/api/skills/{SKILL}/files?version=1")
    first_script = next(item["content"] for item in first["files"] if item["path"] == "run.py")
    assert first["version"] == 1 and "total_amount" not in first_script
    assert get(client, f"/api/skills/{SKILL}/files?version=3", 404)["error"] == "unknown_version"
    assert get(client, "/api/skills/nope/files", 404)["error"] == "unknown_skill"


def test_a_repair_stopped_by_the_ratchet_shows_in_the_history_only(
    harness_factory: HarnessFactory,
) -> None:
    only_south = s1_skill(SECOND, script=narrow_script("华南").replace("amount", "total_amount"))
    harness = repaired(
        harness_factory, [upgrade_reply(only_south)], config=AgentConfig(forge_max_retries=0)
    )
    client, service = make_client(harness)

    run_requests(client, service, BODIES[:1])
    assert client.post("/api/env-changes", json=RENAME).status_code == 200
    run_requests(client, service, BODIES[1:2])

    [skill] = get(client, "/api/skills")["skills"]
    assert (skill["version"], skill["versions"], skill["cases"]) == (1, [1], 1)
    history = get(client, f"/api/skills/{SKILL}/history")["history"]
    assert [(e["kind"], e["version"], e["operation"]) for e in history] == [
        ("admitted", 1, "distill"),
        ("rejected", 1, "repair"),
    ]
    assert history[1]["summary"] == "新版本没有通过验证，保持 v1 不变"
    assert any("回归用例 1" in error for error in history[1]["errors"])
    # 只有一个版本时没有可比较的上一个版本
    assert get(client, f"/api/skills/{SKILL}/diff", 404)["error"] == "unknown_version"
