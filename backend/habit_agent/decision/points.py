"""决策点配置与按帧组装状态（DESIGN 6、6.1；CONTEXT：决策点、帧、阈值、决策模式）。

D1–D7 的模式、原语、阈值和帧集中在 `decisions.yaml`。代码按帧组装状态：只放帧里
声明过的字段，并按声明截断；不允许"把整个上下文塞进去"。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import yaml

from habit_agent.decision.types import PRIMITIVES, Primitive, State

DecisionMode = Literal["active", "shadow", "off"]
MODES: tuple[DecisionMode, ...] = ("active", "shadow", "off")
POINT_IDS = ("D1", "D2", "D3", "D4", "D5", "D6", "D7")

DEFAULT_DECISIONS_FILE = Path(__file__).with_name("decisions.yaml")


class DecisionConfigError(ValueError):
    pass


@dataclass(frozen=True)
class FieldSpec:
    max_chars: int | None = None
    max_items: int | None = None
    max_chars_each: int | None = None
    field: str | None = None
    """列表元素是对象时只取这个字段。"""


@dataclass(frozen=True)
class Exclusion:
    field: str
    reason: str


@dataclass(frozen=True)
class Frame:
    include: Mapping[str, FieldSpec]
    exclude: tuple[Exclusion, ...] = ()


@dataclass(frozen=True)
class DecisionPoint:
    id: str
    """D1–D7。"""
    name: str
    """如 skill.match。"""
    mode: DecisionMode
    primitive: Primitive
    """主原语：这个决策点默认的问题形式。"""
    threshold: float
    frame: Frame
    alternates: tuple[Primitive, ...] = ()
    """额外允许的原语。多选枚举参数（S2 的字段列表）按设计文档拆成多个 Noul，
    所以 D3 同时接受 Choice 和 Noul；阈值按 yes 概率与 Choice 胜出项概率统一比较。"""

    @property
    def decision_id(self) -> str:
        """账本里的决策点标识，如 D1.skill.match。"""
        return f"{self.id}.{self.name}"

    @property
    def allowed_primitives(self) -> tuple[Primitive, ...]:
        return (self.primitive, *self.alternates)


@dataclass(frozen=True)
class DecisionPoints:
    points: Mapping[str, DecisionPoint] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> DecisionPoints:
        source = path or DEFAULT_DECISIONS_FILE
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise DecisionConfigError(f"{source}：顶层必须是映射")
        points = {pid: _parse_point(pid, body) for pid, body in data.items()}
        missing = [pid for pid in POINT_IDS if pid not in points]
        if missing:
            raise DecisionConfigError(f"{source}：缺少决策点 {', '.join(missing)}")
        return cls(points)

    def __getitem__(self, point_id: str) -> DecisionPoint:
        try:
            return self.points[point_id]
        except KeyError:
            raise KeyError(f"没有配置决策点 {point_id}") from None

    def with_mode(self, point_id: str, mode: DecisionMode) -> DecisionPoints:
        return self._with(point_id, mode=mode)

    def with_threshold(self, point_id: str, threshold: float) -> DecisionPoints:
        return self._with(point_id, threshold=threshold)

    def _with(self, point_id: str, **changes: Any) -> DecisionPoints:
        return DecisionPoints({**self.points, point_id: replace(self[point_id], **changes)})


def assemble_state(point: DecisionPoint, context: Mapping[str, Any]) -> State:
    """按决策点的帧，从上下文中取出声明过的字段并截断。上下文里没有的字段不出现。"""
    state: State = {}
    for name, spec in point.frame.include.items():
        if name in context and context[name] is not None:
            state[name] = _shape(context[name], spec)
    return state


def merge_states(*states: Mapping[str, Any]) -> State:
    """一次调用里问多个决策点时（如 D1 + D2），状态取各帧组装结果的并集。"""
    merged: State = {}
    for state in states:
        for key, value in state.items():
            if key in merged and merged[key] != value:
                raise ValueError(f"字段 {key} 在不同决策点的帧里截断方式不同，无法合并")
            merged[key] = value
    return merged


def _shape(value: Any, spec: FieldSpec) -> Any:
    if isinstance(value, str):
        return _cut(value, spec.max_chars)
    if isinstance(value, Mapping):
        items = list(value.items())[: spec.max_items]
        return {str(k): _item(v, spec) for k, v in items}
    if isinstance(value, Sequence):
        return [_item(v, spec) for v in list(value)[: spec.max_items]]
    return value


def _item(value: Any, spec: FieldSpec) -> Any:
    if spec.field is not None and isinstance(value, Mapping):
        value = value.get(spec.field)
    if isinstance(value, str):
        return _cut(value, spec.max_chars_each)
    return value


def _cut(text: str, limit: int | None) -> str:
    return text if limit is None else text[:limit]


_SPEC_KEYS = {"max_chars", "max_items", "max_chars_each", "field"}


def _parse_point(point_id: str, body: Any) -> DecisionPoint:
    where = f"决策点 {point_id}"
    if point_id not in POINT_IDS:
        raise DecisionConfigError(f"未知的决策点 {point_id}")
    if not isinstance(body, dict):
        raise DecisionConfigError(f"{where}：配置必须是映射")
    mode, raw_primitive = body.get("mode"), body.get("primitive")
    if mode not in MODES:
        raise DecisionConfigError(f"{where}：mode 必须是 {'/'.join(MODES)}")
    values: list[Any] = list(raw_primitive) if isinstance(raw_primitive, list) else [raw_primitive]
    if not values or any(item not in PRIMITIVES for item in values):
        allowed = "、".join(PRIMITIVES)
        raise DecisionConfigError(f"{where}：primitive 必须是 {allowed} 之一，或它们的列表")
    primitives: tuple[Primitive, ...] = tuple(values)
    threshold = body.get("threshold")
    if not isinstance(threshold, int | float) or (
        primitives != ("score",) and not 0 <= threshold <= 1
    ):
        raise DecisionConfigError(f"{where}：threshold 必须是 0–1 之间的数")
    frame = body.get("frame") or {}
    include_raw = frame.get("include") or {}
    if not include_raw:
        raise DecisionConfigError(f"{where}：frame.include 至少声明一个字段")
    include: dict[str, FieldSpec] = {}
    for name, spec in include_raw.items():
        spec = spec or {}
        unknown = set(spec) - _SPEC_KEYS
        if unknown:
            raise DecisionConfigError(f"{where}：字段 {name} 有未知的截断项 {sorted(unknown)}")
        include[name] = FieldSpec(**spec)
    exclude = tuple(
        Exclusion(field=str(item["field"]), reason=str(item["reason"]))
        for item in frame.get("exclude") or []
    )
    both = {item.field for item in exclude} & set(include)
    if both:
        raise DecisionConfigError(f"{where}：字段 {sorted(both)} 同时出现在 include 和 exclude")
    return DecisionPoint(
        id=point_id,
        name=str(body["name"]),
        mode=mode,
        primitive=primitives[0],
        threshold=float(threshold),
        frame=Frame(include=include, exclude=exclude),
        alternates=primitives[1:],
    )
