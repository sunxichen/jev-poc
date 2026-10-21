"""技能工坊的 Fake 大模型回复：一份能通过重放验证的 S3 技能，以及它的变体。

技能脚本只依赖 S3 的 mock 工具；重放验证在场景的初始快照上进行（checkpoint），
所以能否通过取决于 mock 数据和检查器，而不是测试本身。
"""

from __future__ import annotations

from typing import Any

from habit_agent.scenarios.s3_tickets import CATEGORIES, GROUPS, STATUSES, SYSTEMS

S3_SKILL_NAME = "dispatch_tickets_notify_leader"

S3_SKILL_SCRIPT = """def run(params, sdk):
    tickets = sdk.call(
        "list_tickets",
        system=params["system"],
        status=params["status"],
        category=params["category"],
    )
    groups = sdk.call("list_groups")
    leader = ""
    leader_email = ""
    for group in groups:
        if group["name"] == params["target_group"]:
            leader = group["leader"]
            leader_email = group["leader_email"]
    count = 0
    for ticket in tickets:
        sdk.call(
            "update_ticket",
            ticket_id=ticket["ticket_id"],
            assignee_group=params["target_group"],
            status="处理中",
        )
        count += 1
    receipt = sdk.call(
        "send_notice",
        recipient=leader_email,
        subject=params["category"] + "类工单分派通知",
        body="已将 " + str(count) + " 张工单分派给" + params["target_group"] + "，请查收。",
    )
    return {
        "assigned": count,
        "notice_staged": receipt.get("staged", False),
        "answer": "已将 " + str(count) + " 张工单分派给" + params["target_group"]
        + "，并通知组长" + leader + "。",
        "summary": "Assigned " + str(count) + " " + params["category"] + " tickets ("
        + params["status"] + ", " + params["system"] + ") to " + params["target_group"]
        + " and notified the group leader " + leader + ".",
    }
"""
"""正确的 S3 技能脚本。`notice_staged` 记录脚本收到的通知回执是不是暂存回执。"""

S3_PARAMS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["system", "status", "category", "target_group"],
    "properties": {
        "system": {"type": "string", "enum": list(SYSTEMS), "x-fill-by": "jev_choice"},
        "status": {"type": "string", "enum": list(STATUSES), "x-fill-by": "jev_choice"},
        "category": {"type": "string", "enum": list(CATEGORIES), "x-fill-by": "jev_choice"},
        "target_group": {
            "type": "string",
            "enum": [name for name, _, _ in GROUPS],
            "x-fill-by": "jev_choice",
        },
    },
}

S3_PRECONDITIONS = [
    "Does the request ask to dispatch tickets of exactly one system, one status and one category?",
    "Is the target group one of the known support groups?",
    "According to the facts, is there at least one ticket matching the requested system, "
    "status and category?",
]


def s3_skill(case_params: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """技能工坊模型应当给出的 JSON 对象。"""
    skill: dict[str, Any] = {
        "name": S3_SKILL_NAME,
        "description": (
            "按系统、状态和类别查出工单，逐张分派给目标处理组并改为处理中，最后通知该组组长。"
        ),
        "when_to_use": (
            "The user asks to dispatch all tickets of one system, one status and one "
            "category to a support group, and to notify that group's leader."
        ),
        "not_for": (
            "Queries or statistics about tickets, dispatching a single named ticket, or "
            "requests that do not involve notifying a group leader."
        ),
        "preconditions": list(S3_PRECONDITIONS),
        "params_schema": S3_PARAMS_SCHEMA,
        "script": S3_SKILL_SCRIPT,
        "case_params": dict(case_params),
    }
    skill.update(overrides)
    return skill


def exploding_script() -> str:
    """对"退款"之外的类别，先暂存一次 update 再抛异常（测试执行异常时暂存清单被丢弃）。

    对"退款"正常工作，这样归纳时的重放验证（用第一条请求的参数）能通过。
    """
    return S3_SKILL_SCRIPT.replace(
        '    groups = sdk.call("list_groups")',
        '    sdk.call("update_ticket", ticket_id=tickets[0]["ticket_id"],\n'
        '               assignee_group=params["target_group"], status="处理中")\n'
        '    if params["category"] != "退款":\n'
        '        raise ValueError("脚本在暂存更新后崩溃")\n'
        '    groups = sdk.call("list_groups")',
    )
