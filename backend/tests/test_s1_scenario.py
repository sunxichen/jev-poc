"""场景 seam（S1 数据报表）：参考解法、检查器、请求模板与参数采样器。"""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from habit_agent.scenarios import Outcome
from habit_agent.scenarios.s1_report import (
    METRICS,
    OUTPUT_FORMATS,
    RENAME_AMOUNT,
    Order,
    S1Scenario,
)
from habit_agent.tools_sdk import ToolError


def _table(value: Any) -> Outcome:
    return Outcome(
        answer=None,
        artifacts=[
            {
                "kind": "table",
                "name": "report",
                "columns": ["部门", "月份", "指标", "数值"],
                "rows": [["华东", "2026-09", "x", value]],
            }
        ],
    )


@pytest.fixture
def tiny_s1(tmp_path: Path) -> S1Scenario:
    """手写的小数据集，期望值可以手算。"""
    orders = [
        Order(1, "2026-09-03", "华东", 11, 100.00, "已完成"),
        Order(2, "2026-09-18", "华东", 12, 250.50, "已完成"),
        Order(3, "2026-09-20", "华东", 13, 80.00, "已退款"),
        Order(4, "2026-08-30", "华东", 11, 999.00, "已完成"),
        Order(5, "2026-09-05", "华南", 14, 500.00, "已完成"),
    ]
    return S1Scenario.create(tmp_path / "s1", orders=orders)


@pytest.mark.parametrize("metric", METRICS)
@pytest.mark.parametrize("output_format", OUTPUT_FORMATS)
def test_checker_passes_reference_solution(s1: S1Scenario, metric: str, output_format: str) -> None:
    params = {"dept": "华南", "month": "2026-07", "metric": metric, "output_format": output_format}

    result = s1.check(params, s1.reference_solution(params))

    assert result.passed, result.reasons
    assert result.verdict == "pass"


def test_checker_fails_tampered_value_with_reason(s1: S1Scenario) -> None:
    params = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}
    outcome = s1.reference_solution(params)
    tampered = outcome.artifacts[0]["rows"][0]
    tampered[-1] = round(float(tampered[-1]) * 1.1, 2)

    result = s1.check(params, outcome)

    assert not result.passed
    assert result.verdict == "fail"
    assert any("数值" in reason for reason in result.reasons)


def test_checker_fails_when_requested_format_is_missing(s1: S1Scenario) -> None:
    table_params = {"dept": "华北", "month": "2026-05", "metric": "订单数", "output_format": "表格"}
    chart_params = {**table_params, "output_format": "图表"}

    result = s1.check(table_params, s1.reference_solution(chart_params))

    assert not result.passed
    assert any("表格" in reason for reason in result.reasons)


def test_checker_fails_when_nothing_was_exported(s1: S1Scenario) -> None:
    params = {"dept": "华北", "month": "2026-05", "metric": "订单数", "output_format": "图表"}

    result = s1.check(params, Outcome(answer="华北 5 月订单数是 100", artifacts=[]))

    assert not result.passed
    assert result.reasons


@pytest.mark.parametrize(
    ("metric", "right", "wrong"),
    [
        ("销售额", 350.50, 430.50),  # 已退款订单不计入
        ("订单数", 2, 3),
        ("客单价", 175.25, 143.50),  # 销售额 / 已完成订单数
    ],
)
def test_reference_follows_metric_definitions(
    tiny_s1: S1Scenario, metric: str, right: float, wrong: float
) -> None:
    params = {"dept": "华东", "month": "2026-09", "metric": metric, "output_format": "表格"}

    assert tiny_s1.check(params, _table(right)).passed
    assert not tiny_s1.check(params, _table(wrong)).passed


def test_checker_accepts_formatted_numbers(tiny_s1: S1Scenario) -> None:
    params = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}

    assert tiny_s1.check(params, _table("350.50 元")).passed
    assert tiny_s1.check(params, _table("350.5")).passed


def test_sampler_and_templates_are_reproducible_and_valid(s1: S1Scenario) -> None:
    def sample(seed: int) -> tuple[dict[str, str], str]:
        rng = random.Random(seed)
        params = s1.sample_params(rng)
        return params, s1.render_request(params, rng)

    assert sample(7) == sample(7)
    for seed in range(30):
        params, text = sample(seed)
        assert params["dept"] in s1.departments
        assert params["metric"] in METRICS
        assert params["output_format"] in OUTPUT_FORMATS
        assert params["month"] in s1.months_with_data()
        assert params["dept"] in text
        assert params["metric"] in text
        assert f"{int(params['month'][-2:])}月" in text


def _tool(s1: S1Scenario, name: str) -> Any:
    return next(tool for tool in s1.tools() if tool.name == name).func


