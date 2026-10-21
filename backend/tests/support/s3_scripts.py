"""S3 的 Fake 大模型脚本：模拟一个正确处理工单分派的慢通道。

脚本只照搬工具返回的工单和组长信息，不自己编造编号或邮箱，所以检查器是否判 pass
取决于 mock 工具和数据本身。
"""

from __future__ import annotations

import json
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
    call_tools,
)

S3_COLD_START_STEPS = 4
"""冷启动脚本的模型调用次数：查处理组、查工单、分派并通知（一轮多个工具）、回答。"""


def _tool_results(messages: Sequence[ChatMessage]) -> list[Any]:
    return [json.loads(message.content or "null") for message in messages if message.role == "tool"]


def s3_cold_start_script(
    params: dict[str, Any],
    *,
    usages: Sequence[TokenUsage] | None = None,
    latencies_ms: Sequence[int] | None = None,
) -> list[Step]:
    """完成一条 S3 请求的 4 步脚本：list_groups → list_tickets → 逐张分派 + 通知组长 → 回答。"""
    usage = list(usages or [DEFAULT_USAGE] * S3_COLD_START_STEPS)
    latency = list(latencies_ms or [DEFAULT_LATENCY_MS] * S3_COLD_START_STEPS)
    assert len(usage) == len(latency) == S3_COLD_START_STEPS

    def at(i: int) -> dict[str, Any]:
        return {"usage": usage[i], "latency_ms": latency[i]}

    def dispatch(messages: Sequence[ChatMessage]) -> LLMResponse:
        groups, tickets = _tool_results(messages)
        leader = next(g for g in groups if g["name"] == params["target_group"])
        calls: list[tuple[str, dict[str, Any]]] = [
            (
                "update_ticket",
                {
                    "ticket_id": ticket["ticket_id"],
                    "assignee_group": params["target_group"],
                    "status": "处理中",
                },
            )
            for ticket in tickets
        ]
        calls.append(
            (
                "send_notice",
                {
                    "recipient": leader["leader_email"],
                    "subject": f"{params['category']}类工单分派通知",
                    "body": (
                        f"{leader['leader']} 你好：{params['system']}里{params['status']}的"
                        f"{params['category']}类工单共 {len(tickets)} 张，"
                        f"已分派给{params['target_group']}，请查收。"
                    ),
                },
            )
        )
        return call_tools(calls, **at(2))

    def final(messages: Sequence[ChatMessage]) -> LLMResponse:
        groups, tickets, *_ = _tool_results(messages)
        leader = next(g for g in groups if g["name"] == params["target_group"])
        return answer(
            f"已把{params['system']}里{params['status']}的{params['category']}类工单"
            f"（{len(tickets)} 张）分派给{params['target_group']}，并通知组长{leader['leader']}。",
            **at(3),
        )

    return [
        call_tool("list_groups", {}, content="先看看有哪些处理组。", **at(0)),
        call_tool(
            "list_tickets",
            {
                "system": params["system"],
                "status": params["status"],
                "category": params["category"],
            },
            **at(1),
        ),
        dispatch,
        final,
    ]
