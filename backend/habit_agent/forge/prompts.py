"""技能工坊的提示词：归纳一条成功轨迹，以及验证失败后的重试。"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from habit_agent.executor import ALLOWED_MODULES
from habit_agent.tools_sdk import Tool
from habit_agent.trace import Trace

TOOL_OUTPUT_CHARS = 3000

_DISTILL_SYSTEM_PROMPT = Path(__file__).with_name("distill_system_prompt.md")


def distill_system_prompt() -> str:
    template = _DISTILL_SYSTEM_PROMPT.read_text(encoding="utf-8").strip()
    return template.replace("{allowed_modules}", "、".join(sorted(ALLOWED_MODULES)))


def render_distill_request(
    request_text: str,
    trace: Trace,
    tools: Iterable[Tool],
    read_blob: Callable[[str], str],
    *,
    facts: Sequence[str] = (),
) -> str:
    parts = ["## 用户请求", request_text]
    if facts:
        parts += ["", "## 环境事实（代码为这条请求算出，前置条件检查时会提供）"]
        parts += [f"- {fact}" for fact in facts]
    parts += ["", "## 可用工具"]
    for tool in tools:
        schema = json.dumps(tool.parameters, ensure_ascii=False)
        parts.append(f"- {tool.name}：{tool.description} 参数：{schema}")

    parts += ["", "## 执行轨迹"]
    step = 0
    pending: dict[str, Any] | None = None
    final: dict[str, Any] | None = None
    for event in trace.events:
        if event["type"] == "tool_call":
            pending = event
        elif event["type"] == "tool_result" and pending is not None:
            step += 1
            output = read_blob(event["output_ref"])
            if len(output) > TOOL_OUTPUT_CHARS:
                output = output[:TOOL_OUTPUT_CHARS] + f"……（共 {len(output)} 字符，已截断）"
            status = "成功" if event["ok"] else "报错"
            parts += [
                f"### 第 {step} 次工具调用：{pending['tool']}",
                f"参数：{json.dumps(pending['args'], ensure_ascii=False)}",
                f"结果（{status}）：{output}",
            ]
            pending = None
        elif event["type"] == "final":
            final = event["content"]

    if final is not None:
        parts += [
            "",
            "## 最终结果（已通过检查）",
            f"回答：{final.get('answer')}",
            "产物：" + json.dumps(strip_paths(final.get("artifacts", [])), ensure_ascii=False),
        ]
    return "\n".join(parts)


def retry_message(errors: Iterable[str]) -> str:
    listed = "\n".join(f"- {error}" for error in errors)
    return (
        f"你上一次给出的技能没有通过验证，问题如下：\n{listed}\n请修正后重新输出完整的 JSON 对象。"
    )


def strip_paths(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去掉产物里的本地文件路径：它们只对这一次运行有意义。"""
    return [{key: value for key, value in item.items() if key != "path"} for item in artifacts]
