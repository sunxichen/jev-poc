"""录制 TypeSafe 契约测试用的响应（需要 .env 中的 TYPESAFE_API_KEY，会真实计费，量很小）。

用法（在 backend/ 下）：uv run python -m tests.support.record_typesafe
产物：tests/fixtures/typesafe/system_one.json，只含请求体与响应体，不含任何密钥。
一次调用里同时问 Noul（D5）、Choice（D6）和 Score 三种原语。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2

from habit_agent.decision import Question
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.forge.gate import dedup_question, worth_distill_question
from habit_agent.library import SkillVersion
from habit_agent.settings import Settings

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "typesafe" / "system_one.json"

STATE: dict[str, Any] = {
    "request": "统计华东区9月的销售额，做成表格",
    "tool_sequence": [
        "list_tables()",
        "describe_table(table)",
        "query_sql(sql)",
        "query_sql(sql)",
        "write_excel(filename, columns, rows)",
    ],
}


EXISTING_SKILL = SkillVersion(
    name="monthly_dept_metric_report",
    description="",
    when_to_use=(
        "The user asks for one business metric of a single department in a single month, "
        "delivered as a table or a chart."
    ),
    not_for="",
    preconditions=(),
    params_schema={},
    script="",
    cases=(),
)


def questions() -> list[Question]:
    return [
        worth_distill_question(),
        dedup_question([EXISTING_SKILL]),
        Question(
            id="effort",
            point="-",
            primitive="score",
            text="How much work does this request take?",
            levels=("A single lookup", "A few steps", "Many steps with judgement"),
        ),
    ]


class _RecordingTransport(httpx2.BaseTransport):
    def __init__(self) -> None:
        self._inner = httpx2.HTTPTransport()
        self.exchanges: list[dict[str, Any]] = []

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        response = self._inner.handle_request(request)
        response.read()
        self.exchanges.append(
            {
                "request": json.loads(request.content),
                "status": response.status_code,
                "response": json.loads(response.content),
            }
        )
        return response


def main() -> None:
    settings = Settings()
    transport = _RecordingTransport()
    backend = TypeSafeBackend(api_key=settings.typesafe_api_key, transport=transport)
    try:
        reply = backend.answer(STATE, questions())
    finally:
        backend.close()
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(
        json.dumps(transport.exchanges, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已录制 {len(transport.exchanges)} 次往返（模型 {reply.model}）→ {FIXTURE}")


if __name__ == "__main__":
    main()
