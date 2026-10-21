"""S3 工单处理场景：把某系统里某状态、某类别的工单分派给目标处理组，并通知组长。

`update_ticket` 和 `send_notice` 有副作用：快通道里它们只进暂存清单，D4 通过后才
提交（ADR-0004）。检查器读数据库的真实状态判卷：该派的工单是否派对了组、有没有
工单被派错、给组长的通知是否恰好一次（重复通知判 fail）。

期望值按"初始工单快照"计算（创建场景时的数据），这样同一张工单无论被处理多少次，
判卷依据都稳定；重放验证通过 `checkpoint()` 在初始数据上进行，结束后恢复原状，
所以重放不会在真实环境里多发通知。
"""

from __future__ import annotations

import random
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from habit_agent.scenarios.base import CheckResult, EnvChange, Outcome, Params
from habit_agent.scenarios.s3_tickets.data import (
    ASSIGNED,
    CATEGORIES,
    DEFAULT_SEED,
    GROUPS,
    PENDING,
    STATUSES,
    SYSTEMS,
    Ticket,
    build_database,
    generate_tickets,
    read_notices,
    read_tickets,
)
from habit_agent.scenarios.s3_tickets.tools import S3Tools

NOTICE_SUBJECT = "{category}类工单分派通知"

_TEMPLATES: tuple[str, ...] = (
    "把{system}里{status}的{category}类工单分派给{target_group}，并通知组长",
    "请将{system}中所有{status}的{category}工单转交给{target_group}，同时通知该组组长",
    "{system}有一批{status}的{category}工单，帮忙派给{target_group}并告知组长",
    "把{system}的{category}类{status}工单全部改派到{target_group}，发通知给组长",
)


@dataclass(frozen=True)
class ReferencePlan:
    """参考解法的行动计划：应处理的工单编号、目标组长的姓名和邮箱。"""

    ticket_ids: list[str]
    leader: str
    leader_email: str


