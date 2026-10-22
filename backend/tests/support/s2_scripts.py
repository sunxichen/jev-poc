"""S2 的 Fake 大模型脚本：模拟一个正确完成字段抽取的慢通道。

慢通道是模型自己读文档、自己抽取字段，所以脚本直接从 mock 文档的真值构造表格
（Fake 大模型就是"读得懂文档的模型"）；能否通过检查器取决于 mock 文档与检查器本身。
文档正文的字段值用编号（如 HT-2026-001）定位，测试里也用它构造技能脚本的模型子调用。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from habit_agent.llm import ChatMessage, LLMResponse
from habit_agent.metering import TokenUsage
from habit_agent.scenarios.s2_documents import Document
from habit_agent.scenarios.s2_documents.data import AMOUNT_FIELD, NUMBER_FIELD, generate_documents
from tests.support.fake_llm import DEFAULT_LATENCY_MS, DEFAULT_USAGE, Step, answer, call_tool

S2_SLOW_PATH_EXTRA_STEPS = 3
"""慢通道脚本除"每份文档读一次"之外还有的模型调用：列文件、导出、回答。"""


def documents_for(params: dict[str, Any]) -> list[Document]:
    """默认 mock 目录里符合请求参数的文档（与 S2Scenario.create 的数据一致）。"""
    return [
        document
        for document in generate_documents()
        if document.directory == params["directory"] and document.doc_type == params["doc_type"]
    ]


def fields_of_text(text: str) -> dict[str, Any]:
    """按正文里的编号找到这份文档的结构化真值（Fake 模型"读文档"的结果）。"""
    for document in generate_documents():
        if str(document.fields[NUMBER_FIELD]) in text:
            return dict(document.fields)
    raise AssertionError(f"文档正文里找不到任何已知编号：{text[:80]}")


def s2_cold_start_script(
    params: dict[str, Any],
    *,
    usages: Sequence[TokenUsage] | None = None,
    latencies_ms: Sequence[int] | None = None,
    amount_factor: float = 1.0,
) -> list[Step]:
    """完成一条 S2 请求的慢通道脚本：列文件 → 逐份读文档 → 导出 CSV → 回答。

    `amount_factor` 让模型导出错误的金额（检查器应判 fail）。
    """
    documents = documents_for(params)
    steps = len(documents) + S2_SLOW_PATH_EXTRA_STEPS
    usage = list(usages or [DEFAULT_USAGE] * steps)
    latency = list(latencies_ms or [DEFAULT_LATENCY_MS] * steps)
    assert len(usage) == len(latency) == steps

    def at(index: int) -> dict[str, Any]:
        return {"usage": usage[index], "latency_ms": latency[index]}

    def export(messages: Sequence[ChatMessage]) -> LLMResponse:
        rows = []
        for text in _document_texts(messages):
            fields = fields_of_text(text)
            rows.append(
                [
                    round(fields[field] * amount_factor, 2)
                    if field == AMOUNT_FIELD and amount_factor != 1.0
                    else fields[field]
                    for field in params["fields"]
                ]
            )
        return call_tool(
            "write_csv",
            {
                "filename": f"{params['directory']}_{params['doc_type']}_字段",
                "columns": list(params["fields"]),
                "rows": rows,
            },
            **at(len(documents) + 1),
        )

    def final(messages: Sequence[ChatMessage]) -> LLMResponse:
        count = len(_document_texts(messages))
        return answer(
            f"已从{params['directory']}文件夹的 {count} 份{params['doc_type']}中"
            f"提取{'、'.join(params['fields'])}，导出为表格。",
            **at(len(documents) + 2),
        )

    return [
        call_tool(
            "list_files",
            {"directory": params["directory"]},
            content="先看看有哪些文档。",
            **at(0),
        ),
        *[
            call_tool("read_file", {"file": document.file}, **at(index + 1))
            for index, document in enumerate(documents)
        ],
        export,
        final,
    ]


def _document_texts(messages: Sequence[ChatMessage]) -> list[str]:
    """对话里已经读到的文档正文，按读取顺序。"""
    texts: list[str] = []
    for message in messages:
        if message.role != "tool" or not message.content:
            continue
        try:
            data = json.loads(message.content)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            texts.append(data["text"])
    return texts
