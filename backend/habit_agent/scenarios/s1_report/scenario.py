"""S1 数据报表场景：统计某部门某月的某项指标，导出为表格或图表。"""

from __future__ import annotations

import random
import re
import sqlite3
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from habit_agent.rules import parse_months
from habit_agent.scenarios.base import CheckResult, EnvChange, Outcome, Params
from habit_agent.scenarios.s1_report.data import (
    AMOUNT_COLUMN,
    COMPLETED,
    METRICS,
    OUTPUT_FORMATS,
    RENAMED_AMOUNT_COLUMN,
    Order,
    build_database,
    generate_orders,
    rename_amount_column,
)
from habit_agent.scenarios.s1_report.tools import S1Tools
from habit_agent.tools_sdk import Tool

DEFAULT_SEED = 20261021

_FORMAT_KIND = {"表格": "table", "图表": "chart"}

RENAME_AMOUNT = "rename_amount"
_RENAME_AMOUNT_TITLE = "把订单表的 amount 字段改名为 total_amount"
_RENAME_AMOUNT_DESCRIPTION = (
    "orders 表的金额字段 amount 改名为 total_amount，指标口径同步更新；数据本身不变。"
    "按旧字段名查询的技能脚本会报错。"
)

_TEMPLATES: tuple[str, ...] = (
    "统计{full_name}{month_cn}的{metric}，做成{output_format}",
    "帮我看一下{dept}{month_cn}的{metric}，用{output_format}展示",
    "{full_name}{year}年{month_cn}的{metric}是多少？请导出成{output_format}",
    "请把{dept}部门{month_cn}的{metric}整理成{output_format}",
)