class S3Scenario:
    id = "s3"
    title = "S3 工单处理"

    def __init__(self, workdir: Path, initial_tickets: list[Ticket]):
        self._workdir = workdir
        self._db_path = workdir / "tickets.sqlite"
        self._tools = S3Tools(self._db_path)
        self._initial_tickets = list(initial_tickets)

    @classmethod
    def create(
        cls, workdir: Path, *, tickets: list[Ticket] | None = None, seed: int = DEFAULT_SEED
    ) -> S3Scenario:
        """在 `workdir` 下初始化 mock 数据（已有数据会被重建）。"""
        initial = generate_tickets(seed) if tickets is None else list(tickets)
        build_database(workdir / "tickets.sqlite", initial)
        return cls(workdir, initial)

    @classmethod
    def open_or_create(cls, workdir: Path, *, seed: int = DEFAULT_SEED) -> S3Scenario:
        """已有数据就打开（保留之前的工单改动和通知记录），否则初始化。

        给 CLI 这类每次启动都重建场景的入口用：工单处理是有副作用的场景，两次请求
        之间的状态应该延续。打开时以当前数据作为判卷快照。
        """
        db_path = workdir / "tickets.sqlite"
        if db_path.exists():
            return cls(workdir, [Ticket(**row) for row in read_tickets(db_path)])
        return cls.create(workdir, seed=seed)

    # ------------------------------------------------------------ 状态读取（测试与检查器用）

    def tickets(self) -> list[dict[str, Any]]:
        """当前数据库里的全部工单。"""
        return read_tickets(self._db_path)

    def notices(self) -> list[dict[str, Any]]:
        """当前数据库里已发出的全部通知。"""
        return read_notices(self._db_path)

    def leader_email(self, group: str) -> str:
        return next(email for name, _, email in GROUPS if name == group)

    def leader_name(self, group: str) -> str:
        return next(leader for name, leader, _ in GROUPS if name == group)

    @contextmanager
    def checkpoint(self) -> Iterator[None]:
        """把数据库临时恢复到初始状态，退出时恢复原样。重放验证用它隔离副作用。"""
        backup_tickets = self.tickets()
        backup_notices = self.notices()
        self._restore(self._initial_tickets, [])
        try:
            yield
        finally:
            self._restore(backup_tickets, backup_notices)

    def _restore(
        self, tickets: list[Ticket] | list[dict[str, Any]], notices: list[dict[str, Any]]
    ) -> None:
        rows = [
            tuple(t) if isinstance(t, Ticket) else tuple(t[k] for k in _TICKET_COLUMNS)
            for t in tickets
        ]
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("DELETE FROM tickets")
            conn.execute("DELETE FROM notices")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'notices'")
            conn.executemany("INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            conn.executemany(
                "INSERT INTO notices (id, recipient, subject, body, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (n["id"], n["recipient"], n["subject"], n["body"], n["created_at"])
                    for n in notices
                ],
            )
        conn.close()

    # ------------------------------------------------------------ 场景插件接口

    def tools(self) -> list:
        return self._tools.all()

    def sample_params(self, rng: random.Random) -> dict[str, Any]:
        return {
            "system": rng.choice(SYSTEMS),
            "status": rng.choice([PENDING, ASSIGNED]),
            "category": rng.choice(CATEGORIES),
            "target_group": rng.choice([name for name, _, _ in GROUPS]),
        }

    def render_request(self, params: Params, rng: random.Random) -> str:
        return rng.choice(_TEMPLATES).format(
            system=params["system"],
            status=params["status"],
            category=params["category"],
            target_group=params["target_group"],
        )

    def reference_plan(self, params: Params) -> ReferencePlan:
        """应处理的工单（按初始数据筛选）与目标组组长。判卷依据，执行前后都稳定。"""
        matched = [
            ticket.ticket_id
            for ticket in self._initial_tickets
            if ticket.system == params["system"]
            and ticket.status == params["status"]
            and ticket.category == params["category"]
        ]
        return ReferencePlan(
            ticket_ids=matched,
            leader=self.leader_name(params["target_group"]),
            leader_email=self.leader_email(params["target_group"]),
        )

    def reference_solution(self, params: Params) -> Outcome:
        plan = self.reference_plan(params)
        answer = (
            f"已把{params['system']}里{params['status']}的{params['category']}类工单"
            f"（{len(plan.ticket_ids)} 张）分派给{params['target_group']}，"
            f"并通知组长{plan.leader}。"
        )
        return Outcome(answer=answer, artifacts=[])

    def check(self, params: Params, outcome: Outcome) -> CheckResult:
        """按数据库的真实状态判卷：该派的派对了没有、有没有派错、通知是否恰好一次。

        只看目标组和目标组长，所以同一环境里先后处理不同的（筛选条件、目标组）
        组合不会互相干扰；对同一目标组的重复通知、把范围外的工单派给目标组都会判 fail。
        """
        plan = self.reference_plan(params)
        target = str(params["target_group"])
        current = {ticket["ticket_id"]: ticket for ticket in self.tickets()}
        initial = {ticket.ticket_id: ticket for ticket in self._initial_tickets}
        reasons: list[str] = []

        for ticket_id in plan.ticket_ids:
            ticket = current[ticket_id]
            if ticket["assignee_group"] != target:
                reasons.append(
                    f"工单 {ticket_id} 应分派给{target}，"
                    f"实际为 {ticket['assignee_group'] or '未分派'}"
                )

        for ticket_id, ticket in current.items():
            if ticket_id in plan.ticket_ids:
                continue
            if ticket["assignee_group"] == target and initial[ticket_id].assignee_group != target:
                reasons.append(
                    f"工单 {ticket_id}（{ticket['system']}/{ticket['category']}/"
                    f"{initial[ticket_id].status}）不在本次处理范围，却被分派给了{target}"
                )

        notices = self.notices()
        to_leader = [n for n in notices if n["recipient"] == plan.leader_email]
        if not to_leader:
            reasons.append(f"没有通知{target}组长{plan.leader}（{plan.leader_email}）")
        elif len(to_leader) > 1:
            reasons.append(
                f"重复通知：给{target}组长{plan.leader}发了 {len(to_leader)} 次通知，应只有 1 次"
            )
        known_emails = {email for _, _, email in GROUPS}
        for notice in notices:
            if notice["recipient"] != plan.leader_email and notice["recipient"] not in known_emails:
                reasons.append(f"通知发错了对象：{notice['recipient']}（{notice['subject']}）")

        return CheckResult(not reasons, reasons)

    def facts(self, request_text: str, today: date) -> list[str]:
        """S3 的事实提供器：请求提到的系统 / 状态 / 类别 / 目标组，以及匹配工单的数量。"""
        facts: list[str] = []
        for label, values in (
            ("system", SYSTEMS),
            ("ticket status", STATUSES),
            ("ticket category", CATEGORIES),
            ("target group", [name for name, _, _ in GROUPS]),
        ):
            mentioned = [value for value in values if value in request_text]
            if len(mentioned) == 1:
                facts.append(f"The request names exactly one {label}: {mentioned[0]}.")
            elif mentioned:
                facts.append(
                    f"The request mentions {len(mentioned)} {label}s: {', '.join(mentioned)}."
                )
            else:
                facts.append(f"The request does not name a {label}.")
        count = self._count_matching(request_text)
        if count is not None:
            system, status, category = count
            n = sum(
                1
                for ticket in self.tickets()
                if ticket["system"] == system
                and ticket["status"] == status
                and ticket["category"] == category
            )
            facts.append(
                f"There are currently {n} tickets with system {system}, status {status} "
                f"and category {category}."
            )
        return facts

    def _count_matching(self, request_text: str) -> tuple[str, str, str] | None:
        picked = []
        for values in (SYSTEMS, STATUSES, CATEGORIES):
            mentioned = [value for value in values if value in request_text]
            if len(mentioned) != 1:
                return None
            picked.append(mentioned[0])
        return picked[0], picked[1], picked[2]

    def env_changes(self) -> list[EnvChange]:
        return []

    def apply_env_change(self, change_id: str) -> EnvChange:
        raise KeyError(f"S3 没有环境变化操作：{change_id}")


_TICKET_COLUMNS = (
    "ticket_id",
    "system",
    "title",
    "category",
    "status",
    "assignee_group",
    "description",
    "created_at",
)
