"""DeepSeek 线上冒烟测试：需要 .env 中的 key，默认不运行（`pytest -m live`）。"""

from __future__ import annotations

import httpx
import pytest

from habit_agent.llm import ChatMessage
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.settings import Settings
from tests.support.record_deepseek import QUERY_SQL

pytestmark = pytest.mark.live


@pytest.fixture
def settings() -> Settings:
    settings = Settings()
    if not settings.deepseek_api_key:
        pytest.skip("未配置 DEEPSEEK_API_KEY（值不打印）")
    return settings


def test_configured_models_are_offered(settings: Settings) -> None:
    response = httpx.get(
        settings.deepseek_base_url.rstrip("/") + "/models",
        headers={"Authorization": f"Bearer {settings.deepseek_api_key}"},
        timeout=30,
    )
    response.raise_for_status()
    offered = {item["id"] for item in response.json()["data"]}
    models = settings.agent.models
    assert {models.agent.name, models.param_filler.name, models.forge.name} <= offered


def test_agent_model_calls_a_tool_and_reports_usage(settings: Settings) -> None:
    client = DeepSeekClient.from_settings(settings)
    try:
        response = client.complete(
            [ChatMessage(role="user", content="用 query_sql 查询 orders 表的总行数。")],
            model=settings.agent.models.agent,
            tools=[QUERY_SQL],
        )
    finally:
        client.close()

    assert [call.name for call in response.tool_calls] == ["query_sql"]
    assert response.tool_calls[0].arguments is not None
    assert response.usage.input_tokens > 0
    assert response.usage.output_tokens > 0
    assert response.latency_ms > 0
