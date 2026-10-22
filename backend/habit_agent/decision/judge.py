"""降级决策后端：用大模型模拟打分（DESIGN 10；PRD 50；CONTEXT：降级）。

只在主后端（TypeSafe Jev）不可用时使用，保证演示和评测不中断。它没有 Jev 的校准质量，
给出的概率只用来让流程继续跑；`DecisionClient` 会把这次调用标成 `degraded`（账本和事件）。
问题文本、选项和状态原样交给模型，模型返回每个问题的概率分布。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from habit_agent.decision.types import BackendReply, DecisionError, Question, RawAnswer
from habit_agent.llm import ChatMessage, LLMClient, LLMError, ModelConfig

NAME = "llm_judge"
"""账本 `backend` 字段里的降级后端标识。"""

_SYSTEM_PROMPT = """You stand in for a decision service that answers one-shot judgement \
questions about an AI agent's state. You never see the expected answer, so answer from the \
state and the question text alone. Reply with a single JSON object mapping each question id \
to a probability distribution over its options, for example:
{"q1": {"yes": 0.82}, "q2": {"new": 0.6, "discard": 0.4}}
Rules:
- Noul questions have the single option "yes": give the probability that the answer is yes.
- Choice questions: give one probability per option label; the values must sum to 1.
- Score questions: give one probability per level; the values must sum to 1.
Output only that JSON object, with no commentary and no code fence."""

_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class LLMJudgeBackend:
    """降级决策后端：用大模型给出的概率分布模拟 Jev。"""

    name = NAME

    def __init__(self, llm: LLMClient, model: ModelConfig):
        self._llm = llm
        self._model = model

    @property
    def model_version(self) -> str:
        """请求时使用的模型名（降级后端不是 Jev，账本里记为这个模型）。"""
        return self._model.name

    def answer(self, state: Mapping[str, Any], questions: Sequence[Question]) -> BackendReply:
        messages = [
            ChatMessage(role="system", content=_SYSTEM_PROMPT),
            ChatMessage(role="user", content=_prompt(state, questions)),
        ]
        try:
            response = self._llm.complete(messages, model=self._model)
        except LLMError as exc:
            raise DecisionError(f"降级决策后端调用失败：{exc}") from None
        data = _json_object(response.content or "")
        if data is None:
            preview = (response.content or "")[:200]
            raise DecisionError(f"降级决策后端的输出不是 JSON 对象：{preview}")
        answers = {question.id: _answer(question, data.get(question.id)) for question in questions}
        return BackendReply(
            model=response.model,
            answers=answers,
            input_tokens=response.usage.input_tokens,
            raw={"judge": data},
        )


def _prompt(state: Mapping[str, Any], questions: Sequence[Question]) -> str:
    payload = {
        "state": dict(state),
        "questions": [
            {
                "id": question.id,
                "type": question.primitive,
                "text": question.text,
                "options": dict(question.options) if question.options is not None else None,
                "levels": list(question.levels) if question.levels is not None else None,
            }
            for question in questions
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _answer(question: Question, payload: Any) -> RawAnswer:
    if not isinstance(payload, Mapping):
        raise DecisionError(f"降级决策后端没有回答问题 {question.id}")
    if question.primitive == "noul":
        p = _prob(payload.get("yes"), question, "yes")
        return RawAnswer(
            probs={"yes": p},
            picked="yes" if p >= 0.5 else "no",
            score=None,
            raw={"type": "noul", "judge": {"yes": p}},
        )
    if question.primitive == "choice":
        labels = list(question.options or {})
        probs = _distribution(payload, labels, question)
        picked = max(probs, key=lambda label: probs[label])
        return RawAnswer(
            probs=probs,
            picked=picked,
            score=None,
            raw={"type": "choice", "judge": dict(probs), "choice": picked},
        )
    levels = [str(index) for index in range(len(question.levels or ()))]
    probs = _distribution(payload, levels, question)
    score = sum(int(level) * p for level, p in probs.items())
    return RawAnswer(
        probs=probs,
        picked=None,
        score=score,
        raw={"type": "score", "judge": dict(probs), "score": score},
    )


def _prob(value: Any, question: Question, label: str) -> float:
    """Noul 的 yes 概率：必须是数字，落在 0–1 之间。"""
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise DecisionError(f"降级决策后端对 {question.id} 的 {label} 不是数字：{value!r}")
    return min(1.0, max(0.0, float(value)))


def _weight(value: Any, question: Question, label: str) -> float:
    """分布里的一个权重：只要求是非负数字，不必 ≤ 1（归一化时再摊平）。"""
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise DecisionError(f"降级决策后端对 {question.id} 的 {label} 不是数字：{value!r}")
    return max(0.0, float(value))


def _distribution(
    payload: Mapping[str, Any], labels: Sequence[str], question: Question
) -> dict[str, float]:
    weights = {label: _weight(payload.get(label, 0), question, label) for label in labels}
    total = sum(weights.values())
    if total <= 0:
        raise DecisionError(f"降级决策后端对 {question.id} 给出的概率全为 0")
    return {label: weight / total for label, weight in weights.items()}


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
