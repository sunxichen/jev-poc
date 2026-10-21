"""技能工坊的 Fake 大模型回复：一份能通过重放验证的 S1 技能，以及它的变体。

技能脚本只依赖 S1 的 mock 工具，导出的数值来自真实查询，所以重放能否通过取决于
mock 数据和检查器，而不是测试本身。
"""

from __future__ import annotations

import json
from typing import Any

from habit_agent.llm import LLMResponse
from habit_agent.metering import TokenUsage
from habit_agent.scenarios.s1_report import METRICS, OUTPUT_FORMATS
from habit_agent.scenarios.s1_report.data import DEPARTMENTS
from tests.support.fake_llm import answer

S1_SKILL_NAME = "monthly_dept_metric_report"

S1_SKILL_SCRIPT = """import json

METRIC_SQL = {
    "销售额": "ROUND(SUM(amount), 2)",
    "订单数": "COUNT(*)",
    "客单价": "ROUND(ROUND(SUM(amount), 2) / COUNT(*), 2)",
}


def run(params, sdk):
    dept, month, metric = params["dept"], params["month"], params["metric"]
    sql = (
        "SELECT " + METRIC_SQL[metric] + " AS value FROM orders "
        "WHERE dept = '" + dept + "' AND substr(order_date, 1, 7) = '" + month + "' "
        "AND status = '已完成'"
    )
    value = sdk.call("query_sql", sql=sql)["rows"][0][0]
    value = ADJUST(value)
    if params["output_format"] == "表格":
        sdk.call(
            "write_excel",
            filename=dept + "_" + month + "_" + metric,
            columns=["部门", "月份", metric],
            rows=[[dept, month, value]],
        )
    else:
        label = dept + " " + month
        sdk.call("make_chart", title=label + " " + metric, chart_type="bar",
                 labels=[label], values=[value])
    return {
        "value": value,
        "answer": dept + " " + month + " 的" + metric + "为 " + json.dumps(value),
        "summary": "Computed " + metric + " for " + dept + " in " + month + ": " + str(value),
    }


def ADJUST(value):
    return value
"""
"""正确的 S1 技能脚本。`ADJUST` 是给变体留的钩子：替换它的函数体就能让脚本算错。"""

S1_PARAMS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["dept", "month", "metric", "output_format"],
    "properties": {
        "dept": {
            "type": "string",
            "enum": [dept for dept, _, _ in DEPARTMENTS],
            "x-fill-by": "jev_choice",
        },
        "month": {"type": "string", "pattern": r"^\d{4}-\d{2}$", "x-fill-by": "rule"},
        "metric": {"type": "string", "enum": list(METRICS), "x-fill-by": "jev_choice"},
        "output_format": {
            "type": "string",
            "enum": list(OUTPUT_FORMATS),
            "x-fill-by": "jev_choice",
        },
    },
}

FORGE_USAGE = TokenUsage(input_tokens=6000, output_tokens=1800, cached_tokens=0)
FORGE_LATENCY_MS = 20_000


def s1_skill(case_params: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """技能工坊模型应当给出的 JSON 对象。"""
    skill: dict[str, Any] = {
        "name": S1_SKILL_NAME,
        "description": "按部门、月份和指标查询已完成订单，按口径计算指标值，并导出为表格或图表。",
        "when_to_use": (
            "The user asks for one business metric (sales amount, order count or average "
            "order value) of a single department in a single month, delivered as a table "
            "or a chart."
        ),
        "not_for": (
            "Comparisons across several departments or months, trends, forecasts, or "
            "metrics other than 销售额, 订单数 and 客单价."
        ),
        "preconditions": [
            "Does the request involve exactly one department?",
            "Does the request ask about exactly one month?",
            "Is the requested metric one of 销售额, 订单数 or 客单价?",
            "According to the facts, does data exist for the requested month?",
        ],
        "params_schema": S1_PARAMS_SCHEMA,
        "script": S1_SKILL_SCRIPT,
        "case_params": dict(case_params),
    }
    skill.update(overrides)
    return skill


def miscalculating_script(factor: float = 1.1) -> str:
    """能跑通但导出错误数值的脚本：重放验证时检查器判 fail。"""
    return S1_SKILL_SCRIPT.replace(
        "def ADJUST(value):\n    return value",
        f"def ADJUST(value):\n    return round(value * {factor}, 2)",
    )


def narrow_script(only_dept: str = "华东") -> str:
    """只认识一个部门的脚本：对其他部门抛 KeyError（能通过该部门的重放验证）。"""
    return S1_SKILL_SCRIPT.replace(
        'dept, month, metric = params["dept"]',
        f'dept, month, metric = {{"{only_dept}": "{only_dept}"}}[params["dept"]]',
    )


def forge_reply(
    skill: dict[str, Any] | str,
    *,
    usage: TokenUsage = FORGE_USAGE,
    latency_ms: int = FORGE_LATENCY_MS,
) -> LLMResponse:
    """一步：技能工坊模型给出技能（JSON 对象或任意原文）。"""
    content = skill if isinstance(skill, str) else json.dumps(skill, ensure_ascii=False)
    return answer(content, usage=usage, latency_ms=latency_ms)
