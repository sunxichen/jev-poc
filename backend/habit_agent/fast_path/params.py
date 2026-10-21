"""参数填充（DESIGN 7）：规则解析 → D3（Jev Choice）→ param_filler 模型 → schema 校验。

每个参数记录填充来源：rule、jev_choice（附把握）或 llm。规则只填 `x-fill-by: rule` 的参数；
D3 只问 `x-fill-by: jev_choice` 且有 enum 的参数，把握不足时交给模型；规则和 D3 都没填上的
参数（含开放文本参数）一次性交给 param_filler 模型，输出 JSON。最后检查必填参数并按
params.schema.json 校验。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from habit_agent.decision import Decision, DecisionClient, DecisionError, assemble_state
from habit_agent.events import EventType
from habit_agent.fast_path.questions import enum_question
from habit_agent.forge.draft import params_errors
from habit_agent.library import SkillVersion
from habit_agent.llm import ChatMessage, LLMClient, LLMError, ModelConfig
from habit_agent.metering import Meter
from habit_agent.rules import parse_months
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
        filled: dict[str, FilledParam] = {}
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
            if name not in filled and spec.get("x-fill-by") == "jev_choice" and spec.get("enum")
        }
        decisions: list[Decision] = []
        if enum_params:
            point = self._decisions.points["D3"]
            try:
                decisions = self._decisions.ask(
                    assemble_state(point, {"request": request_text}),
                    [enum_question(name, spec) for name, spec in enum_params.items()],
                    request_id=request_id,
                    trace_id=recorder.trace.trace_id,
                    meter=meter,
                    emit=emit,
                )
            except DecisionError as exc:
                notes.append(f"D3 决策后端不可用（{exc}），枚举参数交给模型填充")
            for decision in decisions:
                name = decision.question.id.removeprefix("D3.")
                if decision.governs and decision.passed and decision.answer.picked is not None:
                    value = _enum_value(enum_params[name]["enum"], decision.answer.picked)
                    take(FilledParam(name, value, "jev_choice", decision.answer.winner_prob))
                elif decision.governs:
                    notes.append(
                        f"D3 对 {name} 把握不足（{decision.answer.picked} "
                        f"{decision.answer.winner_prob:.2f} < {decision.point.threshold:.2f}）"
                    )

        rest = {name: spec for name, spec in properties.items() if name not in filled}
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


def _rule_value(spec: Mapping[str, Any], request_text: str, today: date) -> str | None:
    """规则能唯一确定时返回取值。目前的规则只解析月份，取值须满足参数的 pattern。"""
    pattern = spec.get("pattern")
    if not isinstance(pattern, str):
        return None
    candidates = [m for m in parse_months(request_text, today) if re.search(pattern, m)]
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
