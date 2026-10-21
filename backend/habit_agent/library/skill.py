"""技能与技能版本的数据结构，以及它们在磁盘上的文件格式（DESIGN 8）。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

SkillStatus = Literal["active", "candidate", "disabled"]
FillBy = Literal["rule", "jev_choice", "llm"]
FILL_BY_VALUES: tuple[FillBy, ...] = ("rule", "jev_choice", "llm")

SKILL_FILE = "SKILL.md"
SCHEMA_FILE = "params.schema.json"
SCRIPT_FILE = "run.py"
CASES_FILE = "tests/cases.jsonl"
META_FILE = "meta.json"
CHANGELOG_FILE = "CHANGELOG.md"
VERSIONS_DIR = "versions"

_NO_PITFALLS = "（暂无）"


@dataclass(frozen=True)
class RegressionCase:
    """回归用例：技能参数 + 期望结果。判卷用场景检查器和真实参数。"""

    params: dict[str, Any]
    scenario: str
    truth: dict[str, Any]
    """检查器使用的真实参数（场景口径），不一定与技能参数同名。"""
    expected: dict[str, Any]
    """来源轨迹的最终结果（回答与产物），供人和模型参考。"""
    source_trace: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "params": self.params,
            "scenario": self.scenario,
            "truth": self.truth,
            "expected": self.expected,
            "source_trace": self.source_trace,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RegressionCase:
        return cls(
            params=dict(data["params"]),
            scenario=str(data["scenario"]),
            truth=dict(data["truth"]),
            expected=dict(data.get("expected") or {}),
            source_trace=str(data["source_trace"]),
        )


@dataclass(frozen=True)
class SkillContent:
    """技能工坊产出的技能内容：说明、参数定义、技能脚本和回归用例。"""

    name: str
    description: str
    """SKILL.md「做什么」一节，给人看。"""
    when_to_use: str
    """英文（ADR-0003），D1 的选项文本。"""
    not_for: str
    """英文，并入 D1 的选项描述。"""
    preconditions: tuple[str, ...]
    """英文是非问题，D2 使用。"""
    params_schema: dict[str, Any]
    script: str
    cases: tuple[RegressionCase, ...]
    pitfalls: str = _NO_PITFALLS
    """SKILL.md「已知坑」一节，由修复沉淀。"""


@dataclass(frozen=True)
class SkillVersion(SkillContent):
    """技能的一次不可变快照。"""

    version: int = 1
    status: SkillStatus = "active"
    source_traces: tuple[str, ...] = field(default_factory=tuple)


def render_skill_md(skill: SkillVersion) -> str:
    """SKILL.md：frontmatter 的值一律写成 JSON（JSON 是 YAML 的子集），读回时不需要 YAML 库。"""
    dump = _json
    lines = [
        "---",
        f"name: {dump(skill.name)}",
        f"version: {skill.version}",
        f"when_to_use: {dump(skill.when_to_use)}",
        f"not_for: {dump(skill.not_for)}",
        "preconditions:",
        *(f"  - {dump(item)}" for item in skill.preconditions),
        f"status: {dump(skill.status)}",
        f"source_traces: {dump(list(skill.source_traces))}",
        "---",
        "",
        "## 做什么",
        "",
        skill.description.strip(),
        "",
        "## 已知坑",
        "",
        skill.pitfalls.strip() or _NO_PITFALLS,
        "",
    ]
    return "\n".join(lines)


def parse_skill_md(text: str) -> tuple[dict[str, Any], dict[str, str]]:
    """返回 (frontmatter, 正文各节)。"""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("SKILL.md 缺少 frontmatter")
    end = lines.index("---", 1)
    front: dict[str, Any] = {}
    current_list: list[Any] | None = None
    for line in lines[1:end]:
        if line.startswith("  - ") and current_list is not None:
            current_list.append(json.loads(line[4:]))
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if value:
            front[key] = json.loads(value)
            current_list = None
        else:
            current_list = front[key] = []

    sections: dict[str, str] = {}
    heading: str | None = None
    body: list[str] = []
    for line in lines[end + 1 :]:
        if line.startswith("## "):
            if heading is not None:
                sections[heading] = "\n".join(body).strip()
            heading, body = line[3:].strip(), []
        else:
            body.append(line)
    if heading is not None:
        sections[heading] = "\n".join(body).strip()
    return front, sections


def render_cases(cases: tuple[RegressionCase, ...]) -> str:
    return "".join(_json(case.to_dict()) + "\n" for case in cases)


def parse_cases(text: str) -> tuple[RegressionCase, ...]:
    return tuple(RegressionCase.from_dict(json.loads(line)) for line in text.splitlines() if line)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
