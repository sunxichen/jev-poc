"""S1 的 Fake 大模型脚本：模拟一个正确完成任务的慢通道。

脚本只照搬工具返回的数据，不自己计算结果，所以检查器是否判 pass 取决于
mock 工具和数据是否真的给出了正确的数值。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.metering import TokenUsage
from tests.support.fake_llm import (
    DEFAULT_LATENCY_MS,
    DEFAULT_USAGE,
    Step,
    answer,
    call_tool,
    last_tool_output,
)

_METRIC_SQL = {
    "销售额": "ROUND(SUM({amount}), 2)",
    "订单数": "COUNT(*)",
    "客单价": "ROUND(ROUND(SUM({amount}), 2) / COUNT(*), 2)",
}

S1_COLD_START_STEPS = 6
"""冷启动脚本的模型调用次数：列表、描述、查口径、查数、导出、回答。"""


def s1_metric_sql(params: dict[str, Any], *, amount_column: str = "amount") -> str:
    """`amount_column`：环境变化（金额字段改名）之后传 total_amount。"""
    metric = _METRIC_SQL[params["metric"]].format(amount=amount_column)
    return (
        f"SELECT {metric} AS value FROM orders "
        f"WHERE dept = '{params['dept']}' AND substr(order_date, 1, 7) = '{params['month']}' "
        "AND status = '已完成'"
    )


def s1_cold_start_script(
    params: dict[str, Any],
    *,
    usages: Sequence[TokenUsage] | None = None,
    latencies_ms: Sequence[int] | None = None,
    value_override: float | None = None,
    amount_column: str = "amount",
) -> list[Step]:
    """完成一条 S1 请求的 6 步脚本。`value_override` 让模型导出错误的数值；
    `amount_column` 是模型查表后用的金额字段名。"""
    usage = list(usages or [DEFAULT_USAGE] * S1_COLD_START_STEPS)
    latency = list(latencies_ms or [DEFAULT_LATENCY_MS] * S1_COLD_START_STEPS)
    assert len(usage) == len(latency) == S1_COLD_START_STEPS

    def at(i: int) -> dict[str, Any]:
        return {"usage": usage[i], "latency_ms": latency[i]}

    def export(messages: Sequence[ChatMessage]) -> LLMResponse:
        value = last_tool_output(messages)["rows"][0][0]
        if value_override is not None:
            value = value_override
        label = f"{params['dept']} {params['month']}"
        if params["output_format"] == "表格":
            return call_tool(
                "write_excel",
                {
                    "filename": f"{params['dept']}_{params['month']}_{params['metric']}",
                    "columns": ["部门", "月份", params["metric"]],
                    "rows": [[params["dept"], params["month"], value]],
                },
                **at(4),
            )
        return call_tool(
            "make_chart",
            {
                "title": f"{label} {params['metric']}",
                "chart_type": "bar",
                "labels": [label],
                "values": [value],
            },
            **at(4),
        )

    def final(messages: Sequence[ChatMessage]) -> LLMResponse:
        dept, month, metric = params["dept"], params["month"], params["metric"]
        return answer(f"{dept} {month} 的{metric}已导出：{params['output_format']}。", **at(5))

    return [
        call_tool("list_tables", {}, content="先看看有哪些表。", **at(0)),
        call_tool("describe_table", {"table": "orders"}, **at(1)),
        call_tool(
            "query_sql",
            {
                "sql": "SELECT definition FROM metric_definitions "
                f"WHERE metric = '{params['metric']}'"
            },
            **at(2),
        ),
        call_tool(
            "query_sql", {"sql": s1_metric_sql(params, amount_column=amount_column)}, **at(3)
        ),
        export,
        final,
    ]
