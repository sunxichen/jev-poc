"""评测集请求的措辞改写（DESIGN 13.3）：大模型把模板请求换一种说法，信息不增不减。

改写结果按场景给出的约束校验：必须原样包含的词、不能出现的词。不合格时把问题告诉模型
重写，最多 `max_attempts` 次；仍不合格就保留模板原文，并在评测集里标记没有改写。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from habit_agent.llm import ChatMessage, LLMClient, ModelConfig
from habit_agent.metering import TokenUsage
from habit_agent.scenarios import CaseDraft

REWRITE_STYLES: tuple[str, ...] = (
    "口语化，像同事随口一问",
    "正式、书面",
    "简短直接",
    "客气礼貌",
    "先交代一句用途，再提要求",
)
"""改写风格。生成器用固定种子为每条用例抽一个，让措辞有差异又可复现。"""

MAX_REQUEST_CHARS = 120

REWRITE_SYSTEM_PROMPT = """你负责为评测集改写用户请求的措辞。

把给出的中文业务请求换一种说法：意思、涉及的对象和数值、要求的交付形式都必须完全不变，
不能补充原句没有的信息（例如原句没提部门，改写后也不能出现部门），也不能删掉原句里的信息。
只输出改写后的一句请求，不要解释，不要加引号。"""

_QUOTES = "\"'“”‘’「」『』"


@dataclass(frozen=True)
class Rewrite:
    text: str
    rewritten: bool
    """False 表示所有尝试都不合格，`text` 是模板原文。"""
    attempts: int
    errors: list[str] = field(default_factory=list)
    usage: TokenUsage = TokenUsage()


def wording_problems(text: str, draft: CaseDraft) -> list[str]:
    """改写结果违反了哪些约束；为空表示合格。"""
    problems: list[str] = []
    if not text:
        return ["改写结果为空"]
    if "\n" in text:
        problems.append("改写结果必须是一句话，不能换行")
    if len(text) > MAX_REQUEST_CHARS:
        problems.append(f"改写结果太长（{len(text)} 字，上限 {MAX_REQUEST_CHARS}）")
    missing = [word for word in draft.required if word not in text]
    if missing:
        problems.append("缺少必须原样出现的词：" + "、".join(missing))
    present = [word for word in draft.forbidden if word in text]
    if present:
        problems.append("出现了不能出现的词：" + "、".join(present))
    return problems


class RequestRewriter:
    def __init__(self, llm: LLMClient, model: ModelConfig, *, max_attempts: int = 3):
        self._llm = llm
        self._model = model
        self._max_attempts = max_attempts

    @property
    def model_name(self) -> str:
        return self._model.name

    def rewrite(self, draft: CaseDraft, style: str) -> Rewrite:
        messages = [
            ChatMessage(role="system", content=REWRITE_SYSTEM_PROMPT),
            ChatMessage(role="user", content=_prompt(draft, style)),
        ]
        usage = TokenUsage()
        errors: list[str] = []
        for attempt in range(1, self._max_attempts + 1):
            response = self._llm.complete(messages, model=self._model)
            usage = usage + response.usage
            text = (response.content or "").strip().strip(_QUOTES).strip()
            problems = wording_problems(text, draft)
            if not problems:
                return Rewrite(text, True, attempt, errors, usage)
            errors.extend(problems)
            messages += [
                response.as_message(),
                ChatMessage(
                    role="user",
                    content="这一版不合格：" + "；".join(problems) + "。请按要求重写，只输出请求。",
                ),
            ]
        return Rewrite(draft.request, False, self._max_attempts, errors, usage)


def _prompt(draft: CaseDraft, style: str) -> str:
    required = "、".join(draft.required) or "（无）"
    forbidden = "、".join(draft.forbidden) or "（无）"
    lines = [
        f"原始请求：{draft.request}",
        f"用例说明：{draft.note or '（无）'}（改写后这一点必须保持不变）",
        f"改写风格：{style}",
        f"必须原样出现的词：{required}",
        f"不能出现的词：{forbidden}",
        "只输出改写后的请求。",
    ]
    return "\n".join(lines)
