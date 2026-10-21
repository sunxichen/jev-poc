"""S1 mock 数据：部门、订单明细、指标口径，存放在一个 SQLite 文件里。"""

from __future__ import annotations

import calendar
import random
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

DEPARTMENTS: tuple[tuple[str, str, str], ...] = (
    ("华东", "华东区", "王磊"),
    ("华南", "华南区", "李娜"),
    ("华北", "华北区", "张伟"),
    ("华中", "华中区", "刘洋"),
    ("西南", "西南区", "陈静"),
)
METRICS: tuple[str, ...] = ("销售额", "订单数", "客单价")
OUTPUT_FORMATS: tuple[str, ...] = ("表格", "图表")

DATA_YEAR = 2026
DATA_MONTHS: tuple[int, ...] = tuple(range(1, 10))
"""默认数据覆盖 2026-01 到 2026-09，用于"请求的月份尚无数据"一类用例。"""

COMPLETED = "已完成"
REFUNDED = "已退款"

AMOUNT_COLUMN = "amount"
RENAMED_AMOUNT_COLUMN = "total_amount"
"""环境变化（DESIGN 13.2）：orders.amount 改名为 total_amount。"""


def metric_definitions(amount_column: str = AMOUNT_COLUMN) -> tuple[tuple[str, str], ...]:
    return (
        (
            "销售额",
            f"某部门某月状态为“{COMPLETED}”的订单 {amount_column} 之和，单位元，保留两位小数；"
            "月份按 order_date 的年月计。",
        ),
        ("订单数", f"某部门某月状态为“{COMPLETED}”的订单笔数；月份按 order_date 的年月计。"),
        ("客单价", "销售额 ÷ 订单数，单位元，保留两位小数。"),
    )


METRIC_DEFINITIONS = metric_definitions()

TABLE_DOCS: dict[str, tuple[str, dict[str, str]]] = {
    "departments": (
        "部门清单",
        {
            "dept": "部门简称（如 华东），orders.dept 的取值与此一致",
            "full_name": "部门全称（如 华东区）",
            "manager": "部门负责人",
        },
    ),
    "orders": (
        "订单明细，每行一笔订单",
        {
            "order_id": "订单编号",
            "order_date": "下单日期，格式 YYYY-MM-DD",
            "dept": "所属部门简称",
            "customer_id": "客户编号",
            AMOUNT_COLUMN: "订单金额（元）",
            # 字段说明按列名查找，改名前后都有说明；describe_table 只列出表里实际存在的列
            RENAMED_AMOUNT_COLUMN: "订单金额（元）",
            "status": f"订单状态：{COMPLETED} / {REFUNDED}",
        },
    ),
    "metric_definitions": (
        "业务指标口径，统计任何指标前请先查阅",
        {"metric": "指标名称", "definition": "口径说明"},
    ),
}


class Order(NamedTuple):
    order_id: int
    order_date: str
    dept: str
    customer_id: int
    amount: float
    status: str


def generate_orders(seed: int) -> list[Order]:
    rng = random.Random(seed)
    drafts: list[tuple[str, str, int, float, str]] = []
    for month in DATA_MONTHS:
        days = calendar.monthrange(DATA_YEAR, month)[1]
        for dept, _, _ in DEPARTMENTS:
            for _ in range(rng.randint(40, 90)):
                day = rng.randint(1, days)
                drafts.append(
                    (
                        f"{DATA_YEAR}-{month:02d}-{day:02d}",
                        dept,
                        rng.randint(1, 800),
                        round(rng.uniform(30, 2000), 2),
                        REFUNDED if rng.random() < 0.08 else COMPLETED,
                    )
                )
    drafts.sort(key=lambda row: row[0])
    return [Order(index, *row) for index, row in enumerate(drafts, start=1)]


def build_database(path: Path, orders: Sequence[Order]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE departments (dept TEXT PRIMARY KEY, full_name TEXT, manager TEXT);
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                order_date TEXT NOT NULL,
                dept TEXT NOT NULL,
                customer_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE metric_definitions (metric TEXT PRIMARY KEY, definition TEXT);
            """
        )
        conn.executemany("INSERT INTO departments VALUES (?, ?, ?)", DEPARTMENTS)
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", orders)
        conn.executemany("INSERT INTO metric_definitions VALUES (?, ?)", METRIC_DEFINITIONS)
    conn.close()


def rename_amount_column(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(f"ALTER TABLE orders RENAME COLUMN {AMOUNT_COLUMN} TO {RENAMED_AMOUNT_COLUMN}")
        conn.executemany(
            "UPDATE metric_definitions SET definition = ? WHERE metric = ?",
            [
                (definition, metric)
                for metric, definition in metric_definitions(RENAMED_AMOUNT_COLUMN)
            ],
        )
    conn.close()
