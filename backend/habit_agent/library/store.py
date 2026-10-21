"""技能库：某次运行中所有技能及其版本历史的集合。

磁盘结构沿用 DESIGN 8.1，每个技能一个目录：

    <name>/SKILL.md  params.schema.json  run.py  tests/cases.jsonl
           meta.json  CHANGELOG.md  versions/v<N>/（该版本的前四个文件）

顶层四个文件是当前版本；`versions/v<N>/` 是每个版本入库时的不可变快照（含当前版本）。
`meta.json` 由程序维护技能状态、当前版本号和使用统计。技能库根目录是一个独立的
git 仓库（ADR-0008），每次入库自动提交。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import fields
from pathlib import Path
from typing import Any

from habit_agent.library.git import Commit, LibraryRepo
from habit_agent.library.skill import (
    CASES_FILE,
    CHANGELOG_FILE,
    META_FILE,
    SCHEMA_FILE,
    SCRIPT_FILE,
    SKILL_FILE,
    VERSIONS_DIR,
    SkillContent,
    SkillStatus,
    SkillVersion,
    parse_cases,
    parse_skill_md,
    render_cases,
    render_skill_md,
)

SKILL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


class SkillExistsError(ValueError):
    pass


class SkillLibrary:
    def __init__(self, root: Path):
        self._root = root
        root.mkdir(parents=True, exist_ok=True)
        self._repo = LibraryRepo(root)
        self._repo.ensure()

    @property
    def root(self) -> Path:
        return self._root

    def skill_names(self) -> list[str]:
        return sorted(path.name for path in self._root.iterdir() if (path / SKILL_FILE).is_file())

    def is_empty(self) -> bool:
        return not self.skill_names()

    def available_name(self, name: str) -> str:
        """`name` 未被占用时原样返回，否则加数字后缀。"""
        taken = set(self.skill_names())
        candidate, suffix = name, 2
        while candidate in taken:
            candidate, suffix = f"{name}_{suffix}", suffix + 1
        return candidate

    def admit(
        self,
        content: SkillContent,
        *,
        source_trace: str,
        notes: Sequence[str] = (),
        review_reason: str | None = None,
    ) -> tuple[SkillVersion, Commit]:
        """以 v1、active 入库一个新技能，并提交到技能库仓库。

        `review_reason` 不为空时，技能在 meta.json 里标记为待人工复核（仍然 active）。
        """
        if not SKILL_NAME_PATTERN.fullmatch(content.name):
            raise ValueError(f"技能名不合法：{content.name}")
        skill_dir = self._root / content.name
        if skill_dir.exists():
            raise SkillExistsError(f"技能已存在：{content.name}")

        skill = SkillVersion(
            **{item.name: getattr(content, item.name) for item in fields(SkillContent)},
            version=1,
            status="active",
            source_traces=(source_trace,),
        )
        self._write_version_files(skill_dir, skill)
        self._write_version_files(skill_dir / VERSIONS_DIR / "v1", skill)
        self._write_meta(skill_dir, _new_meta(skill.status, skill.version, review_reason))
        changelog = [
            "# CHANGELOG",
            "",
            "## v1 · 归纳",
            "",
            f"- 来源轨迹：{source_trace}",
            *(f"- {note}" for note in notes),
            *([f"- 待复核：{review_reason}"] if review_reason else []),
            "",
        ]
        (skill_dir / CHANGELOG_FILE).write_text("\n".join(changelog), encoding="utf-8")
        commit = self._repo.commit_all(f"admit {skill.name} v1 (from {source_trace})")
        return skill, commit

    def get(self, name: str) -> SkillVersion:
        """技能的当前版本。"""
        skill_dir = self._skill_dir(name)
        return self._read_version_files(skill_dir, self.status(name))

    def read_version(self, name: str, version: int) -> SkillVersion:
        version_dir = self._skill_dir(name) / VERSIONS_DIR / f"v{version}"
        if not version_dir.is_dir():
            raise KeyError(f"技能 {name} 没有版本 v{version}")
        return self._read_version_files(version_dir, self.status(name))

    def versions(self, name: str) -> list[int]:
        versions_dir = self._skill_dir(name) / VERSIONS_DIR
        found = (re.fullmatch(r"v(\d+)", path.name) for path in versions_dir.iterdir())
        return sorted(int(match.group(1)) for match in found if match)

    def status(self, name: str) -> SkillStatus:
        return self.meta(name)["status"]

    def meta(self, name: str) -> dict[str, Any]:
        return json.loads((self._skill_dir(name) / META_FILE).read_text(encoding="utf-8"))

    def active_skills(self) -> list[SkillVersion]:
        return [self.get(name) for name in self.skill_names() if self.status(name) == "active"]

    def _skill_dir(self, name: str) -> Path:
        skill_dir = self._root / name
        if not (skill_dir / SKILL_FILE).is_file():
            raise KeyError(f"技能库中没有技能：{name}")
        return skill_dir

    @staticmethod
    def _write_version_files(directory: Path, skill: SkillVersion) -> None:
        (directory / "tests").mkdir(parents=True, exist_ok=True)
        (directory / SKILL_FILE).write_text(render_skill_md(skill), encoding="utf-8")
        (directory / SCHEMA_FILE).write_text(
            json.dumps(skill.params_schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        script = skill.script if skill.script.endswith("\n") else skill.script + "\n"
        (directory / SCRIPT_FILE).write_text(script, encoding="utf-8")
        (directory / CASES_FILE).write_text(render_cases(skill.cases), encoding="utf-8")

    @staticmethod
    def _read_version_files(directory: Path, status: SkillStatus) -> SkillVersion:
        front, sections = parse_skill_md((directory / SKILL_FILE).read_text(encoding="utf-8"))
        return SkillVersion(
            name=front["name"],
            description=sections.get("做什么", ""),
            when_to_use=front["when_to_use"],
            not_for=front["not_for"],
            preconditions=tuple(front.get("preconditions", [])),
            params_schema=json.loads((directory / SCHEMA_FILE).read_text(encoding="utf-8")),
            script=(directory / SCRIPT_FILE).read_text(encoding="utf-8"),
            cases=parse_cases((directory / CASES_FILE).read_text(encoding="utf-8")),
            pitfalls=sections.get("已知坑", ""),
            version=int(front["version"]),
            status=status,
            source_traces=tuple(front.get("source_traces", [])),
        )

    @staticmethod
    def _write_meta(skill_dir: Path, meta: dict[str, Any]) -> None:
        (skill_dir / META_FILE).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def _new_meta(status: SkillStatus, version: int, review_reason: str | None) -> dict[str, Any]:
    return {
        "status": status,
        "current_version": version,
        "review": {"needed": review_reason is not None, "reason": review_reason},
        "stats": {
            "matched": 0,
            "succeeded": 0,
            "exec_error": 0,
            "verify_failed": 0,
            "last_used": None,
        },
        "utility": None,
    }
