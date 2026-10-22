"""HabitAgent 主入口 seam：技能泛化——归纳提示要求把可变维度做成参数，D6 看到已有技能的
参数与取值范围、在同一类任务下优先合并，合并时升级提示扩参数，并且走升级 + 回归棘轮。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；S1 场景、执行器、
技能库仓库、检查器、帧组装都用真实实现。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from habit_agent.agent import Request
from habit_agent.forge.prompts import distill_system_prompt, upgrade_system_prompt
from habit_agent.scenarios.s1_report import METRICS
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import ScriptedDecisions, choice, noul
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import AgentHarness
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    ORDER_COUNT_TABLE_SCRIPT,
    ORDER_COUNT_TABLE_SKILL_NAME,
    forge_reply,
    order_count_table_skill,
    s1_skill,
    upgrade_reply,
)

SKILL = ORDER_COUNT_TABLE_SKILL_NAME
MERGE = f"merge:{SKILL}"

ORDERS_TABLE: dict[str, Any] = {
    "dept": "华中",
    "month": "2026-07",
    "metric": "订单数",
    "output_format": "表格",
}
SALES_CHART: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-01",
    "metric": "销售额",
    "output_format": "图表",
}
MORE_ORDERS_TABLE: dict[str, Any] = {**ORDERS_TABLE, "dept": "西南", "month": "2026-06"}
MORE_SALES_CHART: dict[str, Any] = {**SALES_CHART, "dept": "华北", "month": "2026-09"}

FIRST = Request(text="帮我看一下华中7月的订单数，用表格展示", scenario="s1", truth=ORDERS_TABLE)
SECOND = Request(text="请把华东部门1月的销售额整理成图表", scenario="s1", truth=SALES_CHART)
THIRD = Request(
    text="帮我看一下西南6月的订单数，用表格展示", scenario="s1", truth=MORE_ORDERS_TABLE
)
FOURTH = Request(text="请把华北部门9月的销售额整理成图表", scenario="s1", truth=MORE_SALES_CHART)

NARROW_CASE = {"dept": "华中", "month": "2026-07"}
MERGE_SUMMARY = "把指标和交付格式做成参数：指标支持销售额 / 订单数 / 客单价，交付支持表格 / 图表"


def general_skill() -> dict[str, Any]:
    """合并后的技能：同名，指标和交付格式成了参数（S1 的完整参数定义）。"""
    return s1_skill(SALES_CHART, name=SKILL)


def git_log(root: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "-C", str(root), "log", "--format=%s"], check=True, capture_output=True, text=True
    )
    return completed.stdout.splitlines()


def cold_started(harness_factory: HarnessFactory, llm_after: list[Any], decisions_after: list[Any]):
    """冷启动学到"订单数 + 表格"的窄技能；之后的脚本按给出的顺序消耗。"""
    harness = harness_factory(
        s1_cold_start_script(ORDERS_TABLE)
        + [forge_reply(order_count_table_skill(NARROW_CASE)), *llm_after],
        decisions=ScriptedDecisions([{"D5": noul(0.9)}, *decisions_after]),
    )
    first = harness.agent.handle(FIRST)
    assert first.path == "slow"
    assert first.forge is not None and first.forge.outcome == "admitted"
    assert harness.library.skill_names() == [SKILL]
    assert len(harness.library.get(SKILL).cases) == 1
    harness.events.clear()
    return harness


def d6_call(harness: AgentHarness) -> Any:
    [call] = [c for c in harness.decisions.calls if any(q.point == "D6" for q in c.questions)]
    return call


def test_sales_chart_merges_into_the_order_count_table_skill_and_both_then_hit(
    harness_factory: HarnessFactory,
) -> None:
    harness = cold_started(
        harness_factory,
        [
            *s1_cold_start_script(SALES_CHART),
            upgrade_reply(
                general_skill(),
                change_summary=MERGE_SUMMARY,
                pitfall="",
                regression_params=[ORDERS_TABLE],
            ),
        ],
        [
            no_match(),
            {"D5": noul(0.9)},
            {"D6": choice(MERGE, 0.85)},
            match(SKILL),
            enums(MORE_ORDERS_TABLE),
            verified(),
            match(SKILL),
            enums(MORE_SALES_CHART),
            verified(),
        ],
    )

    merged = harness.agent.handle(SECOND)

    # 窄技能写死了指标和交付格式，D1 正确地拒绝；慢通道完成后 D6 判合并
    assert (merged.path, merged.fallback_reason) == ("fast_fallback", "no_match")
    assert merged.check is not None
    assert merged.check.passed, merged.check.reasons
    forge = merged.forge
    assert forge is not None
    assert (forge.operation, forge.outcome, forge.merge_target) == ("merge", "upgraded", SKILL)
    assert forge.previous_version == 1
    assert harness.library.skill_names() == [SKILL]  # 没有再新建一个窄技能

    # D6 的状态里有已有技能的参数与取值范围、用途和脚本调用的工具
    call = d6_call(harness)
    [summary] = call.state["skills"]
    assert summary.startswith(f"{SKILL}. For: The user asks for the number of completed orders")
    assert "dept (one of: 华东, 华南, 华北, 华中, 西南)" in summary
    assert r"month (format ^\d{4}-\d{2}$)" in summary
    assert "Not for: Comparisons across departments" in summary
    assert "Tools its script calls: query_sql, write_excel." in summary
    assert "metric (" not in summary  # 窄技能没有指标参数
    assert call.state["request"] == SECOND.text
    assert call.state["tool_sequence"][-1] == "make_chart(title, chart_type, labels, values)"
    [d6] = call.questions
    assert "prefer it over creating a new skill" in d6.text
    assert d6.options is not None and list(d6.options) == ["new", MERGE, "discard"]

    # 升级：参数扩成四个，旧用例按新参数定义迁移，回归用例 1 → 2
    current = harness.library.get(SKILL)
    assert current.version == 2
    assert set(current.params_schema["required"]) == {"dept", "month", "metric", "output_format"}
    assert current.params_schema["properties"]["metric"]["enum"] == list(METRICS)
    assert [case.params for case in current.cases] == [ORDERS_TABLE, SALES_CHART]
    assert [case.truth for case in current.cases] == [ORDERS_TABLE, SALES_CHART]
    assert harness.library.read_version(SKILL, 1).script == ORDER_COUNT_TABLE_SCRIPT
    assert [(e.kind, e.version, e.operation) for e in harness.library.history(SKILL)] == [
        ("admitted", 1, "distill"),
        ("upgraded", 2, "merge"),
    ]
    assert git_log(harness.library.root)[0] == (
        f"upgrade {SKILL} v2 (merge from {merged.trace.trace_id})"
    )
    [upgraded] = [e.data for e in harness.events if e.type == "skill_upgraded"]
    assert (upgraded["operation"], upgraded["from_version"], upgraded["version"]) == (
        "merge",
        1,
        2,
    )
    assert (upgraded["cases"], upgraded["change_summary"]) == (2, MERGE_SUMMARY)
    regression = [
        e.data for e in harness.events if e.type == "forge_step" and e.data["stage"] == "regression"
    ]
    assert [(step["passed"], step["total"]) for step in regression] == [(2, 2)]

    # 合并的提示要求扩参数（不只是最小修复）
    merge_request = harness.llm.requests[-1]
    system = merge_request.messages[0].content or ""
    assert "合并时扩参数" in system and "新增一个参数" in system
    prompt = merge_request.messages[-1].content or ""
    assert "合并" in prompt and "新增一个参数" in prompt
    assert ORDER_COUNT_TABLE_SCRIPT.strip() in prompt and "失败上下文" not in prompt

    # 之后两类请求都命中同一个技能的 v2
    for request in (THIRD, FOURTH):
        harness.events.clear()
        result = harness.agent.handle(request)
        assert result.path == "fast_hit", result.fallback_reason
        assert result.fast is not None
        assert (result.fast.skill, result.fast.skill_version) == (SKILL, 2)
        assert result.check is not None
        assert result.check.passed, result.check.reasons
        assert result.forge is None
    assert harness.library.skill_names() == [SKILL]
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


def test_a_merge_that_fails_regression_keeps_the_narrow_skill(
    harness_factory: HarnessFactory,
) -> None:
    # 每次都没给 regression_params：旧用例缺少新的必填参数 metric / output_format，回归不通过
    no_migration = upgrade_reply(general_skill(), change_summary=MERGE_SUMMARY, pitfall="")
    harness = cold_started(
        harness_factory,
        [*s1_cold_start_script(SALES_CHART), no_migration, no_migration, no_migration],
        [no_match(), {"D5": noul(0.9)}, {"D6": choice(MERGE, 0.85)}],
    )

    result = harness.agent.handle(SECOND)

    assert result.check is not None and result.check.passed
    forge = result.forge
    assert forge is not None
    assert (forge.operation, forge.outcome, forge.skill) == ("merge", "rejected", None)
    assert len(forge.attempts) == 3 and not any(attempt.passed for attempt in forge.attempts)
    assert any("缺少必填参数 metric" in error for error in forge.attempts[-1].errors)
    current = harness.library.get(SKILL)
    assert current.version == 1 and current.script == ORDER_COUNT_TABLE_SCRIPT
    assert len(current.cases) == 1
    assert harness.library.skill_names() == [SKILL]
    assert harness.library.history(SKILL)[-1].kind == "rejected"
    assert git_log(harness.library.root)[0] == (
        f"keep {SKILL} v1 (merge from {result.trace.trace_id} failed verification)"
    )
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0


def test_the_distill_prompt_asks_to_parameterise_what_one_set_of_steps_can_handle() -> None:
    prompt = distill_system_prompt()

    # 对象、指标、交付格式这类同一套步骤能处理的维度做成参数，取值列全、写清范围
    assert "参数化（最重要）" in prompt
    assert "技能代表一类任务，不代表这一条请求" in prompt
    assert "对象：" in prompt and "指标：" in prompt and "交付格式：" in prompt
    assert "把对象做成 jev_choice 参数并列全" in prompt
    assert "把指标做成 jev_choice 参数并列全" in prompt
    assert "把交付格式做成 jev_choice 参数并列全" in prompt
    assert '"description"' in prompt and "取值范围" in prompt
    # when_to_use 按任务类型写
    assert "按**任务类型**描述，不要复述这一条请求" in prompt
    # 陷阱拒绝不变差：not_for 仍排除不同步骤形状的请求，前置条件仍写"至多一个"
    assert "泛化只放宽参数的取值，不放宽任务类型" in prompt
    for kind in ("对比", "排名", "趋势", "预测"):
        assert kind in prompt
    assert "至多一个" in prompt


def test_the_upgrade_prompt_extends_parameters_on_merge_and_keeps_the_task_type() -> None:
    prompt = upgrade_system_prompt()

    assert "合并时扩参数" in prompt
    assert "把新取值加进 enum" in prompt and "新增一个参数" in prompt
    assert "regression_params" in prompt and "新增参数取旧版本写死的那个值" in prompt
    assert "不放宽任务类型" in prompt and "必须保留" in prompt
    # 归纳的规则（参数化、脚本约定）在升级时同样适用
    assert "参数化（最重要）" in prompt and "def run(params, sdk)" in prompt
