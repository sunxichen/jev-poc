"""录制 DeepSeek 契约测试用的响应（需要 .env 中的 key，会真实计费，量很小）。

用法（在 backend/ 下）：uv run python -m tests.support.record_deepseek
产物：tests/fixtures/deepseek/tool_round_trip.json，只含请求体与响应体，不含任何密钥。
依次录制：agent 模型调用工具 → 拿到工具结果后回答 → forge 模型在思考模式下回答。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from habit_agent.llm import ChatMessage, ToolSpec
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.settings import Settings
from habit_agent.slow_path import slow_path_system_prompt

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "deepseek" / "tool_round_trip.json"

QUERY_SQL = ToolSpec(
    name="query_sql",
    description="在报表数据库（SQLite）上执行一条只读 SQL（SELECT / WITH），最多返回 200 行。",
    parameters={
        "type": "object",
        "properties": {"sql": {"type": "string", "description": "一条 SELECT 语句"}},
        "required": ["sql"],
    },
)
REQUEST_TEXT = (
    "orders 表有 dept、order_date（YYYY-MM-DD）、amount、status 字段。"
    "不用查看表结构，直接用一条 query_sql 查出华东 2026-09 状态为已完成的 amount 合计，"
    "然后告诉我结果。"
)
THINKING_TEXT = "17 × 23 等于多少？只回答数字。"
TOOL_OUTPUT = json.dumps({"columns": ["value"], "rows": [[123456.78]], "truncated": False})


class _RecordingTransport(httpx.BaseTransport):
    def __init__(self) -> None:
        self._inner = httpx.HTTPTransport()
        self.exchanges: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self._inner.handle_request(request)
        response.read()
        self.exchanges.append(
            {"request": json.loads(request.content), "response": json.loads(response.content)}
        )
        return response


def main() -> None:
    settings = Settings()
    transport = _RecordingTransport()
    client = DeepSeekClient(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        http_client=httpx.Client(transport=transport, timeout=120),
    )
    model = settings.agent.models.agent
    messages = [
        ChatMessage(role="system", content=slow_path_system_prompt(date(2026, 10, 21))),
        ChatMessage(role="user", content=REQUEST_TEXT),
    ]
    first = client.complete(messages, model=model, tools=[QUERY_SQL])
    if not first.tool_calls:
        raise SystemExit("第一轮没有调用工具，请重试录制")
    messages.append(first.as_message())
    messages.append(
        ChatMessage(role="tool", content=TOOL_OUTPUT, tool_call_id=first.tool_calls[0].id)
    )
    second = client.complete(messages, model=model, tools=[QUERY_SQL])
    if second.tool_calls:
        raise SystemExit("第二轮仍在调用工具，请重试录制")
    client.complete(
        [ChatMessage(role="user", content=THINKING_TEXT)], model=settings.agent.models.forge
    )

    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(
        json.dumps(transport.exchanges, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已录制 {len(transport.exchanges)} 次往返 → {FIXTURE}")


if __name__ == "__main__":
    main()
