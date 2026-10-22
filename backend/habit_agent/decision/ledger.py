"""决策账本：每次决策写一条记录（DESIGN 12；CONTEXT：决策账本）。

用 SQLite 存储，一个问题一行；同一次后端调用的各行共享 `call_id`、耗时和输入 token。
请求结束后由检查器结论回填 `outcome` / `outcome_reason` / `outcome_ts`（`Ledger.backfill`）。
报告和阈值扫描见 `habit_agent.decision.analysis`。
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
    """是否由降级后端作答（主后端不可用时切换到 `LLMJudgeBackend`）。"""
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

    def entries(
        self, *, decision_id: str | None = None, request_id: str | None = None
    ) -> list[LedgerEntry]:
        sql = f"SELECT {', '.join(_COLUMNS)} FROM decisions"
        filters: list[str] = []
        params: list[Any] = []
        if decision_id is not None:
            filters.append("decision_id = ?")
            params.append(decision_id)
        if request_id is not None:
            filters.append("request_id = ?")
            params.append(request_id)
        if filters:
            sql += " WHERE " + " AND ".join(filters)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY id", tuple(params)).fetchall()
        return [_from_row(row) for row in rows]

    def backfill(self, request_id: str, *, outcome: str, reason: str | None, ts: str) -> int:
        """请求结束后回填真实结果（DESIGN 12 的 `outcome` 字段）。

        同一条请求可能有多行（D1/D2、D3、D4、D5/D6 各自一行，跨多次后端调用），全部一起更新。
        返回更新的行数。`outcome` 是检查器的结论（pass / fail），`reason` 是它的理由。
        """
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE decisions SET outcome = ?, outcome_reason = ?, outcome_ts = ? "
                "WHERE request_id = ?",
                (outcome, reason, ts, request_id),
            )
            updated = cursor.rowcount
        return updated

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
