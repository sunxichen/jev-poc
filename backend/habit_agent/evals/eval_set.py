"""评测集（CONTEXT：评测集）：冻结的、按顺序排列的请求列表，存成 JSONL 文件。

第一行是头部（生成配置、实际比例、生成时的说明），之后按顺序是用例行和环境变化行。
环境变化行出现在它要生效的那条用例之前，评测运行逐行执行。
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast

from habit_agent.scenarios import CaseKind


@dataclass(frozen=True)
class EvalCase:
    index: int
    """在评测集里的序号（从 1 开始，只数用例，不数环境变化）。"""
    id: str
    scenario: str
    kind: CaseKind
    request: str
    """交给 HabitAgent 的请求原文（改写后的措辞）。"""
    template: str
    """改写之前的模板请求。"""
    truth: dict[str, Any]
    """真实参数：模拟用户按它回答反问，可判卷时检查器按它判卷。"""
    checkable: bool = True
    missing: tuple[str, ...] = ()
    note: str = ""
    rewritten: bool = False
    """措辞是否由大模型改写（改写不合格时保留模板原文）。"""
    style: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"type": "case", **asdict(self), "missing": list(self.missing)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvalCase:
        return cls(
            index=int(data["index"]),
            id=str(data["id"]),
            scenario=str(data["scenario"]),
            kind=cast(CaseKind, data["kind"]),
            request=str(data["request"]),
            template=str(data["template"]),
            truth=dict(data["truth"]),
            checkable=bool(data.get("checkable", True)),
            missing=tuple(data.get("missing", ())),
            note=str(data.get("note", "")),
            rewritten=bool(data.get("rewritten", False)),
            style=data.get("style"),
        )


@dataclass(frozen=True)
class EnvChangeStep:
    """在第 `before` 条用例之前执行场景 `scenario` 的环境变化 `change_id`。"""

    before: int
    scenario: str
    change_id: str
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"type": "env_change", **asdict(self)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EnvChangeStep:
        return cls(
            before=int(data["before"]),
            scenario=str(data["scenario"]),
            change_id=str(data["change_id"]),
            title=str(data.get("title", "")),
        )


@dataclass(frozen=True)
class EvalSetHeader:
    name: str
    seed: int
    today: str
    """评测运行使用的"今天"（ISO 日期）。请求里没写年份的月份按它补年份。"""
    total: int
    mix: dict[str, int]
    """各场景的实际条数。"""
    requested_mix: dict[str, int]
    """配置的场景比例（含未注册的场景）。"""
    kinds: dict[str, int]
    """各用例类型的实际条数。"""
    kind_ratios: dict[str, float]
    leading_normals: int
    rewrite_model: str | None
    """改写措辞用的模型；None 表示没有改写。"""
    notes: list[str] = field(default_factory=list)
    """生成时的说明：跳过的场景、重新分配的份额、跳过的环境变化等。"""

    def to_dict(self) -> dict[str, Any]:
        return {"type": "header", **asdict(self)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvalSetHeader:
        fields = {key: value for key, value in data.items() if key != "type"}
        return cls(**fields)


@dataclass(frozen=True)
class EvalSet:
    header: EvalSetHeader
    cases: tuple[EvalCase, ...]
    env_changes: tuple[EnvChangeStep, ...] = ()

    def steps(self) -> Iterator[EvalCase | EnvChangeStep]:
        """按执行顺序给出用例和环境变化：环境变化排在它要生效的那条用例之前。"""
        pending = sorted(self.env_changes, key=lambda step: step.before)
        for case in self.cases:
            while pending and pending[0].before <= case.index:
                yield pending.pop(0)
            yield case

    def to_jsonl(self) -> str:
        lines = [self.header.to_dict(), *(step.to_dict() for step in self.steps())]
        return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)

    def dump(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_jsonl(), encoding="utf-8")
        return path

    @classmethod
    def from_jsonl(cls, text: str) -> EvalSet:
        header: EvalSetHeader | None = None
        cases: list[EvalCase] = []
        changes: list[EnvChangeStep] = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            data = json.loads(line)
            kind = data.get("type")
            if kind == "header":
                header = EvalSetHeader.from_dict(data)
            elif kind == "case":
                cases.append(EvalCase.from_dict(data))
            elif kind == "env_change":
                changes.append(EnvChangeStep.from_dict(data))
            else:
                raise ValueError(f"评测集第 {number} 行的类型未知：{kind!r}")
        if header is None:
            raise ValueError("评测集缺少头部行")
        indexes = [case.index for case in cases]
        if indexes != list(range(1, len(cases) + 1)):
            raise ValueError("评测集用例序号必须从 1 开始连续递增")
        return cls(header=header, cases=tuple(cases), env_changes=tuple(changes))

    @classmethod
    def load(cls, path: Path) -> EvalSet:
        return cls.from_jsonl(path.read_text(encoding="utf-8"))
