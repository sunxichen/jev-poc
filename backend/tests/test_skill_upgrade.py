"""HabitAgent 主入口 seam：修复、合并与棘轮，以及技能库的版本历史和 diff。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；S1 场景（含环境
变化）、执行器、技能库仓库、检查器都用真实实现。修复与合并产出的新版本能否成为当前
版本，取决于它在沙箱里重放全部回归用例时检查器是否都判 pass。
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from habit_agent.agent import Request
from habit_agent.library import HistoryEntry
from habit_agent.scenarios.s1_report import RENAME_AMOUNT
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, choice, noul
from tests.support.fake_llm import Step
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import FIXED_NOW, AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    S1_SKILL_NAME,
    S1_SKILL_SCRIPT,
    SALES_TABLE_SCRIPT,
    SALES_TABLE_SKILL_NAME,
    forge_reply,
    narrow_script,
    renamed_script,
    s1_skill,
    sales_table_skill,
    upgrade_reply,
)

SKILL = S1_SKILL_NAME
FIRST: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
FIRST_REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=FIRST)
SECOND: dict[str, Any] = {
    "dept": "华南",
    "month": "2026-08",
    "metric": "销售额",
    "output_format": "图表",
}
SECOND_REQUEST = Request(text="请把华南部门8月的销售额整理成图表", scenario="s1", truth=SECOND)
THIRD: dict[str, Any] = {
    "dept": "华北",
    "month": "2026-07",
    "metric": "客单价",
    "output_format": "表格",
}
THIRD_REQUEST = Request(text="统计华北区7月的客单价，做成表格", scenario="s1", truth=THIRD)
NOW = FIXED_NOW.isoformat()
PITFALL = "orders 表的金额字段已改名为 total_amount，查询前以 describe_table 的结果为准。"


def git(root: Path, *args: str) -> list[str]:
    completed = subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )
    return completed.stdout.splitlines()


def events(harness: AgentHarness, type_: str) -> list[dict[str, Any]]:
    return [event.data for event in harness.events if event.type == type_]


def learned(
    harness_factory: HarnessFactory,
    llm_after: Sequence[Step],
    decisions_after: Sequence[DecisionStep],
    *,
    skill: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentHarness:
    """第一条请求冷启动并归纳出 v1；之后的大模型和决策脚本按给出的顺序消耗。"""
    harness = harness_factory(
        s1_cold_start_script(FIRST) + [forge_reply(skill or s1_skill(FIRST)), *llm_after],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}, *decisions_after]),
        **kwargs,
    )
    first = harness.agent.handle(FIRST_REQUEST)
    assert first.forge is not None and first.forge.outcome == "admitted"
    harness.events.clear()
    return harness


def after_env_change(
    harness_factory: HarnessFactory, repair_replies: Sequence[Step], *more: DecisionStep
) -> AgentHarness:
    """v1 入库 → 金额字段改名 → 第二条请求：快通道 exec_error，慢通道按新字段名完成。"""
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND, amount_column="total_amount"), *repair_replies],
        [match(SKILL), enums(SECOND), *more],
    )
    harness.s1.apply_env_change(RENAME_AMOUNT)
    return harness


def repaired_skill() -> dict[str, Any]:
    return s1_skill(SECOND, script=renamed_script())


# ---------------------------------------------------------------- 修复


def test_env_change_repairs_the_skill_and_the_next_request_hits_v2(
    harness_factory: HarnessFactory,
) -> None:
    harness = after_env_change(
        harness_factory,
        [upgrade_reply(repaired_skill(), pitfall=PITFALL)],
        match(SKILL),
        enums(THIRD),
        verified(),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert (result.path, result.fallback_reason) == ("fast_fallback", "exec_error")
    assert result.fast is not None and result.fast.detail is not None
    assert "amount" in result.fast.detail
    assert result.check is not None
    assert result.check.passed, result.check.reasons
    forge = result.forge
    assert forge is not None
    assert (forge.operation, forge.outcome, forge.previous_version) == ("repair", "upgraded", 1)
    assert forge.skill is not None and forge.skill.version == 2
    assert [attempt.passed for attempt in forge.attempts] == [True]

    current = harness.library.get(SKILL)
    assert current.version == 2 and current.status == "active"
    assert current.script == renamed_script()
    assert [case.truth for case in current.cases] == [FIRST, SECOND]
    assert [case.source_trace for case in current.cases] == [
        "trace_0001",
        result.trace.trace_id,
    ]
    assert current.source_traces == ("trace_0001", result.trace.trace_id)
    assert PITFALL in current.pitfalls and "v2（修复" in current.pitfalls
    assert harness.library.versions(SKILL) == [1, 2]
    assert harness.library.read_version(SKILL, 1).script == S1_SKILL_SCRIPT
    meta = harness.library.meta(SKILL)
    assert meta["current_version"] == 2
    assert meta["stats"]["exec_error"] == 1 and meta["stats"]["recent"] == []
    changelog = (harness.library.root / SKILL / "CHANGELOG.md").read_text("utf-8")
    assert f"## v2 · 修复 · {NOW}" in changelog
    assert f"已知坑：{PITFALL}" in changelog

    [upgraded] = events(harness, "skill_upgraded")
    assert upgraded["operation"] == "repair"
    assert (upgraded["from_version"], upgraded["version"], upgraded["cases"]) == (1, 2, 2)
    assert upgraded["pitfall"] == PITFALL
    assert harness.event_types()[-1] == "forge_finished"
    assert harness.events[-1].data["outcome"] == "upgraded"
    # 修复不问 D5 / D6：只用了快通道的两次决策调用
    assert harness.decisions.questions_asked().count("D5") == 1

    # 修复的提示里有当前技能、失败上下文和新轨迹
    repair_request = harness.llm.requests[-1]
    assert repair_request.model.name == "deepseek-v4-pro"
    prompt = repair_request.messages[-1].content or ""
    assert S1_SKILL_SCRIPT.strip() in prompt
    assert "exec_error" in prompt and "no such column: amount" in prompt
    assert "total_amount" in prompt  # 新轨迹里按新字段名查询
    assert "回归用例" in prompt and '"dept": "华东"' in prompt
    system = repair_request.messages[0].content or ""
    assert "泛化" in system and "regression_params" in system and "def run(params, sdk)" in system

    harness.events.clear()
    nxt = harness.agent.handle(THIRD_REQUEST)

    assert nxt.path == "fast_hit"
    assert nxt.fast is not None and nxt.fast.skill_version == 2
    assert nxt.check is not None
    assert nxt.check.passed, nxt.check.reasons
    assert events(harness, "script_started")[0]["version"] == 2
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


def test_verify_failed_also_triggers_a_repair_with_the_script_summary(
    harness_factory: HarnessFactory,
) -> None:
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), upgrade_reply(s1_skill(SECOND))],
        [match(SKILL), enums(SECOND), verified(0.2)],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.fallback_reason == "verify_failed"
    assert result.forge is not None and result.forge.operation == "repair"
    assert result.forge.outcome == "upgraded"
    prompt = harness.llm.requests[-1].messages[-1].content or ""
    assert "verify_failed" in prompt and "Computed 销售额 for 华南 in 2026-08" in prompt


def test_a_repair_reenables_a_disabled_skill(harness_factory: HarnessFactory) -> None:
    failing = [match(SKILL), enums(SECOND), verified(0.2)]
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), forge_reply("{}")] * 3
        + [*s1_cold_start_script(SECOND), upgrade_reply(s1_skill(SECOND))],
        failing * 4,
        config=AgentConfig(forge_max_retries=0),
    )

    for _ in range(3):
        result = harness.agent.handle(SECOND_REQUEST)
        assert result.forge is not None and result.forge.outcome == "rejected"
    result = harness.agent.handle(SECOND_REQUEST)

    assert result.fast is not None and result.fast.usage is not None
    assert result.fast.usage.disabled_now  # 第 4 次失败触发停用规则
    assert result.forge is not None and result.forge.outcome == "upgraded"
    meta = harness.library.meta(SKILL)
    assert (meta["status"], meta["current_version"]) == ("active", 2)
    assert "disabled_reason" not in meta
    assert meta["stats"]["recent"] == [] and meta["stats"]["verify_failed"] == 4
    assert [entry.kind for entry in harness.library.history(SKILL)] == [
        "admitted",
        "rejected",
        "rejected",
        "rejected",
        "disabled",
        "upgraded",
    ]
    changelog = (harness.library.root / SKILL / "CHANGELOG.md").read_text("utf-8")
    assert "停用后修复，重新启用为 active" in changelog
    assert harness.library.active_names() == [SKILL]


# ---------------------------------------------------------------- 棘轮


def test_new_version_failing_regression_keeps_v1(harness_factory: HarnessFactory) -> None:
    only_south = s1_skill(SECOND, script=narrow_script("华南").replace("amount", "total_amount"))
    harness = after_env_change(harness_factory, [upgrade_reply(only_south)] * 3)
    head_before = git(harness.library.root, "rev-parse", "HEAD")

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.fallback_reason == "exec_error"
    assert result.check is not None and result.check.passed
    forge = result.forge
    assert forge is not None
    assert (forge.operation, forge.outcome, forge.skill) == ("repair", "rejected", None)
    assert len(forge.attempts) == 3 and not any(a.passed for a in forge.attempts)
    assert any("回归用例 1（来源 trace_0001）" in error for error in forge.attempts[-1].errors)
    assert any("KeyError" in error for error in forge.attempts[-1].errors)
    assert harness.llm.remaining == 0

    current = harness.library.get(SKILL)
    assert current.version == 1
    assert current.script == S1_SKILL_SCRIPT
    assert len(current.cases) == 1
    assert harness.library.versions(SKILL) == [1]
    assert not (harness.library.root / SKILL / "versions" / "v2").exists()
    assert harness.library.meta(SKILL)["current_version"] == 1
    assert harness.library.history(SKILL)[-1].kind == "rejected"
    log = git(harness.library.root, "log", "--format=%s")
    assert log[0] == f"keep {SKILL} v1 (repair from {result.trace.trace_id} failed verification)"
    assert not any(line.startswith("upgrade") for line in log)
    assert git(harness.library.root, "rev-parse", "HEAD") != head_before
    changelog = (harness.library.root / SKILL / "CHANGELOG.md").read_text("utf-8")
    assert "## 修复未通过" in changelog and "保持 v1 不变" in changelog

    [rejected] = events(harness, "skill_rejected")
    assert (rejected["operation"], rejected["kept_version"], rejected["attempts"]) == (
        "repair",
        1,
        3,
    )
    assert "skill_upgraded" not in harness.event_types()
    regression_steps = [
        data for data in events(harness, "forge_step") if data["stage"] == "regression"
    ]
    assert [(step["passed"], step["total"]) for step in regression_steps] == [(1, 2)] * 3
    # 重试时带着上一次没通过的回归用例
    retry = harness.llm.requests[-1].messages[-1].content or ""
    assert "回归用例 1" in retry


# ---------------------------------------------------------------- 合并


def test_d6_merge_upgrades_the_target_and_adds_a_regression_case(
    harness_factory: HarnessFactory,
) -> None:
    narrow_case = {"dept": "华东", "month": "2026-09"}
    general = s1_skill(SECOND, name=SALES_TABLE_SKILL_NAME)
    summary = "把指标和交付格式做成参数，支持三种指标和表格 / 图表"
    harness = learned(
        harness_factory,
        [
            *s1_cold_start_script(SECOND),
            # 第一次没有给旧用例的新参数：旧用例缺少 metric / output_format，回归不通过
            upgrade_reply(general, change_summary=summary, pitfall=""),
            upgrade_reply(
                general, change_summary=summary, pitfall="", regression_params=[{**FIRST}]
            ),
        ],
        [no_match(), {"D5": noul(0.9)}, {"D6": choice(f"merge:{SALES_TABLE_SKILL_NAME}", 0.85)}],
        skill=sales_table_skill(narrow_case),
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.fallback_reason == "no_match"
    forge = result.forge
    assert forge is not None
    assert (forge.operation, forge.outcome) == ("merge", "upgraded")
    assert forge.merge_target == SALES_TABLE_SKILL_NAME
    assert [attempt.passed for attempt in forge.attempts] == [False, True]
    assert any("缺少必填参数 metric" in error for error in forge.attempts[0].errors)
    assert harness.library.skill_names() == [SALES_TABLE_SKILL_NAME]  # 没有新建技能

    current = harness.library.get(SALES_TABLE_SKILL_NAME)
    assert current.version == 2
    assert [case.params for case in current.cases] == [FIRST, SECOND]
    assert [case.truth for case in current.cases] == [FIRST, SECOND]
    assert set(current.params_schema["required"]) == {"dept", "month", "metric", "output_format"}
    assert harness.library.read_version(SALES_TABLE_SKILL_NAME, 1).script == SALES_TABLE_SCRIPT
    assert [
        (e.kind, e.version, e.operation) for e in harness.library.history(SALES_TABLE_SKILL_NAME)
    ] == [("admitted", 1, "distill"), ("upgraded", 2, "merge")]
    log = git(harness.library.root, "log", "--format=%s")
    assert log[0] == f"upgrade {SALES_TABLE_SKILL_NAME} v2 (merge from {result.trace.trace_id})"
    [upgraded] = events(harness, "skill_upgraded")
    assert (upgraded["operation"], upgraded["cases"]) == ("merge", 2)
    assert upgraded["change_summary"] == summary
    prompt = harness.llm.requests[-2].messages[-1].content or ""
    assert "合并" in prompt and SALES_TABLE_SCRIPT.strip() in prompt
    assert "失败上下文" not in prompt
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


# ---------------------------------------------------------------- 版本历史与 diff


def test_library_returns_the_diff_and_timeline_of_a_repair(
    harness_factory: HarnessFactory,
) -> None:
    harness = after_env_change(harness_factory, [upgrade_reply(repaired_skill(), pitfall=PITFALL)])
    result = harness.agent.handle(SECOND_REQUEST)
    slow_trace = result.trace.trace_id

    diff = harness.library.diff(SKILL, 1, 2)

    changed = {item.path: item.changed for item in diff.files}
    assert changed == {
        "SKILL.md": True,
        "params.schema.json": False,
        "run.py": True,
        "tests/cases.jsonl": True,
    }
    run_py = next(item.unified for item in diff.files if item.path == "run.py")
    assert run_py.startswith("--- v1/run.py\n+++ v2/run.py\n")
    assert '-    "销售额": "ROUND(SUM(amount), 2)",' in run_py
    assert '+    "销售额": "ROUND(SUM(total_amount), 2)",' in run_py
    skill_md = next(item.unified for item in diff.files if item.path == "SKILL.md")
    assert "-version: 1" in skill_md and "+version: 2" in skill_md
    assert f"+- v2（修复，来源 {slow_trace}）：{PITFALL}" in skill_md
    assert diff.text.count("--- v1/") == 3
    assert diff.to_dict()["files"][1] == {
        "path": "params.schema.json",
        "changed": False,
        "diff": "",
    }

    assert harness.library.history(SKILL) == [
        HistoryEntry(
            "admitted",
            1,
            operation="distill",
            source_trace="trace_0001",
            at=NOW,
            summary="归纳入库",
        ),
        HistoryEntry(
            "upgraded",
            2,
            operation="repair",
            source_trace=slow_trace,
            at=NOW,
            summary="按新的字段名查询金额",
        ),
    ]
    log = git(harness.library.root, "log", "--format=%s")
    assert log == [
        f"upgrade {SKILL} v2 (repair from {slow_trace})",
        f"usage {SKILL}: exec_error",
        f"admit {SKILL} v1 (from trace_0001)",
    ]
    files = git(harness.library.root, "show", "--name-only", "--format=", "HEAD")
    assert {f"{SKILL}/versions/v2/run.py", f"{SKILL}/run.py", f"{SKILL}/meta.json"} <= set(files)
    assert git(harness.library.root, "status", "--porcelain") == []
