"""入口裁剪（DESIGN 11；决策点 D7 tool.admission）：慢通道的工具输出进入上下文之前，
把与当前任务无关的大段内容移出，存档后留一行指针。

- 只处理超过 `min_chars`（默认 4000 字符）的输出。JSON 输出先摊成"一个元素一行"的文本
  视图，长文本字段按原文分行，这样日志、表格行和文档正文都能按行处理。
- 规则兜底由代码完成、不问 Jev：含 error / exception / traceback / fail（以及中文的错误、
  异常、失败，大小写不敏感）的行强制保留；完全重复的行只留第一次出现，并注明出现次数。
- 其余的行按 `chunk_chars` 切块（强制保留的行是块的分界），每块问一次 D7："这一段对完成
  当前任务是否仍然需要？"。只有 D7 为 active 且 yes 概率低于阈值（decisions.yaml，现为 0.50）
  的块才移出；shadow 只记账，off 不提问；决策后端不可用时保留原文。
- 相邻的移出块合并存档为一个 blob，原位置留一行指针，慢通道可以用 `expand` 工具取回。
- 轨迹里仍记录工具输出原文（技能工坊要看完整结果），裁剪只影响交给大模型的上下文。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from habit_agent.decision import DecisionClient, DecisionError, Question, assemble_state
from habit_agent.events import EventType
from habit_agent.llm import ToolSpec
from habit_agent.metering import Meter
from habit_agent.tools_sdk import ToolResult

Emit = Callable[[EventType, dict[str, Any]], None]

EXPAND_TOOL = "expand"
"""取回存档的工具名（DESIGN 11）。只在开启入口裁剪时提供给慢通道。"""

EXPAND_SPEC = ToolSpec(
    name=EXPAND_TOOL,
    description=(
        "取回被入口裁剪移出上下文的一段工具输出。工具输出里出现「[已存档 #blob_N：…]」"
        "这样的指针时，如果完成任务需要那部分内容，用指针里的 id 调用本工具。"
    ),
    parameters={
        "type": "object",
        "required": ["blob_id"],
        "properties": {"blob_id": {"type": "string", "description": "存档 id，如 blob_1"}},
    },
)

EXPAND_HINT = (
    "\n- 过长的工具输出里，与任务无关的部分会被移出，原位置留一行「[已存档 #blob_N：…]」；"
    "需要那部分内容时调用 expand 工具取回。"
)

D7_POINT = "D7"
D7_TEXT = (
    "The state holds the user's current task and one chunk of a tool's output, shown before "
    "the chunk enters the assistant's working context. Is this chunk still needed to complete "
    "the task? Answer yes if it holds data, identifiers or details the task may rely on; "
    "answer no only if it is clearly unrelated to the task."
)

FORCED_KEEP = re.compile(r"error|exception|traceback|fail|错误|异常|失败", re.IGNORECASE)
FOLD_MIN_CHARS = 4
"""短于这个长度的行（括号、空行）不参与折叠，它们重复是结构使然。"""

DEFAULT_MIN_CHARS = 4000
DEFAULT_CHUNK_CHARS = 1200

_BLOB_ID = re.compile(r"blob_\d+")


def estimate_tokens(text: str) -> int:
    """粗略估计 token 数：中日韩字符约 0.6 token / 字，其余约 4 字符 / token。

    只用于展示裁剪省下的量；实际消耗以大模型返回的 usage 为准。
    """
    wide = sum(1 for char in text if ord(char) >= 0x2E80)
    return round(wide * 0.6 + (len(text) - wide) / 4)


class ContextArchive:
    """一条慢通道轨迹的存档目录：`<root>/blob_N.txt`。"""

    def __init__(self, root: Path):
        self._root = root
        self._next = 1

    def put(self, text: str) -> str:
        blob_id = f"blob_{self._next}"
        self._next += 1
        self._root.mkdir(parents=True, exist_ok=True)
        (self._root / f"{blob_id}.txt").write_text(text, encoding="utf-8")
        return blob_id

    def get(self, blob_id: str) -> str | None:
        if not _BLOB_ID.fullmatch(blob_id):
            return None
        path = self._root / f"{blob_id}.txt"
        return path.read_text(encoding="utf-8") if path.is_file() else None


@dataclass(frozen=True)
class _Line:
    text: str
    number: int
    """在文本视图里的行号（从 1 开始，折叠前）。"""
    forced: bool = False


@dataclass
class _Chunk:
    lines: list[_Line]
    archived: bool = False

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


class ContextPruner:
    """一条请求的慢通道里用的入口裁剪器。"""

    def __init__(
        self,
        decisions: DecisionClient,
        archive: ContextArchive,
        *,
        task: str,
        request_id: str,
        trace_id: str,
        meter: Meter,
        emit: Emit,
        min_chars: int = DEFAULT_MIN_CHARS,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
    ):
        self._decisions = decisions
        self._archive = archive
        self._task = task
        self._request_id = request_id
        self._trace_id = trace_id
        self._meter = meter
        self._emit = emit
        self._min_chars = min_chars
        self._chunk_chars = chunk_chars

    def admit(self, *, step: int, tool: str, args: Mapping[str, Any], content: str) -> str:
        """返回交给大模型的内容。超过阈值的输出都发一条 `context_pruned`（全部保留时也发，
        界面据此说明"问过了、都留下"）；没有任何改动时原样返回 `content`。"""
        if len(content) <= self._min_chars:
            return content
        view = _split_long(_text_view(content), self._chunk_chars)
        lines, folded = _fold(view)
        chunks = self._chunks(lines)
        call = f"{tool}({json.dumps(dict(args), ensure_ascii=False, default=str)})"
        asked = 0
        for index, chunk in enumerate(chunks, 1):
            if chunk.lines[0].forced:
                continue
            asked += 1
            chunk.archived = self._should_archive(chunk, call, index, len(chunks))
        changed = folded > 0 or any(chunk.archived for chunk in chunks)

        output: list[str] = []
        archived: list[dict[str, Any]] = []
        span: list[_Line] = []

        def flush() -> None:
            if not span:
                return
            text = "\n".join(line.text for line in span)
            blob_id = self._archive.put(text)
            first, last = span[0].number, span[-1].number
            output.append(
                f"[已存档 #{blob_id}：{tool} 输出第 {first}-{last} 行（{len(span)} 行，"
                f"{len(text)} 字符），可调用 expand({blob_id}) 取回]"
            )
            archived.append(
                {
                    "blob_id": blob_id,
                    "first_line": first,
                    "last_line": last,
                    "lines": len(span),
                    "chars": len(text),
                }
            )
            span.clear()

        for chunk in chunks:
            if chunk.archived:
                span.extend(chunk.lines)
                continue
            flush()
            output.extend(line.text for line in chunk.lines)
        flush()

        # 全部保留且没有可折叠的行时，交给模型的仍是原文（不换成文本视图）
        pruned = "\n".join(output) if changed else content
        original_tokens, pruned_tokens = estimate_tokens(content), estimate_tokens(pruned)
        self._emit(
            "context_pruned",
            {
                "step": step,
                "tool": tool,
                "original_chars": len(content),
                "pruned_chars": len(pruned),
                "original_tokens": original_tokens,
                "pruned_tokens": pruned_tokens,
                "saved_tokens": original_tokens - pruned_tokens,
                "chunks": len(chunks),
                "asked": asked,
                "archived": archived,
                "folded_lines": folded,
                "forced_lines": sum(1 for line in lines if line.forced),
            },
        )
        return pruned

    def expand(self, arguments: Mapping[str, Any] | None) -> ToolResult:
        """`expand` 工具：按 id 取回存档原文。取回的内容不再裁剪。"""
        blob_id = (arguments or {}).get("blob_id")
        if isinstance(blob_id, str):
            blob_id = blob_id.strip().lstrip("#")
        text = self._archive.get(blob_id) if isinstance(blob_id, str) else None
        if text is None:
            return ToolResult(
                tool=EXPAND_TOOL,
                ok=False,
                output=None,
                error=f"没有这个存档：{blob_id}。请使用工具输出里「[已存档 #blob_N：…]」中的 id",
                latency_ms=0,
            )
        return ToolResult(tool=EXPAND_TOOL, ok=True, output=text, error=None, latency_ms=0)

    def _chunks(self, lines: list[_Line]) -> list[_Chunk]:
        """强制保留的行单独成块（不问 Jev）；其余相邻的行按字符数切块。"""
        chunks: list[_Chunk] = []
        current: list[_Line] = []
        size = 0
        for line in lines:
            if line.forced:
                if current:
                    chunks.append(_Chunk(current))
                    current, size = [], 0
                chunks.append(_Chunk([line]))
                continue
            if current and size + len(line.text) + 1 > self._chunk_chars:
                chunks.append(_Chunk(current))
                current, size = [], 0
            current.append(line)
            size += len(line.text) + 1
        if current:
            chunks.append(_Chunk(current))
        return chunks

    def _should_archive(self, chunk: _Chunk, call: str, index: int, total: int) -> bool:
        point = self._decisions.points[D7_POINT]
        first, last = chunk.lines[0].number, chunk.lines[-1].number
        state = assemble_state(
            point,
            {
                "task": self._task,
                "tool": call,
                "position": f"chunk {index} of {total}, lines {first}-{last} of the output",
                "chunk": chunk.text,
            },
        )
        question = Question(id=D7_POINT, point=D7_POINT, primitive="noul", text=D7_TEXT)
        try:
            decisions = self._decisions.ask(
                state,
                [question],
                request_id=self._request_id,
                trace_id=self._trace_id,
                meter=self._meter,
                emit=self._emit,
            )
        except DecisionError:
            return False
        return any(decision.governs and not decision.passed for decision in decisions)


def _text_view(content: str) -> list[str]:
    """把工具输出摊成行。JSON 对象 / 数组的每个元素占一行，含换行的字符串字段按原文分行。"""
    stripped = content.lstrip()
    if stripped[:1] in ("{", "["):
        try:
            value = json.loads(content)
        except ValueError:
            value = None
        if isinstance(value, list):
            return ["[", *(_compact(item) for item in value), "]"]
        if isinstance(value, dict):
            lines = ["{"]
            for key, item in value.items():
                name = json.dumps(key, ensure_ascii=False)
                if isinstance(item, list) and item:
                    lines += [f"{name}: [", *(_compact(element) for element in item), "]"]
                elif isinstance(item, str) and "\n" in item:
                    lines += [f"{name}:", *item.splitlines()]
                else:
                    lines.append(f"{name}: {_compact(item)}")
            lines.append("}")
            return lines
    return content.splitlines()


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _split_long(lines: list[str], limit: int) -> list[str]:
    out: list[str] = []
    for line in lines:
        if len(line) <= limit:
            out.append(line)
        else:
            out += [line[i : i + limit] for i in range(0, len(line), limit)]
    return out


def _fold(view: list[str]) -> tuple[list[_Line], int]:
    """完全重复的行只留第一次出现，并注明一共出现几次。返回 (行, 被折叠掉的行数)。"""
    counts = Counter(line for line in view if len(line.strip()) >= FOLD_MIN_CHARS)
    seen: set[str] = set()
    lines: list[_Line] = []
    folded = 0
    for number, text in enumerate(view, 1):
        repeats = counts.get(text, 0)
        if repeats > 1:
            if text in seen:
                folded += 1
                continue
            seen.add(text)
            text = f"{text}  [这一行在输出里共出现 {repeats} 次，其余 {repeats - 1} 次已折叠]"
        lines.append(_Line(text, number, forced=FORCED_KEEP.search(text) is not None))
    return lines, folded
