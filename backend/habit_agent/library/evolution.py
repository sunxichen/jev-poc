"""技能进化：版本时间线和两个版本之间的 diff（DESIGN 9.3、14.2「技能进化」区域）。

时间线记在 meta.json 的 `history` 里，与对应的改动在同一次提交中写入。diff 比较
`versions/v<N>/` 下的两份不可变快照，它们和技能的其他文件在同一个技能库仓库里。
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from habit_agent.library.skill import CASES_FILE, SCHEMA_FILE, SCRIPT_FILE, SKILL_FILE

UpgradeOperation = Literal["repair", "merge"]
"""升级版本的两种来源：修复失败的技能、把 D6 判为"合并到 X"的新轨迹并入技能 X。"""
HistoryKind = Literal["admitted", "upgraded", "rejected", "disabled"]
"""admitted：归纳入库 v1；upgraded：新版本成为当前版本；rejected：新版本没有通过验证，
当前版本保持不变（棘轮）；disabled：停用规则触发。"""

VERSION_FILES: tuple[str, ...] = (SKILL_FILE, SCHEMA_FILE, SCRIPT_FILE, CASES_FILE)


@dataclass(frozen=True)
class HistoryEntry:
    kind: HistoryKind
    version: int
    """admitted / upgraded 是新版本号；rejected / disabled 是当时的当前版本号。"""
    operation: Literal["distill", "repair", "merge"] | None = None
    source_trace: str | None = None
    at: str | None = None
    summary: str | None = None
    """改动说明（admitted / upgraded）或原因（rejected / disabled），中文。"""
    errors: tuple[str, ...] = field(default_factory=tuple)
    """rejected：没有通过验证的原因。"""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "version": self.version,
            "operation": self.operation,
            "source_trace": self.source_trace,
            "at": self.at,
            "summary": self.summary,
            "errors": list(self.errors),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HistoryEntry:
        return cls(
            kind=data["kind"],
            version=int(data["version"]),
            operation=data.get("operation"),
            source_trace=data.get("source_trace"),
            at=data.get("at"),
            summary=data.get("summary"),
            errors=tuple(data.get("errors") or ()),
        )


@dataclass(frozen=True)
class FileDiff:
    path: str
    """技能目录内的相对路径，如 run.py。"""
    unified: str
    """unified diff 文本；文件没有变化时为空字符串。"""

    @property
    def changed(self) -> bool:
        return bool(self.unified)


@dataclass(frozen=True)
class VersionDiff:
    name: str
    from_version: int
    to_version: int
    files: tuple[FileDiff, ...]

    @property
    def text(self) -> str:
        return "".join(item.unified for item in self.files)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "files": [
                {"path": item.path, "changed": item.changed, "diff": item.unified}
                for item in self.files
            ],
        }


def diff_versions(
    name: str, old_dir: Path, new_dir: Path, from_version: int, to_version: int
) -> VersionDiff:
    files = []
    for path in VERSION_FILES:
        old = _lines(old_dir / path)
        new = _lines(new_dir / path)
        unified = "".join(
            difflib.unified_diff(
                old, new, fromfile=f"v{from_version}/{path}", tofile=f"v{to_version}/{path}"
            )
        )
        files.append(FileDiff(path=path, unified=unified))
    return VersionDiff(name, from_version, to_version, tuple(files))


def _lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    return lines
