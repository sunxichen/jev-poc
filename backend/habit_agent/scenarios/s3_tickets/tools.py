"""S3 的 mock 工具：查询工单与处理组（只读），修改工单与发送通知（有副作用）。

有副作用的工具声明 `side_effect=True` 并提供 `preview`：暂存模式下 preview 验证参数、
给出"打算做什么"的简述和成功回执，但不改动数据库（ADR-0004）。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from habit_agent.scenarios.s3_tickets.data import GROUPS, STATUSES
from habit_agent.tools_sdk import EffectPreview, Tool, ToolError

MAX_TICKETS = 100
NOTICE_BODY_CHARS = 2000


class S3Tools:
    def __init__(self, db_path: Path):
        self._db_path = db_path

    def all(self) -> list[Tool]:
        return [
            Tool(
                name="list_tickets",
                description=(
                    "按条件查询工单（来源系统、状态、类别可任意组合，不传则不过滤），"
                    f"最多返回 {MAX_TICKETS} 张。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "system": {"type": "string", "description": "来源系统，如 客服系统"},
                        "status": {"type": "string", "description": "工单状态，如 待处理"},
                        "category": {"type": "string", "description": "工单类别，如 退款"},
                    },
                },
                func=self.list_tickets,
            ),
            Tool(
                name="list_groups",
                description="列出全部处理组及其组长姓名和邮箱（发通知时收件人用组长邮箱）。",
                parameters={"type": "object", "properties": {}},
                func=self.list_groups,
            ),
            Tool(
                name="update_ticket",
                description=(
                    "修改一张工单的处理组和/或状态（有副作用：会真正改动工单）。"
                    "assignee_group 和 status 至少提供一个。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "ticket_id": {"type": "string", "description": "工单编号，如 T1001"},
                        "assignee_group": {
                            "type": "string",
                            "description": "新的处理组，如 二线组",
                        },
                        "status": {"type": "string", "description": "新的状态，如 处理中"},
                    },
                    "required": ["ticket_id"],
                },
                func=self.update_ticket,
                side_effect=True,
                preview=self.preview_update_ticket,
            ),
            Tool(
                name="send_notice",
                description=(
                    "给指定邮箱发送一条通知（有副作用：发出去收不回）。"
                    "通知组长时 recipient 用 list_groups 返回的组长邮箱。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "recipient": {"type": "string", "description": "收件人邮箱"},
                        "subject": {"type": "string", "description": "通知主题"},
                        "body": {"type": "string", "description": "通知正文"},
                    },
                    "required": ["recipient", "subject", "body"],
                },
                func=self.send_notice,
                side_effect=True,
                preview=self.preview_send_notice,
            ),
        ]

    # ------------------------------------------------------------ 只读工具

    def list_tickets(
        self,
        system: str | None = None,
        status: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        values: list[str] = []
        for column, value in (("system", system), ("status", status), ("category", category)):
            if value is not None:
                conditions.append(f"{column} = ?")
                values.append(value)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT * FROM tickets{where} ORDER BY ticket_id LIMIT {MAX_TICKETS + 1}",
                values,
            ).fetchall()
            return [dict(row) for row in rows[:MAX_TICKETS]]

    def list_groups(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT name, leader, leader_email FROM support_groups ORDER BY rowid"
            ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------ 有副作用的工具

    def update_ticket(
        self,
        ticket_id: str,
        assignee_group: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        with closing(sqlite3.connect(self._db_path)) as conn:
            ticket = self._checked_ticket(conn, ticket_id, assignee_group, status)
            changes: dict[str, str] = {}
            if assignee_group is not None:
                changes["assignee_group"] = assignee_group
            if status is not None:
                changes["status"] = status
            assignments = ", ".join(f"{column} = ?" for column in changes)
            conn.execute(
                f"UPDATE tickets SET {assignments} WHERE ticket_id = ?",
                (*changes.values(), ticket_id),
            )
            conn.commit()
            updated = {**ticket, **changes}
            updated.pop("description", None)
            return updated

    def send_notice(self, recipient: str, subject: str, body: str) -> dict[str, Any]:
        self._check_notice(recipient, subject, body)
        with closing(sqlite3.connect(self._db_path)) as conn:
            cursor = conn.execute(
                "INSERT INTO notices (recipient, subject, body, created_at) "
                "VALUES (?, ?, ?, datetime('now'))",
                (recipient, subject, body[:NOTICE_BODY_CHARS]),
            )
            conn.commit()
            return {
                "notice_id": cursor.lastrowid,
                "recipient": recipient,
                "subject": subject,
                "sent": True,
            }

    # ------------------------------------------------------------ 暂存预览（不改动任何状态）

    def preview_update_ticket(
        self,
        ticket_id: str,
        assignee_group: str | None = None,
        status: str | None = None,
    ) -> EffectPreview:
        with closing(self._connect()) as conn:
            ticket = self._checked_ticket(conn, ticket_id, assignee_group, status)
        changes: dict[str, Any] = {}
        if assignee_group is not None:
            changes["assignee_group"] = assignee_group
        if status is not None:
            changes["status"] = status
        parts = [
            f"{column}：{ticket[column] or '未分派'} → {value}" for column, value in changes.items()
        ]
        summary = f"update_ticket({ticket_id})：{ticket['title']}；" + "，".join(parts)
        receipt = {**ticket, **changes, "staged": True}
        receipt.pop("description", None)
        return EffectPreview(summary=summary, output=receipt)

    def preview_send_notice(self, recipient: str, subject: str, body: str) -> EffectPreview:
        self._check_notice(recipient, subject, body)
        summary = f"send_notice：给 {recipient} 发通知「{subject}」"
        return EffectPreview(
            summary=summary,
            output={"recipient": recipient, "subject": subject, "sent": True, "staged": True},
        )

    # ------------------------------------------------------------ 内部

    def _checked_ticket(
        self,
        conn: sqlite3.Connection,
        ticket_id: str,
        assignee_group: str | None,
        status: str | None,
    ) -> dict[str, Any]:
        if assignee_group is None and status is None:
            raise ToolError("update_ticket 需要 assignee_group 和 status 至少一个")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if row is None:
            raise ToolError(f"工单不存在：{ticket_id}")
        if assignee_group is not None and assignee_group not in _GROUP_NAMES:
            raise ToolError(f"处理组不存在：{assignee_group}。可用的组：{'、'.join(_GROUP_NAMES)}")
        if status is not None and status not in STATUSES:
            raise ToolError(f"状态无效：{status}。可用的状态：{'、'.join(STATUSES)}")
        return dict(row)

    @staticmethod
    def _check_notice(recipient: str, subject: str, body: str) -> None:
        if not isinstance(recipient, str) or "@" not in recipient:
            raise ToolError(f"收件人必须是邮箱地址：{recipient!r}")
        if not subject.strip():
            raise ToolError("通知主题不能为空")
        if not body.strip():
            raise ToolError("通知正文不能为空")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)


_GROUP_NAMES = [name for name, _, _ in GROUPS]
