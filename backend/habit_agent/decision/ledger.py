"""决策账本：每次决策写一条记录（DESIGN 12；CONTEXT：决策账本）。

用 SQLite 存储，一个问题一行；同一次后端调用的各行共享 `call_id`、耗时和输入 token。
`outcome*` 字段由请求结束后的回填写入（11），写入时为空。报告和阈值扫描命令也属于 11。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

WallClock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class LedgerEntry:
    ts: str
    """写入时间（UTC，ISO 8601）。"""
    request_id: str | None
    trace_id: str | None
    call_id: str
    """同一次后端调用里的各个问题共享。"""
    decision_id: str
    """如 D5.trace.worth_distill。"""
    question_id: str
    mode: str
    """active / shadow（off 不调用，也不记账）。"""
    backend: str
    model_version: str
    """后端返回的实际模型版本。"""
    degraded: bool
    """是否由降级后端作答（降级在后续 ticket 接入，目前恒为 False）。"""
    replayed: bool
    """是否由录制回放层返回、没有经过后端。"""
    state_hash: str
    state_preview: str
    primitive: str
    question: str
    options: Any
    """Choice 的选项（标签 → 描述）或 Score 的等级；Noul 为 None。"""
    probs: dict[str, float]
    picked: str | None
    score: float | None
    threshold: float
    passed: bool
    latency_ms: int
    input_tokens: int | None
    """整次调用的输入 token（Jev 按输入计费）。"""
    raw: dict[str, Any]
    outcome: str | None = None
    """事后回填：最终结果是否正确（用于校准）。"""
    outcome_reason: str | None = None
    outcome_ts: str | None = None


_JSON_FIELDS = {"options", "probs", "raw"}
_BOOL_FIELDS = {"degraded", "replayed", "passed"}
_COLUMNS = [item.name for item in fields(LedgerEntry)]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    request_id TEXT,
    trace_id TEXT,
    call_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    backend TEXT NOT NULL,
    model_version TEXT NOT NULL,
    degraded INTEGER NOT NULL,
    replayed INTEGER NOT NULL,
    state_hash TEXT NOT NULL,
    state_preview TEXT NOT NULL,
    primitive TEXT NOT NULL,
    question TEXT NOT NULL,
    options TEXT,
    probs TEXT NOT NULL,
    picked TEXT,
    score REAL,
    threshold REAL NOT NULL,
    passed INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL,
    input_tokens INTEGER,
    raw TEXT NOT NULL,
    outcome TEXT,
    outcome_reason TEXT,
    outcome_ts TEXT
);
CREATE INDEX IF NOT EXISTS decisions_by_point ON decisions (decision_id);
CREATE INDEX IF NOT EXISTS decisions_by_request ON decisions (request_id);
"""


class Ledger:
    def __init__(self, path: Path):
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @property
    def path(self) -> Path:
        return self._path

    def record(self, entries: list[LedgerEntry]) -> None:
        placeholders = ", ".join("?" for _ in _COLUMNS)
        sql = f"INSERT INTO decisions ({', '.join(_COLUMNS)}) VALUES ({placeholders})"
        with self._connect() as conn:
            conn.executemany(sql, [_to_row(entry) for entry in entries])

    def entries(self, *, decision_id: str | None = None) -> list[LedgerEntry]:
        sql = f"SELECT {', '.join(_COLUMNS)} FROM decisions"
        params: tuple[Any, ...] = ()
        if decision_id is not None:
            sql += " WHERE decision_id = ?"
            params = (decision_id,)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY id", params).fetchall()
        return [_from_row(row) for row in rows]

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn


def _to_row(entry: LedgerEntry) -> tuple[Any, ...]:
    data = asdict(entry)
    values: list[Any] = []
    for name in _COLUMNS:
        value = data[name]
        if name in _JSON_FIELDS:
            value = None if value is None else json.dumps(value, ensure_ascii=False)
        elif name in _BOOL_FIELDS:
            value = int(value)
        values.append(value)
    return tuple(values)


def _from_row(row: sqlite3.Row) -> LedgerEntry:
    data: dict[str, Any] = {}
    for name in _COLUMNS:
        value = row[name]
        if name in _JSON_FIELDS:
            value = None if value is None else json.loads(value)
        elif name in _BOOL_FIELDS:
            value = bool(value)
        data[name] = value
    return LedgerEntry(**data)
