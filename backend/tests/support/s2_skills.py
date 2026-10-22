"""技能工坊的 Fake 大模型回复：一份能通过重放验证的 S2 技能，以及它的模型子调用替身。

技能脚本对每份文档调用一次 `sdk.llm()` 抽取字段（流程由代码固定）；重放验证和快通道执行
都要有模型子调用的回答，测试里用 `extract_step()` 提供：它按提示里的文档编号返回该文档的
结构化真值，所以判卷结果取决于 mock 文档与检查器，而不是脚本的解析能力。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.metering import TokenUsage
from habit_agent.scenarios.s2_documents import DOC_TYPES, FIELD_NAMES
from tests.support.fake_llm import DEFAULT_LATENCY_MS, DEFAULT_USAGE, Step, answer
from tests.support.s2_scripts import fields_of_text

S2_SKILL_NAME = "extract_document_fields_to_table"

S2_SKILL_SCRIPT = """import json

INSTRUCTION = (
    "下面是一份业务文档的正文。请抽取这些字段，只输出一个 JSON 对象，"
    "键是字段名，值是字段取值；金额只输出数字，日期用 YYYY-MM-DD。\\n\\n正文：\\n"
)


def run(params, sdk):
    listing = sdk.call("list_files", directory=params["directory"])
    documents = [
        item for item in listing["files"] if item["doc_type"] == params["doc_type"]
    ]
    fields = list(params["fields"])
    rows = []
    for item in documents:
        text = sdk.call("read_file", file=item["file"])["text"]
        extracted = json.loads(sdk.llm(prompt=INSTRUCTION + text))
        rows.append([extracted.get(field) for field in fields])
    sdk.call(
        "write_csv",
        filename=params["directory"] + "_" + params["doc_type"] + "_字段",
        columns=fields,
        rows=rows,
    )
    return {
        "documents": len(rows),
        "answer": "已从 " + params["directory"] + " 文件夹的 " + str(len(rows))
        + " 份" + params["doc_type"] + "中提取字段，导出为表格。",
        "summary": "Extracted " + ", ".join(fields) + " from " + str(len(rows)) + " "
        + params["doc_type"] + " documents in " + params["directory"]
        + " by calling the model once per document, and exported a CSV table.",
    }
"""
"""正确的 S2 技能脚本：每份文档一次模型子调用（DESIGN 8.4）。"""

S2_PARAMS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["directory", "doc_type", "fields"],
    "properties": {
        "directory": {"type": "string", "pattern": r"^[a-z][a-z0-9_]*$", "x-fill-by": "rule"},
        "doc_type": {"type": "string", "enum": list(DOC_TYPES), "x-fill-by": "jev_choice"},
        "fields": {
            "type": "array",
            "items": {"type": "string", "enum": list(FIELD_NAMES)},
            "x-fill-by": "jev_choice",
        },
    },
}

S2_PRECONDITIONS = [
    "Does the request name exactly one folder to read documents from?",
    "Does the request ask for documents of exactly one type?",
    "According to the facts, are there documents of the requested type in the requested folder?",
]


def s2_skill(case_params: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """技能工坊模型应当给出的 JSON 对象。"""
    skill: dict[str, Any] = {
        "name": S2_SKILL_NAME,
        "description": (
            "列出文件夹里指定类型的文档，逐份读取正文并用模型抽取请求的字段，最后导出为 CSV 表格。"
        ),
        "when_to_use": (
            "The user asks to collect a few fields (such as 甲方, 乙方, 编号, 金额, 日期) from "
            "every document of one type in one folder and deliver them as a table."
        ),
        "not_for": (
            "Requests that need a summary or analysis of the documents, requests that span "
            "several folders or several document types, or requests to change a document."
        ),
        "preconditions": list(S2_PRECONDITIONS),
        "params_schema": S2_PARAMS_SCHEMA,
        "script": S2_SKILL_SCRIPT,
        "case_params": dict(case_params),
    }
    skill.update(overrides)
    return skill


def extract_step(
    *, usage: TokenUsage = DEFAULT_USAGE, latency_ms: int = DEFAULT_LATENCY_MS
) -> Step:
    """一步：技能脚本的模型子调用。按提示里的文档编号返回该文档的结构化真值。"""

    def step(messages: Sequence[ChatMessage]) -> LLMResponse:
        prompt = next(
            (message.content or "" for message in reversed(messages) if message.role == "user"),
            "",
        )
        return answer(
            json.dumps(fields_of_text(prompt), ensure_ascii=False),
            usage=usage,
            latency_ms=latency_ms,
        )

    return step


def extraction_steps(count: int) -> list[Step]:
    """`count` 次模型子调用的脚本步骤（重放验证和快通道执行各用一次）。"""
    return [extract_step() for _ in range(count)]
