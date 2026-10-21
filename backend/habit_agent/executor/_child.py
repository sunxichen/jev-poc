"""技能脚本子进程的启动器。只用标准库，不导入 habit_agent，也看不到主进程的环境变量。

协议：标准输入输出上每行一个 JSON 对象（UTF-8）。

  主进程 → 子进程  {"type": "start", "script": "<run.py 源码>", "params": {...}}
  子进程 → 主进程  {"type": "call", "id": 1, "tool": "query_sql", "args": {...}}
  主进程 → 子进程  {"type": "tool_result", "id": 1, "ok": true, "output": ..., "error": null}
  子进程 → 主进程  {"type": "done", "ok": true, "result": {...}, "stdout": "..."}
                  {"type": "done", "ok": false, "stage": "run" | "result",
                   "error": {"type": ..., "message": ..., "traceback": ...}, "stdout": "..."}

工具调用的结果完全由主进程的 Tool SDK 宿主决定：宿主暂存一个副作用时照样回 ok，
脚本看不出区别，所以协议不需要为暂存模式区分消息。脚本里的 print 不会污染协议通道，
被收集到 done 消息的 stdout 字段。
"""

import io
import json
import sys
import traceback

_PROTOCOL_IN = sys.stdin
_PROTOCOL_OUT = sys.stdout


class ToolCallError(Exception):
    """工具报告的错误，消息是宿主给出的错误文本。"""


class ProxySDK:
    """技能脚本看到的 sdk。每次工具调用都交给主进程执行。"""

    ToolCallError = ToolCallError

    def __init__(self):
        self._seq = 0

    def call(self, tool, arguments=None, /, **kwargs):
        args = dict(arguments or {})
        args.update(kwargs)
        self._seq += 1
        _send({"type": "call", "id": self._seq, "tool": tool, "args": args})
        reply = _receive()
        if reply.get("type") != "tool_result" or reply.get("id") != self._seq:
            raise RuntimeError(f"协议错误：期望 tool_result #{self._seq}，收到 {reply!r}")
        if reply.get("ok"):
            return reply.get("output")
        raise ToolCallError(reply.get("error") or f"工具 {tool} 调用失败")

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def tool(arguments=None, /, **kwargs):
            return self.call(name, arguments, **kwargs)

        return tool


def _send(message):
    _PROTOCOL_OUT.write(json.dumps(message, ensure_ascii=False, default=str) + "\n")
    _PROTOCOL_OUT.flush()


def _receive():
    line = _PROTOCOL_IN.readline()
    if not line:
        raise SystemExit("主进程关闭了协议通道")
    return json.loads(line)


def _failure(stage, exc, captured):
    return {
        "type": "done",
        "ok": False,
        "stage": stage,
        "error": {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        },
        "stdout": captured.getvalue(),
    }


def main():
    captured = io.StringIO()
    sys.stdout = captured
    sys.stdin = io.StringIO()
    start = _receive()
    try:
        namespace = {"__name__": "skill_script"}
        exec(compile(start["script"], "run.py", "exec"), namespace)
        run = namespace.get("run")
        if not callable(run):
            raise TypeError("技能脚本没有定义 run(params, sdk)")
        result = run(dict(start["params"]), ProxySDK())
    except BaseException as exc:  # noqa: BLE001 - 脚本的任何异常（含 SystemExit）都要完整交还主进程
        _send(_failure("run", exc, captured))
        return
    try:
        encoded = json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        _send(_failure("result", exc, captured))
        return
    _PROTOCOL_OUT.write(
        '{"type": "done", "ok": true, "result": '
        + encoded
        + ', "stdout": '
        + json.dumps(captured.getvalue(), ensure_ascii=False)
        + "}\n"
    )
    _PROTOCOL_OUT.flush()


if __name__ == "__main__":
    main()
