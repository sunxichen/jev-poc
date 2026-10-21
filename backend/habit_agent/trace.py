"""轨迹：一次慢通道执行的完整事件记录（DESIGN 9.1，JSONL，每行一个事件）。

事件类型与字段固定为：
- request：content
- llm_call：model、input_tokens、output_tokens、cached_tokens、latency_ms
- tool_call：tool、args
- tool_result：tool、ok、output_ref、output_chars（工具输出原文存为 blob）
- final：content、checker（pass / fail；请求没有真实参数时为 null）
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from habit_agent.metering import TokenUsage
from habit_agent.scenarios import Verdict

_BLOB_PREFIX = "blob://"


@dataclass
class Trace:
    trace_id: str
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_jsonl(self) -> str:
        return "".join(
            json.dumps(event, ensure_ascii=False, default=str) + "\n" for event in self.events
        )


class TraceRecorder:
    def __init__(self, trace_id: str, blob_dir: Path):
        self._trace = Trace(trace_id)
        self._blob_dir = blob_dir

    @property
    def trace(self) -> Trace:
        return self._trace

    def request(self, content: str) -> None:
        self._append("request", content=content)

    def llm_call(self, model: str, usage: TokenUsage, latency_ms: int) -> None:
        self._append(
            "llm_call",
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_tokens=usage.cached_tokens,
            latency_ms=latency_ms,
        )

    def tool_call(self, tool: str, args: dict[str, Any]) -> None:
        self._append("tool_call", tool=tool, args=args)

    def tool_result(self, tool: str, ok: bool, output: str) -> None:
        seq = len(self._trace.events)
        self._blob_dir.mkdir(parents=True, exist_ok=True)
        (self._blob_dir / f"{seq}.txt").write_text(output, encoding="utf-8")
        ref = f"{_BLOB_PREFIX}{self._trace.trace_id}/{seq}"
        self._append("tool_result", tool=tool, ok=ok, output_ref=ref, output_chars=len(output))

    def final(self, content: dict[str, Any], checker: Verdict | None) -> None:
        self._append("final", content=content, checker=checker)

    def _append(self, type_: str, **fields: Any) -> None:
        event = {
            "trace_id": self._trace.trace_id,
            "seq": len(self._trace.events),
            "type": type_,
            **fields,
        }
        self._trace.events.append(event)


class TraceStore:
    """轨迹目录：`<root>/<trace_id>.jsonl`，工具输出在 `<root>/blobs/<trace_id>/<seq>.txt`。"""

    def __init__(self, root: Path):
        self._root = root
        root.mkdir(parents=True, exist_ok=True)
        numbers = [
            int(match.group(1))
            for path in root.glob("trace_*.jsonl")
            if (match := re.fullmatch(r"trace_(\d+)\.jsonl", path.name))
        ]
        self._next = max(numbers, default=0) + 1

    @property
    def root(self) -> Path:
        return self._root

    def new_recorder(self) -> TraceRecorder:
        trace_id = f"trace_{self._next:04d}"
        self._next += 1
        return TraceRecorder(trace_id, self._root / "blobs" / trace_id)

    def save(self, trace: Trace) -> Path:
        path = self._root / f"{trace.trace_id}.jsonl"
        path.write_text(trace.to_jsonl(), encoding="utf-8")
        return path

    def load(self, trace_id: str) -> Trace:
        lines = (self._root / f"{trace_id}.jsonl").read_text(encoding="utf-8").splitlines()
        return Trace(trace_id, [json.loads(line) for line in lines if line])

    def read_blob(self, ref: str) -> str:
        if not ref.startswith(_BLOB_PREFIX):
            raise ValueError(f"不是 blob 引用：{ref}")
        trace_id, seq = ref.removeprefix(_BLOB_PREFIX).split("/")
        return (self._root / "blobs" / trace_id / f"{seq}.txt").read_text(encoding="utf-8")