def test_amount_rename_changes_the_environment(s1: S1Scenario) -> None:
    params = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}
    before = s1.reference_solution(params)
    [change] = s1.env_changes()
    assert (change.id, change.applied) == (RENAME_AMOUNT, False)

    applied = s1.apply_env_change(RENAME_AMOUNT)

    assert applied.applied and s1.env_changes() == [applied]
    query = _tool(s1, "query_sql")
    with pytest.raises(ToolError, match="amount"):
        query(sql="SELECT SUM(amount) FROM orders")
    assert query(sql="SELECT COUNT(total_amount) FROM orders")["rows"][0][0] > 0
    columns = _tool(s1, "describe_table")(table="orders")["columns"]
    docs = {column["name"]: column["description"] for column in columns}
    assert "amount" not in docs and docs["total_amount"] == "订单金额（元）"
    definition = query(sql="SELECT definition FROM metric_definitions WHERE metric = '销售额'")
    assert "total_amount" in definition["rows"][0][0]
    # 数据本身没变：参考解法按新列名计算，得到同样的数值
    assert s1.reference_solution(params) == before
    assert s1.check(params, before).passed


def test_env_change_is_idempotent_and_unknown_ids_are_refused(tiny_s1: S1Scenario) -> None:
    tiny_s1.apply_env_change(RENAME_AMOUNT)
    tiny_s1.apply_env_change(RENAME_AMOUNT)

    params = {"dept": "华东", "month": "2026-09", "metric": "销售额", "output_format": "表格"}
    assert tiny_s1.check(params, _table(350.50)).passed
    with pytest.raises(KeyError, match="drop_orders"):
        tiny_s1.apply_env_change("drop_orders")


def test_query_tool_is_read_only(s1: S1Scenario) -> None:
    query = next(tool for tool in s1.tools() if tool.name == "query_sql")

    with pytest.raises(Exception, match="只读"):
        query.func(sql="DELETE FROM orders")
    rows = query.func(sql="SELECT COUNT(*) AS n FROM orders")
    assert rows["rows"][0][0] > 0


TODAY = date(2026, 10, 21)
SEPTEMBER_COVERED = (
    "Data exists for the requested month 2026-09 (the database covers 2026-01 to 2026-09)."
)
METRIC_FACT = (
    "The metric_definitions table defines 3 metrics. "
    "销售额: 某部门某月状态为“已完成”的订单 amount 之和，单位元，保留两位小数；"
    "月份按 order_date 的年月计。 订单数: 某部门某月状态为“已完成”的订单笔数；"
    "月份按 order_date 的年月计。 客单价: 销售额 ÷ 订单数，单位元，保留两位小数。"
)
"""全部指标的口径：与请求无关，供技能工坊把指标做成参数并列全取值。"""
DEPARTMENTS_FACT = (
    "The departments table lists 5 departments (orders.dept uses the short name): "
    "华东 (华东区), 华南 (华南区), 华北 (华北区), 华中 (华中区), 西南 (西南区)."
)
"""全部部门：与请求无关，供技能工坊把部门做成枚举参数并列全取值。"""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "统计华东区9月的销售额，做成表格",
            [
                SEPTEMBER_COVERED,
                "The request mentions exactly one department: 华东.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
        (
            "统计华南区11月的销售额，做成表格",
            [
                "No data exists for the requested month 2026-11: it is later than the latest "
                "month with data (2026-09).",
                "The request mentions exactly one department: 华南.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
        (
            "西南区十月份的客单价是多少",
            [
                "No data exists for the requested month 2026-10: it is later than the latest "
                "month with data (2026-09).",
                "The request mentions exactly one department: 西南.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
        (
            "对比华东和华南区2025年12月的销售额",
            [
                "No data exists for the requested month 2025-12: it is earlier than the earliest "
                "month with data (2026-01).",
                "The request mentions 2 departments: 华东, 华南.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
        (
            "上个月华北的订单数",
            [
                SEPTEMBER_COVERED,
                "The request mentions exactly one department: 华北.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
        (
            "统计一下销售额",
            [
                "The request does not name a specific month.",
                "The request does not mention any department.",
                METRIC_FACT,
                DEPARTMENTS_FACT,
            ],
        ),
    ],
)
def test_fact_provider_states_month_coverage_and_departments(
    s1: S1Scenario, text: str, expected: list[str]
) -> None:
    assert s1.facts(text, TODAY) == expected


def test_fact_provider_reads_coverage_from_the_data(tiny_s1: S1Scenario) -> None:
    # tiny_s1 只有 2026-08 和 2026-09 的订单
    assert tiny_s1.facts("华东2026年7月和8月的销售额", TODAY) == [
        "No data exists for the requested month 2026-07: it is earlier than the earliest "
        "month with data (2026-08).",
        "Data exists for the requested month 2026-08 (the database covers 2026-08 to 2026-09).",
        "The request mentions exactly one department: 华东.",
        METRIC_FACT,
        DEPARTMENTS_FACT,
    ]
