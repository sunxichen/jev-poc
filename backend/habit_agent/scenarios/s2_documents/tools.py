"""S2 的 mock 工具：列文件、读文件、导出 CSV（DESIGN 13.1）。

`list_files` 顺带给出 mock 文档系统记录的文档类型（合同 / 发票），技能脚本按请求的
文档类型筛选；`read_file` 返回文档正文（自然语言），字段要由模型抽取；`write_csv`
把整理好的字段写成 CSV 并把表格作为产物交给检查器。三个工具都是只读或"只产出文件"，
不改变外部状态，所以按 S1 的做法不声明副作用（ADR-0004）。
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from habit_agent.tools_sdk import Tool, ToolError, ToolReturn


class S2Tools:
    def __init__(self, root: Path, output_dir: Path, doc_types: Mapping[str, str]):
        self._root = root
        self._output_dir = output_dir
        self._doc_types = dict(doc_types)

    def all(self) -> list[Tool]:
        return [
            Tool(
                name="list_files",
                description=(
                    "列出 mock 文档目录里的文档文件；每个文件带 mock 文档系统记录的"
                    "文档类型（合同 / 发票）。不传 directory 时列出全部文件夹。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "directory": {
                            "type": "string",
                            "description": "文件夹名，如 contracts；不传则列出全部文件夹",
                        }
                    },
                },
                func=self.list_files,
            ),
            Tool(
                name="read_file",
                description="读取一份文档的正文（自然语言）。",
                parameters={
                    "type": "object",
                    "properties": {
                        "file": {
                            "type": "string",
                            "description": "文档路径，如 contracts/HT-2026-001.md",
                        }
                    },
                    "required": ["file"],
                },
                func=self.read_file,
            ),
            Tool(
                name="write_csv",
                description="把整理好的字段导出为 CSV 表格文件交给用户。",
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
                func=self.write_csv,
            ),
        ]

    def list_files(self, directory: str | None = None) -> dict[str, Any]:
        if directory is None:
            paths = sorted(self._root.rglob("*.md"))
        else:
            folder = self._root / directory
            if directory not in self._directories():
                known = "、".join(self._directories())
                raise ToolError(f"文件夹不存在：{directory}。可用的文件夹：{known}")
            paths = sorted(folder.glob("*.md"))
        return {"directory": directory, "files": [self._describe(path) for path in paths]}

    def read_file(self, file: str) -> dict[str, Any]:
        path = self._resolve(file)
        return {"file": self._relative(path), "text": path.read_text(encoding="utf-8")}

    def write_csv(self, filename: str, columns: list[str], rows: list[list[Any]]) -> ToolReturn:
        if any(len(row) != len(columns) for row in rows):
            raise ToolError("每一行的列数必须与 columns 一致")
        path = self._output_path(filename)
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

    def _describe(self, path: Path) -> dict[str, Any]:
        relative = self._relative(path)
        return {
            "file": relative,
            "name": path.name,
            "doc_type": self._doc_types.get(relative, ""),
            "chars": len(path.read_text(encoding="utf-8")),
        }

    def _resolve(self, file: str) -> Path:
        candidate = (self._root / file).resolve()
        root = self._root.resolve()
        if not candidate.is_relative_to(root) or candidate == root or not candidate.is_file():
            raise ToolError(f"文档不存在：{file}")
        return candidate

    def _relative(self, path: Path) -> str:
        return path.resolve().relative_to(self._root.resolve()).as_posix()

    def _directories(self) -> list[str]:
        return sorted({path.parent.name for path in self._root.rglob("*.md")})

    def _output_path(self, name: str) -> Path:
        stem = re.sub(r"[^\w\-]+", "_", name).strip("_") or "output"
        self._output_dir.mkdir(parents=True, exist_ok=True)
        return self._output_dir / f"{stem}.csv"