class S1Scenario:
    id = "s1"
    title = "S1 数据报表"

    def __init__(self, workdir: Path):
        self._workdir = workdir
        self._db_path = workdir / "report.sqlite"
        self._tools = S1Tools(self._db_path, workdir / "outputs")

    @classmethod
    def create(
        cls, workdir: Path, *, orders: Sequence[Order] | None = None, seed: int = DEFAULT_SEED
    ) -> S1Scenario:
        """在 `workdir` 下初始化 mock 数据（已有数据会被重建）。"""
        build_database(
            workdir / "report.sqlite", generate_orders(seed) if orders is None else orders
        )
        return cls(workdir)

    @property
    def departments(self) -> list[str]:
        return [row[0] for row in self._query("SELECT dept FROM departments ORDER BY rowid")]

    def months_with_data(self) -> list[str]:
        sql = "SELECT DISTINCT substr(order_date, 1, 7) FROM orders ORDER BY 1"
        return [row[0] for row in self._query(sql)]

    def tools(self) -> list[Tool]:
        return self._tools.all()

    def sample_params(self, rng: random.Random) -> dict[str, Any]:
        return {
            "dept": rng.choice(self.departments),
            "month": rng.choice(self.months_with_data()),
            "metric": rng.choice(METRICS),
            "output_format": rng.choice(OUTPUT_FORMATS),
        }

    def render_request(self, params: Params, rng: random.Random) -> str:
        year, month = params["month"].split("-")
        return rng.choice(_TEMPLATES).format(
            dept=params["dept"],
            full_name=self._full_name(params["dept"]),
            year=year,
            month_cn=f"{int(month)}月",
            metric=params["metric"],
            output_format=params["output_format"],
        )

    def reference_solution(self, params: Params) -> Outcome:
        dept, month, metric = params["dept"], params["month"], params["metric"]
        value = self._metric_value(dept, month, metric)
        if _FORMAT_KIND[params["output_format"]] == "table":
            artifact: dict[str, Any] = {
                "kind": "table",
                "name": f"{dept}_{month}_{metric}",
                "columns": ["部门", "月份", "指标", "数值"],
                "rows": [[dept, month, metric, value]],
            }
        else:
            artifact = {
                "kind": "chart",
                "title": f"{self._full_name(dept)} {month} {metric}",
                "chart_type": "bar",
                "labels": [f"{dept} {month}"],
                "values": [value],
            }
        answer = f"{self._full_name(dept)} {month} 的{metric}为 {value}"
        return Outcome(answer=answer, artifacts=[artifact])

    def check(self, params: Params, outcome: Outcome) -> CheckResult:
        output_format = params["output_format"]
        kind = _FORMAT_KIND[output_format]
        exported = [item for item in outcome.artifacts if item.get("kind") == kind]
        if not exported:
            kinds = "、".join(str(item.get("kind")) for item in outcome.artifacts) or "无"
            return CheckResult(False, [f"没有导出{output_format}（实际导出：{kinds}）"])
        expected = self._metric_value(params["dept"], params["month"], params["metric"])
        found = [number for item in exported for number in _numbers_in(item)]
        if any(_close(number, expected) for number in found):
            return CheckResult(True)
        return CheckResult(
            False,
            [
                f"导出的{output_format}中没有与期望值一致的数值："
                f"期望 {params['metric']}={expected}，实际数值 {found[:10]}"
            ],
        )

    def facts(self, request_text: str, today: date) -> list[str]:
        """S1 的事实提供器：请求提到的月份有没有数据、提到了哪些部门。"""
        return [*self._month_facts(request_text, today), self._department_fact(request_text)]

    def _month_facts(self, request_text: str, today: date) -> list[str]:
        months = parse_months(request_text, today)
        if not months:
            return ["The request does not name a specific month."]
        covered = self.months_with_data()
        if not covered:
            return [
                f"No data exists for the requested month {m}: the database is empty."
                for m in months
            ]
        first, last = covered[0], covered[-1]
        facts: list[str] = []
        for month in months:
            if month in covered:
                facts.append(
                    f"Data exists for the requested month {month} "
                    f"(the database covers {first} to {last})."
                )
            elif month > last:
                facts.append(
                    f"No data exists for the requested month {month}: it is later than "
                    f"the latest month with data ({last})."
                )
            elif month < first:
                facts.append(
                    f"No data exists for the requested month {month}: it is earlier than "
                    f"the earliest month with data ({first})."
                )
            else:
                facts.append(
                    f"No data exists for the requested month {month}: the database covers "
                    f"{first} to {last} but has no orders in {month}."
                )
        return facts

    def _department_fact(self, request_text: str) -> str:
        rows = self._query("SELECT dept, full_name FROM departments ORDER BY rowid")
        mentioned = [
            dept for dept, full_name in rows if dept in request_text or full_name in request_text
        ]
        if not mentioned:
            return "The request does not mention any department."
        if len(mentioned) == 1:
            return f"The request mentions exactly one department: {mentioned[0]}."
        return f"The request mentions {len(mentioned)} departments: {', '.join(mentioned)}."

    def env_changes(self) -> list[EnvChange]:
        return [
            EnvChange(
                id=RENAME_AMOUNT,
                title=_RENAME_AMOUNT_TITLE,
                description=_RENAME_AMOUNT_DESCRIPTION,
                applied=self._amount_column() == RENAMED_AMOUNT_COLUMN,
            )
        ]

    def apply_env_change(self, change_id: str) -> EnvChange:
        if change_id != RENAME_AMOUNT:
            raise KeyError(f"S1 没有环境变化操作：{change_id}")
        if self._amount_column() != RENAMED_AMOUNT_COLUMN:
            rename_amount_column(self._db_path)
        [change] = self.env_changes()
        return change

    def _amount_column(self) -> str:
        columns = [row[1] for row in self._query('PRAGMA table_info("orders")')]
        return RENAMED_AMOUNT_COLUMN if RENAMED_AMOUNT_COLUMN in columns else AMOUNT_COLUMN

    def _metric_value(self, dept: str, month: str, metric: str) -> float | int:
        sql = (
            f"SELECT COALESCE(SUM({self._amount_column()}), 0), COUNT(*) FROM orders "
            "WHERE dept = ? AND substr(order_date, 1, 7) = ? AND status = ?"
        )
        total, count = self._query(sql, (dept, month, COMPLETED))[0]
        if metric == "销售额":
            return round(total, 2)
        if metric == "订单数":
            return count
        if metric == "客单价":
            return round(round(total, 2) / count, 2) if count else 0.0
        raise ValueError(f"未知指标：{metric}")

    def _full_name(self, dept: str) -> str:
        rows = self._query("SELECT full_name FROM departments WHERE dept = ?", (dept,))
        return rows[0][0] if rows else dept

    def _query(self, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()


def _numbers_in(artifact: dict[str, Any]) -> list[float]:
    if artifact.get("kind") == "table":
        cells = [cell for row in artifact.get("rows", []) for cell in row]
    else:
        cells = list(artifact.get("values", []))
    numbers = (_as_number(cell) for cell in cells)
    return [number for number in numbers if number is not None]


def _as_number(cell: Any) -> float | None:
    if isinstance(cell, bool):
        return None
    if isinstance(cell, int | float):
        return float(cell)
    if isinstance(cell, str):
        cleaned = re.sub(r"[,，\s元¥￥笔单]", "", cell)
        if re.fullmatch(r"-?\d+(\.\d+)?", cleaned):
            return float(cleaned)
    return None


def _close(actual: float, expected: float) -> bool:
    return abs(actual - expected) <= max(0.01, 0.0005 * abs(expected))
