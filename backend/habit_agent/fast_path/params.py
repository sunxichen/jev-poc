"""参数填充（DESIGN 7）：规则解析 → D3（Jev Choice）→ param_filler 模型 → schema 校验。

每个参数记录填充来源：rule、jev_choice（附把握）或 llm。规则只填 `x-fill-by: rule` 的参数
（月份、文件夹名）；D3 只问 `x-fill-by: jev_choice` 且有取值域的枚举参数，多选参数（type:
array，如 S2 的字段列表）按设计文档拆成每个候选值一个 Noul，把握不足时交给模型；规则和
D3 都没填上的参数（含开放文本参数）一次性交给 param_filler 模型，输出 JSON。D3 判为
"请求没有说明"的必填参数不交给模型，直接算缺失（由调用方反问）。最后检查必填参数并按
params.schema.json 校验。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from habit_agent.decision import Decision, DecisionClient, DecisionError, Question, assemble_state
from habit_agent.events import EventType
from habit_agent.fast_path.questions import NOT_STATED, enum_question, multi_enum_question
from habit_agent.forge.draft import params_errors
from habit_agent.library import SkillVersion
from habit_agent.llm import ChatMessage, LLMClient, LLMError, ModelConfig
from habit_agent.metering import Meter
from habit_agent.rules import parse_directories, parse_months
from habit_agent.trace import TraceRecorder

Emit = Callable[[EventType, dict[str, Any]], None]
FillSource = Literal["rule", "jev_choice", "llm"]

_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

_SYSTEM_PROMPT = """你负责为一个技能填写参数。今天是 {today}。
根据用户请求，为列出的每个参数给出取值，只输出一个 JSON 对象（参数名 → 取值），不要输出其他文字。
- 请求里没有提到、也无法确定的参数写 null，不要猜。
- 有 enum 的参数只能从 enum 里选；有 pattern 的参数必须匹配 pattern。"""


@dataclass(frozen=True)
class FilledParam:
    name: str
    value: Any
    source: FillSource
    prob: float | None = None
    """jev_choice 时 D3 胜出项的概率。"""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": self.value, "source": self.source, "prob": self.prob}


@dataclass(frozen=True)
class ParamFill:
    params: tuple[FilledParam, ...]
    missing: tuple[str, ...] = ()
    """填完后仍缺少的必填参数。"""
    errors: tuple[str, ...] = ()
    """schema 校验错误，或参数填充模型的输出无法使用。"""
    decisions: tuple[Decision, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    """D3 把握不足、决策后端失败等不影响结果的说明。"""

    @property
    def values(self) -> dict[str, Any]:
        return {item.name: item.value for item in self.params}


class ParamFiller:
    def __init__(self, *, llm: LLMClient, model: ModelConfig, decisions: DecisionClient):
        self._llm = llm
        self._model = model
        self._decisions = decisions

    def fill(
        self,
        skill: SkillVersion,
        request_text: str,
        *,
        today: date,
        request_id: str,
        recorder: TraceRecorder,
        meter: Meter,
        emit: Emit,
    ) -> ParamFill:
        schema = skill.params_schema
        properties: Mapping[str, Any] = schema.get("properties", {})
        required = set(schema.get("required", []))
        filled: dict[str, FilledParam] = {}
        unstated: set[str] = set()
        notes: list[str] = []

        def take(item: FilledParam) -> None:
            filled[item.name] = item
            emit("param_filled", {"skill": skill.name, **item.to_dict()})

        for name, spec in properties.items():
            if spec.get("x-fill-by") == "rule":
                value = _rule_value(spec, request_text, today)
                if value is not None:
                    take(FilledParam(name, value, "rule"))

        enum_params = {
            name: spec
            for name, spec in properties.items()
            if name not in filled and spec.get("x-fill-by") == "jev_choice" and _enum_values(spec)
        }
        decisions: list[Decision] = []
        if enum_params:
            point = self._decisions.points["D3"]
            questions = [
                question
                for name, spec in enum_params.items()
                for question in _enum_questions(name, spec)
            ]
            try:
                decisions = self._decisions.ask(
                    assemble_state(point, {"request": request_text}),
                    questions,
                    request_id=request_id,
                    trace_id=recorder.trace.trace_id,
                    meter=meter,
                    emit=emit,
                )
            except DecisionError as exc:
                notes.append(f"D3 决策后端不可用（{exc}），枚举参数交给模型填充")
            by_id = {decision.question.id: decision for decision in decisions}
            for name, spec in enum_params.items():
                values = _enum_values(spec)
                if _is_multi(spec):
                    taken = _multi_enum_value(name, values, by_id, notes)
                    if taken is not None:
                        take(FilledParam(name, taken[0], "jev_choice", taken[1]))
                else:
                    decision = by_id.get(f"D3.{name}")
                    if decision is None or not decision.governs:
                        continue
                    if decision.passed and decision.answer.picked == NOT_STATED:
                        if name in required:
                            unstated.add(name)
                        notes.append(f"D3 判断请求没有说明 {name}")
                    elif decision.passed and decision.answer.picked is not None:
                        value = _enum_value(values, decision.answer.picked)
                        take(FilledParam(name, value, "jev_choice", decision.answer.winner_prob))
                    else:
                        notes.append(
                            f"D3 对 {name} 把握不足（{decision.answer.picked} "
                            f"{decision.answer.winner_prob:.2f} < {decision.point.threshold:.2f}）"
                        )

        rest = {
            name: spec
            for name, spec in properties.items()
            if name not in filled and name not in unstated
        }
        errors: list[str] = []
        if rest:
            generated, error = self._generate(rest, request_text, today, recorder, meter)
            if error is not None:
                errors.append(error)
            for name, value in generated.items():
                take(FilledParam(name, value, "llm"))

        values = {name: item.value for name, item in filled.items()}
        missing = tuple(key for key in schema.get("required", []) if key not in values)
        if not errors and not missing:
            errors = params_errors(schema, values)
        return ParamFill(
            params=tuple(filled.values()),
            missing=missing,
            errors=tuple(errors),
            decisions=tuple(decisions),
            notes=tuple(notes),
        )

    def _generate(
        self,
        params: Mapping[str, Any],
        request_text: str,
        today: date,
        recorder: TraceRecorder,
        meter: Meter,
    ) -> tuple[dict[str, Any], str | None]:
        described = {
            name: {key: value for key, value in spec.items() if key != "x-fill-by"}
            for name, spec in params.items()
        }
        messages = [
            ChatMessage(role="system", content=_SYSTEM_PROMPT.format(today=today.isoformat())),
            ChatMessage(
                role="user",
                content=(
                    f"## 用户请求\n{request_text}\n\n## 待填参数\n"
                    + json.dumps(described, ensure_ascii=False, indent=2)
                ),
            ),
        ]
        try:
            response = self._llm.complete(messages, model=self._model)
        except LLMError as exc:
            return {}, f"参数填充模型调用失败：{exc}"
        meter.record_llm(response.usage, response.latency_ms)
        recorder.llm_call(response.model, response.usage, response.latency_ms)
        data = _json_object(response.content or "")
        if data is None:
            return {}, f"参数填充模型的输出不是 JSON 对象：{(response.content or '')[:200]}"
        return {k: v for k, v in data.items() if k in params and v is not None}, None


def _enum_values(spec: Mapping[str, Any]) -> list[Any]:
    """枚举参数的取值域：单选用 `enum`，多选（type: array）用 `items.enum`。"""
    values = spec.get("enum")
    if isinstance(values, list) and values:
        return list(values)
    if spec.get("type") == "array":
        items = spec.get("items")
        if isinstance(items, Mapping):
            nested = items.get("enum")
            if isinstance(nested, list) and nested:
                return list(nested)
    return []


def _is_multi(spec: Mapping[str, Any]) -> bool:
    return spec.get("type") == "array"


def _enum_questions(name: str, spec: Mapping[str, Any]) -> list[Question]:
    """单选枚举参数一个问题；多选枚举参数按设计文档拆成每个候选值一个 Noul。"""
    values = _enum_values(spec)
    if _is_multi(spec):
        return [multi_enum_question(name, value, index, spec) for index, value in enumerate(values)]
    return [enum_question(name, spec)]


def _multi_enum_value(
    name: str,
    values: list[Any],
    by_id: Mapping[str, Decision],
    notes: list[str],
) -> tuple[list[Any], float] | None:
    """多选参数的取值：每个候选值一个 Noul，yes 概率过阈值算"要"，低于 1-阈值算"不要"。

    中间地带（yes 概率落在两者之间）说明 Jev 对这个取值没把握，此时整个参数交给生成模型：
    只取"要"的那些会把没把握的字段静默漏掉，结果确认（D4）随后就会失败。一个都没选中时
    也交给模型。
    """
    picked: list[Any] = []
    probs: list[float] = []
    threshold: float | None = None
    unsure = False
    for index, value in enumerate(values):
        decision = by_id.get(f"D3.{name}.{index}")
        if decision is None or not decision.governs:
            continue
        threshold = decision.point.threshold
        if decision.passed:
            picked.append(value)
            probs.append(decision.answer.winner_prob)
        elif decision.answer.winner_prob > 1 - decision.point.threshold:
            unsure = True
    if unsure or not picked:
        if unsure:
            assert threshold is not None
            notes.append(f"D3 对 {name} 的取值把握不足（阈值 {threshold:.2f}），整个参数交给模型")
        return None
    return picked, min(probs)


def _rule_value(spec: Mapping[str, Any], request_text: str, today: date) -> str | None:
    """规则能唯一确定时返回取值。目前支持月份和文件夹名，取值须满足参数的 pattern。"""
    pattern = spec.get("pattern")
    if not isinstance(pattern, str):
        return None
    candidates = [
        candidate
        for candidate in (*parse_months(request_text, today), *parse_directories(request_text))
        if re.search(pattern, candidate)
    ]
    return candidates[0] if len(candidates) == 1 else None


def _enum_value(enum: list[Any], picked: str) -> Any:
    """D3 的选项标签是字符串，换回 enum 里的原始取值（可能是数字）。"""
    return next((value for value in enum if str(value) == picked), picked)


def _json_object(content: str) -> dict[str, Any] | None:
    text = content.strip()
    fenced = _FENCED.search(text)
    if fenced:
        text = fenced.group(1).strip()
    elif not text.startswith("{") and "{" in text:
        text = text[text.index("{") : text.rindex("}") + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None
