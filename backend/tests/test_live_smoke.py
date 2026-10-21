"""线上冒烟测试占位：需要 .env 中的真实 key，默认不运行。

后续 ticket 接入 TypeSafe / DeepSeek 后，这里替换成真实的线上调用。
"""

from __future__ import annotations

import pytest

from habit_agent.settings import Settings

pytestmark = pytest.mark.live


def test_required_secrets_are_configured() -> None:
    settings = Settings()
    missing = [
        name
        for name, value in (
            ("TYPESAFE_API_KEY", settings.typesafe_api_key),
            ("DEEPSEEK_API_KEY", settings.deepseek_api_key),
            ("DEEPSEEK_BASE_URL", settings.deepseek_base_url),
        )
        if not value
    ]
    if missing:
        pytest.skip(f"未配置 {', '.join(missing)}（值不打印）")
