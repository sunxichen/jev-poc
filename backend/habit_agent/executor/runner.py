"""技能脚本执行器：在子进程中执行技能脚本（ADR-0007）。

子进程里的 sdk 是代理，每次工具调用经标准输入输出的 JSON 消息交给主进程的 Tool SDK
宿主执行（协议见 `_child.py`），所以暂存清单、计量都留在主进程。子进程用隔离模式
（`python -I`）、空环境变量、临时工作目录启动，超时直接终止。执行前先做 AST 白名单检查。
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal, Protocol

from habit_agent.executor.ast_check import check_script
from habit_agent.metering import Clock, default_clock, elapsed_ms
from habit_agent.tools_sdk import ToolResult

_CHILD = Path(__file__).with_name("_child.py")

ExecErrorKind = Literal["rejected", "timeout", "exception", "bad_result", "crashed"]


class ToolGateway(Protocol):
    """执行器需要的宿主能力：按名字调用一个工具。`ToolHost` 满足它。"""

    def call(self, name: str, args: Mapping[str, Any]) -> ToolResult: ...


@dataclass(frozen=True)
class ExecError:
    kind: ExecErrorKind
    """rejected：AST 检查不通过；timeout：超时被终止；exception：脚本抛出异常；
    bad_result：返回值不是带 summary 的字典或无法序列化；crashed：子进程意外退出。"""
    message: str
    type: str | None = None
    traceback: str | None = None

    def describe(self) -> str:
        head = f"{self.type}: {self.message}" if self.type else self.message
        return f"{head}\n{self.traceback}" if self.traceback else head


@dataclass(frozen=True)
class ExecResult:
    output: dict[str, Any] | None
    summary: str | None
    error: ExecError | None
    latency_ms: int
    tool_calls: int
    stdout: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None


class SkillExecutor:
    def __init__(
        self,
        *,
        timeout_seconds: float = 60.0,
        clock: Clock = default_clock,
        python: str = sys.executable,
    ):
        self._timeout = timeout_seconds
        self._clock = clock
        self._python = python

    def run(self, script: str, params: Mapping[str, Any], host: ToolGateway) -> ExecResult:
        started = self._clock()
        violations = check_script(script)
        if violations:
            error = ExecError("rejected", "AST 检查不通过：" + "；".join(violations))
            return ExecResult(None, None, error, elapsed_ms(self._clock, started), 0)
        with tempfile.TemporaryDirectory(prefix="skill_run_") as workdir:
            session = _Session(self._python, Path(workdir), self._timeout, host)
            output, error, stdout = session.run(script, dict(params))
        summary = output.get("summary") if output is not None else None
        return ExecResult(
            output=output,
            summary=summary if isinstance(summary, str) else None,
            error=error,
            latency_ms=elapsed_ms(self._clock, started),
            tool_calls=session.tool_calls,
            stdout=stdout,
        )


class _Session:
    """一次子进程执行。超时按真实时间计（脚本在另一个进程里跑，注入的时钟管不到它）。"""

    def __init__(self, python: str, workdir: Path, timeout: float, host: ToolGateway):
        self._python = python
        self._workdir = workdir
        self._timeout = timeout
        self._host = host
        self.tool_calls = 0

    def run(
        self, script: str, params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, ExecError | None, str]:
        proc = subprocess.Popen(
            [self._python, "-I", "-X", "utf8", str(_CHILD)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self._workdir,
            env={},
            text=True,
            encoding="utf-8",
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        lines: queue.Queue[str | None] = queue.Queue()
        stderr_chunks: list[str] = []
        readers = [
            threading.Thread(target=_pump_lines, args=(proc.stdout, lines), daemon=True),
            threading.Thread(target=_pump_text, args=(proc.stderr, stderr_chunks), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            return self._converse(proc, proc.stdin, lines, script, params, stderr_chunks, readers)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for reader in readers:
                reader.join(timeout=1)

    def _converse(
        self,
        proc: subprocess.Popen[str],
        stdin: IO[str],
        lines: queue.Queue[str | None],
        script: str,
        params: dict[str, Any],
        stderr_chunks: list[str],
        readers: list[threading.Thread],
    ) -> tuple[dict[str, Any] | None, ExecError | None, str]:
        deadline = time.monotonic() + self._timeout

        def crashed(reason: str) -> tuple[None, ExecError, str]:
            proc.kill()
            proc.wait()
            readers[1].join(timeout=1)
            stderr = "".join(stderr_chunks).strip()
            return None, ExecError("crashed", reason, traceback=stderr[-4000:] or None), ""

        if not _write(stdin, {"type": "start", "script": script, "params": params}):
            return crashed("子进程在启动时退出")
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                line = lines.get(timeout=remaining)
            except queue.Empty:
                proc.kill()
                return (
                    None,
                    ExecError("timeout", f"技能脚本超过 {self._timeout:g} 秒未完成，已终止"),
                    "",
                )
            if line is None:
                return crashed(f"子进程意外退出（退出码 {proc.wait()}）")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                return crashed(f"子进程发出了无法解析的消息：{line[:200]}")

            if message.get("type") == "call":
                reply = self._call_tool(message)
                if not _write(stdin, reply):
                    return crashed("子进程在工具调用期间退出")
            elif message.get("type") == "done":
                return _finish(message)
            else:
                return crashed(f"未知的消息类型：{message.get('type')!r}")

    def _call_tool(self, message: dict[str, Any]) -> dict[str, Any]:
        self.tool_calls += 1
        reply: dict[str, Any] = {"type": "tool_result", "id": message.get("id")}
        tool, args = message.get("tool"), message.get("args")
        if not isinstance(tool, str) or not isinstance(args, dict):
            return {**reply, "ok": False, "output": None, "error": "工具调用格式错误"}
        result = self._host.call(tool, args)
        return {**reply, "ok": result.ok, "output": result.output, "error": result.error}


def _finish(message: dict[str, Any]) -> tuple[dict[str, Any] | None, ExecError | None, str]:
    stdout = str(message.get("stdout") or "")
    if not message.get("ok"):
        error = message.get("error") or {}
        kind: ExecErrorKind = "bad_result" if message.get("stage") == "result" else "exception"
        prefix = "返回值无法序列化为 JSON：" if kind == "bad_result" else ""
        return (
            None,
            ExecError(
                kind,
                prefix + str(error.get("message", "")),
                type=error.get("type"),
                traceback=error.get("traceback"),
            ),
            stdout,
        )
    result = message.get("result")
    if not isinstance(result, dict):
        return None, ExecError("bad_result", "run() 的返回值必须是字典"), stdout
    summary = result.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return result, ExecError("bad_result", "run() 的返回值缺少非空的 summary 字段"), stdout
    return result, None, stdout


def _write(stdin: IO[str], message: dict[str, Any]) -> bool:
    try:
        stdin.write(json.dumps(message, ensure_ascii=False, default=str) + "\n")
        stdin.flush()
    except (BrokenPipeError, OSError, ValueError):
        return False
    return True


def _pump_lines(stream: IO[str], lines: queue.Queue[str | None]) -> None:
    for line in stream:
        lines.put(line)
    lines.put(None)


def _pump_text(stream: IO[str], chunks: list[str]) -> None:
    chunks.append(stream.read())
