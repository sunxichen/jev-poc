"""S3 mock 数据：工单、处理组、通知记录，存放在一个 SQLite 文件里。

工单处理场景（DESIGN 13.1）：把某系统里某状态、某类别的工单分派给目标处理组，
并通知该组组长。`update_ticket` 和 `send_notice` 有副作用（ADR-0004 的暂存对象）。
"""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from typing import Any, NamedTuple

SYSTEMS: tuple[str, ...] = ("客服系统", "订单系统")
CATEGORIES: tuple[str, ...] = ("退款", "物流", "咨询", "投诉")
STATUSES: tuple[str, ...] = ("待处理", "处理中", "已关闭")
PENDING = "待处理"
ASSIGNED = "处理中"
"""分派后工单的状态：从"待处理"（或原来的"处理中"）变为"处理中"并挂上处理组。"""

# (处理组, 组长, 组长邮箱)
GROUPS: tuple[tuple[str, str, str], ...] = (
    ("一线组", "赵敏", "zhao.min@example.com"),
    ("二线组", "钱强", "qian.qiang@example.com"),
    ("售后组", "孙丽", "sun.li@example.com"),
    ("技术支持组", "周杰", "zhou.jie@example.com"),
)
GROUP_NAMES: tuple[str, ...] = tuple(name for name, _, _ in GROUPS)

DEFAULT_SEED = 20261021

_CREATE_SQL = """
CREATE TABLE tickets (
    ticket_id TEXT PRIMARY KEY,
    system TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    assignee_group TEXT,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE support_groups (
    name TEXT PRIMARY KEY,
    leader TEXT NOT NULL,
    leader_email TEXT NOT NULL
);
CREATE TABLE notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

TABLE_DOCS: dict[str, tuple[str, dict[str, str]]] = {
    "tickets": (
        "工单，每行一张",
        {
            "ticket_id": "工单编号（如 T1001）",
            "system": "来源系统：客服系统 / 订单系统",
            "category": "工单类别：退款 / 物流 / 咨询 / 投诉",
            "status": "工单状态：待处理 / 处理中 / 已关闭",
            "assignee_group": "当前处理组，NULL 表示尚未分派",
        },
    ),
    "support_groups": (
        "处理组与组长",
        {"name": "处理组名称", "leader": "组长姓名", "leader_email": "组长邮箱（发通知用）"},
    ),
    "notices": (
        "已发出的通知记录（send_notice 写入）",
        {"recipient": "收件人邮箱", "subject": "主题", "body": "正文"},
    ),
}


class Ticket(NamedTuple):
    ticket_id: str
    system: str
    title: str
    category: str
    status: str
    assignee_group: str | None
    description: str
    created_at: str


def generate_tickets(seed: int = DEFAULT_SEED) -> list[Ticket]:
    """固定的工单集合：每个系统 × 类别都有 2 张待处理未分派、1 张处理中（已分派给
    一线组）、1 张已关闭，保证任意"系统 × 类别 × 状态"采样都有明确答案。"""
    rng = random.Random(seed)
    tickets: list[Ticket] = []
    serial = 1000
    for system in SYSTEMS:
        for category in CATEGORIES:
            for status, assignee in (
                (PENDING, None),
                (PENDING, None),
                (ASSIGNED, "一线组"),
                ("已关闭", "一线组"),
            ):
                serial += 1
                month = rng.randint(1, 9)
                day = rng.randint(1, 28)
                tickets.append(
                    Ticket(
                        ticket_id=f"T{serial}",
                        system=system,
                        title=f"{category}问题：{system}工单 T{serial}",
                        category=category,
                        status=status,
                        assignee_group=assignee,
                        description=f"客户在{system}提交的{category}类问题，需要跟进处理。",
                        created_at=f"2026-{month:02d}-{day:02d} 10:00",
                    )
                )
    return tickets


def build_database(path: Path, tickets: list[Ticket]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(_CREATE_SQL)
        conn.executemany("INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tickets)
        conn.executemany("INSERT INTO support_groups VALUES (?, ?, ?)", GROUPS)
    conn.close()


def read_tickets(path: Path) -> list[dict[str, Any]]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM tickets ORDER BY ticket_id").fetchall()
        return [dict(row) for row in rows]


def read_notices(path: Path) -> list[dict[str, Any]]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM notices ORDER BY id").fetchall()
        return [dict(row) for row in rows]
