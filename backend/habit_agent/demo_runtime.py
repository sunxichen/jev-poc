"""演示环境的真实组装：DeepSeek + TypeSafe Jev + S1 / S3 场景，目录在 `runtime/demo/`。

演示要求全部真实执行（DESIGN 14.3），所以决策后端不包录制回放层。
"""

from __future__ import annotations

from habit_agent.agent import HabitAgent
from habit_agent.decision import DecisionClient, DecisionError, DecisionPoints, Ledger
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.demo_service import DemoRuntime, RuntimeUnavailable
from habit_agent.events import EventBus
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMError
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.scenarios import ScenarioSet
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.settings import Settings
from habit_agent.trace import TraceStore


def build_demo_runtime(settings: Settings) -> DemoRuntime:
    workdir = settings.runtime_dir / "demo"
    try:
        llm = DeepSeekClient.from_settings(settings)
    except LLMError as exc:
        raise RuntimeUnavailable(str(exc)) from exc
    try:
        jev = TypeSafeBackend.from_settings(settings)
    except DecisionError as exc:
        llm.close()
        raise RuntimeUnavailable(str(exc)) from exc

    events = EventBus()
    agent = HabitAgent(
        llm=llm,
        scenarios=ScenarioSet(
            [
                S1Scenario.create(workdir / "scenarios" / "s1"),
                # 与 CLI 一致：S3 的工单改动和通知记录要跨重启延续，不能每次重置
                S3Scenario.open_or_create(workdir / "scenarios" / "s3"),
            ]
        ),
        library=SkillLibrary(workdir / "skills"),
        traces=TraceStore(workdir / "traces"),
        events=events,
        decisions=DecisionClient(
            jev,
            points=DecisionPoints.load(settings.decisions_file),
            ledger=Ledger(workdir / "ledger.sqlite"),
        ),
        config=settings.agent,
    )

    def close() -> None:
        llm.close()
        jev.close()

    return DemoRuntime(agent=agent, events=events, close=close)
