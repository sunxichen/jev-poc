"""共享的 pytest 夹具。可复用的替身与组装逻辑在 `tests/support/` 下。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from habit_agent.library import SkillLibrary
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s2_documents import S2Scenario
from tests.support.fake_llm import Step
from tests.support.harness import AgentHarness, build_harness

HarnessFactory = Callable[..., AgentHarness]


@pytest.fixture
def s1(tmp_path: Path) -> S1Scenario:
    """用默认种子数据初始化的 S1 场景（临时目录，每个测试独立）。"""
    return S1Scenario.create(tmp_path / "s1")


@pytest.fixture
def s2(tmp_path: Path) -> S2Scenario:
    """用默认 mock 文档目录初始化的 S2 场景（临时目录，每个测试独立）。"""
    return S2Scenario.create(tmp_path / "s2")


@pytest.fixture
def skill_library(tmp_path: Path) -> SkillLibrary:
    """临时目录下的空技能库。"""
    return SkillLibrary(tmp_path / "skills")


@pytest.fixture
def harness_factory(tmp_path: Path) -> HarnessFactory:
    """`harness_factory(script, **kwargs)` → 接好 Fake 大模型的 HabitAgent 组装。"""

    def build(script: list[Step], **kwargs: Any) -> AgentHarness:
        return build_harness(tmp_path / "agent", script, **kwargs)

    return build
