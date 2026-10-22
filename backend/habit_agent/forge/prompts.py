"""技能工坊的提示词：归纳一条成功轨迹、升级已有技能（修复 / 合并），以及验证失败后的重试。"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.executor import ALLOWED_MODULES
from habit_agent.library import RegressionCase, SkillVersion
from habit_agent.library.skill import render_skill_md
from habit_agent.tools_sdk import Tool
from habit_agent.trace import Trace

TOOL_OUTPUT_CHARS = 3000
CASE_RESULT_CHARS = 1500
FAILURE_DETAIL_CHARS = 3000

_DISTILL_SYSTEM_PROMPT = Path(__file__).with_name("distill_system_prompt.md")
_UPGRADE_SYSTEM_PROMPT = Path(__file__).with_name("upgrade_system_prompt.md")


def distill_system_prompt() -> str:
    template = _DISTILL_SYSTEM_PROMPT.read_text(encoding="utf-8").strip()
    return template.replace("{allowed_modules}", "、".join(sorted(ALLOWED_MODULES)))


def upgrade_system_prompt() -> str:
    # 归纳提示的第一段是"把轨迹归纳为新技能"的任务说明，升级时换成升级的任务说明
    _, _, skill_rules = distill_system_prompt().partition("\n\n")
    template = _UPGRADE_SYSTEM_PROMPT.read_text(encoding="utf-8").strip()
    return template.replace("{skill_rules}", skill_rules.strip())


def render_upgrade_request(
    *,
    operation: str,
    skill: SkillVersion,
    failure: Mapping[str, Any] | None,
    request_text: str,
    trace: Trace,
    tools: Iterable[Tool],
    read_blob: Callable[[str], str],
    facts: Sequence[str] = (),
) -> str:
    """升级请求：当前技能的全部文件、回归用例、失败上下文（修复时）和新的成功轨迹。"""
    how = (
        f"修复：快通道执行 {skill.name} v{skill.version} 失败，随后慢通道完成了同一条请求。"
        if operation == "repair"
        else (
            f"合并：这条新请求被判定与 {skill.name} 属于同一类任务，应当并入它。请对比新请求"
            "和当前技能，找出新请求在哪个维度（例如指标、交付格式）取了技能还不支持的值："
            "已经是参数的就扩展取值，写死的就新增一个参数，并用 regression_params 给旧用例"
            "补上原来写死的取值。not_for 里对跨对象对比、排名、趋势、预测等的排除要保留。"
        )
    )
    schema = json.dumps(skill.params_schema, ensure_ascii=False, indent=2)
    parts = [
        "# 升级方式",
        how,
        "",
        f"# 当前技能 {skill.name} v{skill.version}",
        "## SKILL.md",
        "```markdown",
        render_skill_md(skill).strip(),
        "```",
        "## params.schema.json",
        "```json",
        schema,
        "```",
        "## run.py",
        "```python",
        skill.script.rstrip(),
        "```",
        "",
        "# 当前的回归用例（新版本必须全部通过）",
    ]
    for index, case in enumerate(skill.cases, start=1):
        parts += [f"## 用例 {index}（来源 {case.source_trace}）", *_case_lines(case)]
    if failure is not None:
        parts += ["", "# 失败上下文"]
        for label, key in _FAILURE_FIELDS:
            value = failure.get(key)
            if value is None or value == "":
                continue
            if not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            parts.append(f"- {label}：{value[:FAILURE_DETAIL_CHARS]}")
    parts += [
        "",
        "# 新的成功轨迹（慢通道）",
        render_distill_request(request_text, trace, tools, read_blob, facts=facts),
    ]
    return "\n".join(parts)


_FAILURE_FIELDS: tuple[tuple[str, str], ...] = (
    ("回退原因", "reason"),
    ("失败的版本", "version"),
    ("快通道填入的参数", "params"),
    ("技能脚本的摘要", "summary"),
    ("详情", "detail"),
)


def _case_lines(case: RegressionCase) -> list[str]:
    result = {
        "answer": case.expected.get("answer"),
        "artifacts": strip_paths(case.expected.get("artifacts", [])),
    }
    shown = json.dumps(result, ensure_ascii=False)
    if len(shown) > CASE_RESULT_CHARS:
        shown = shown[:CASE_RESULT_CHARS] + f"……（共 {len(shown)} 字符，已截断）"
    return [f"参数：{json.dumps(case.params, ensure_ascii=False)}", f"当时通过检查的结果：{shown}"]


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
        side_effect = (
            "（有副作用：快通道执行时只暂存，结果确认通过后才真正执行）" if tool.side_effect else ""
        )
        parts.append(f"- {tool.name}{side_effect}：{tool.description} 参数：{schema}")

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


def final_content(trace: Trace) -> dict[str, Any]:
    """轨迹的最终结果（去掉本地路径），作为回归用例的期望结果。"""
    final = next((e for e in reversed(trace.events) if e["type"] == "final"), None)
    content = dict(final["content"]) if final else {}
    content["artifacts"] = strip_paths(content.get("artifacts", []))
    return content


def strip_paths(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去掉产物里的本地文件路径：它们只对这一次运行有意义。"""
    return [{key: value for key, value in item.items() if key != "path"} for item in artifacts]
