"""S1 的 mock 工具：列出表、描述表、只读查询、导出表格、生成图表。"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from habit_agent.scenarios.s1_report.data import TABLE_DOCS
from habit_agent.tools_sdk import Tool, ToolError, ToolReturn

MAX_QUERY_ROWS = 200
CHART_TYPES = ("bar", "line", "pie")


class S1Tools:
    def __init__(self, db_path: Path, output_dir: Path):
        self._db_path = db_path
        self._output_dir = output_dir

    def all(self) -> list[Tool]:
        return [
            Tool(
                name="list_tables",
                description="列出报表数据库中的所有表及其用途和行数。",
                parameters={"type": "object", "properties": {}},
                func=self.list_tables,
            ),
            Tool(
                name="describe_table",
                description="查看一张表的字段、字段说明和几行样例数据。",
                parameters={
                    "type": "object",
                    "properties": {"table": {"type": "string", "description": "表名"}},
                    "required": ["table"],
                },
                func=self.describe_table,
            ),
            Tool(
                name="query_sql",
                description=(
                    f"在报表数据库（SQLite）上执行一条只读 SQL（SELECT / WITH），"
                    f"最多返回 {MAX_QUERY_ROWS} 行。"
                ),
                parameters={
                    "type": "object",
                    "properties": {"sql": {"type": "string", "description": "一条 SELECT 语句"}},
                    "required": ["sql"],
                },
                func=self.query_sql,
            ),
            Tool(
                name="write_excel",
                description="把数据导出为表格文件交给用户（mock：写成 CSV，可用 Excel 打开）。",
                parameters={
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "description": "文件名，不含扩展名"},
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {
                            "type": "array",
                            "items": {
                                "type": "array",
                                "items": {"type": ["string", "number", "integer", "null"]},
                            },
                        },
                    },
                    "required": ["filename", "columns", "rows"],
                },
                func=self.write_excel,
            ),
            Tool(
                name="make_chart",
                description="生成一张图表交给用户（mock：写成图表描述 JSON）。",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "chart_type": {"type": "string", "enum": list(CHART_TYPES)},
                        "labels": {"type": "array", "items": {"type": "string"}},
                        "values": {"type": "array", "items": {"type": "number"}},
                    },
                    "required": ["title", "chart_type", "labels", "values"],
                },
                func=self.make_chart,
            ),
        ]

    def list_tables(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            names = [row[0] for row in conn.execute(_TABLE_NAMES_SQL)]
            return [
                {
                    "table": name,
                    "description": TABLE_DOCS.get(name, ("", {}))[0],
                    "rows": conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0],
                }
                for name in names
            ]

    def describe_table(self, table: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            names = [row[0] for row in conn.execute(_TABLE_NAMES_SQL)]
            if table not in names:
                raise ToolError(f"表不存在：{table}。可用的表：{'、'.join(names)}")
            description, column_docs = TABLE_DOCS.get(table, ("", {}))
            columns = [
                {"name": row[1], "type": row[2], "description": column_docs.get(row[1], "")}
                for row in conn.execute(f'PRAGMA table_info("{table}")')
            ]
            cursor = conn.execute(f'SELECT * FROM "{table}" LIMIT 3')
            return {
                "table": table,
                "description": description,
                "columns": columns,
                "sample_rows": [list(row) for row in cursor.fetchall()],
            }

    def query_sql(self, sql: str) -> dict[str, Any]:
        statement = sql.strip().rstrip(";").strip()
        if not re.match(r"(?is)^(select|with)\b", statement) or ";" in statement:
            raise ToolError("query_sql 只允许一条只读查询（SELECT / WITH）")
        with closing(self._connect()) as conn:
            try:
                cursor = conn.execute(statement)
            except sqlite3.Error as exc:
                raise ToolError(f"SQL 执行错误：{exc}") from exc
            rows = cursor.fetchmany(MAX_QUERY_ROWS + 1)
            columns = [item[0] for item in cursor.description or []]
        return {
            "columns": columns,
            "rows": [list(row) for row in rows[:MAX_QUERY_ROWS]],
            "truncated": len(rows) > MAX_QUERY_ROWS,
        }

    def write_excel(self, filename: str, columns: list[str], rows: list[list[Any]]) -> ToolReturn:
        if any(len(row) != len(columns) for row in rows):
            raise ToolError("每一行的列数必须与 columns 一致")
        path = self._output_path(filename, ".csv")
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows(rows)
        artifact = {
            "kind": "table",
            "name": filename,
            "columns": list(columns),
            "rows": [list(row) for row in rows],
            "path": str(path),
        }
        return ToolReturn(output={"path": str(path), "rows": len(rows)}, artifact=artifact)

    def make_chart(
        self, title: str, chart_type: str, labels: list[str], values: list[float]
    ) -> ToolReturn:
        if chart_type not in CHART_TYPES:
            raise ToolError(f"chart_type 只能是 {'、'.join(CHART_TYPES)}")
        if len(labels) != len(values):
            raise ToolError("labels 与 values 的长度必须一致")
        spec = {"title": title, "chart_type": chart_type, "labels": labels, "values": values}
        path = self._output_path(title, ".chart.json")
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        artifact = {"kind": "chart", **spec, "path": str(path)}
        return ToolReturn(output={"path": str(path), "points": len(values)}, artifact=artifact)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)

    def _output_path(self, name: str, suffix: str) -> Path:
        stem = re.sub(r"[^\w\-]+", "_", name).strip("_") or "output"
        self._output_dir.mkdir(parents=True, exist_ok=True)
        return self._output_dir / f"{stem}{suffix}"


_TABLE_NAMES_SQL = "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
