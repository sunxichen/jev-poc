"""把 HabitAgent 和它的真实依赖组装起来，只在大模型、决策后端和时间这三个边界用替身。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from habit_agent.agent import HabitAgent
from habit_agent.decision import DecisionBackend, DecisionClient, DecisionPoints, Ledger
from habit_agent.events import Event, EventBus
from habit_agent.library import SkillLibrary
from habit_agent.scenarios import Scenario, ScenarioSet
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.settings import AgentConfig
from habit_agent.trace import TraceStore
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions
from tests.support.fake_llm import FakeClock, ScriptedLLM, Step

FIXED_NOW = datetime(2026, 10, 21, 9, 30, tzinfo=UTC)


@dataclass
class AgentHarness:
    agent: HabitAgent
    llm: ScriptedLLM
    decisions: ScriptedDecisions
    ledger: Ledger
    s1: S1Scenario
    library: SkillLibrary
    traces: TraceStore
    clock: FakeClock
    bus: EventBus
    scenarios: ScenarioSet
    s2: S2Scenario | None = None
    """传了 with_s2=True 时的 S2 文档场景。"""
    s3: S3Scenario | None = None
    """传了 with_s3=True 时的 S3 工单场景。"""
    events: list[Event] = field(default_factory=list)

    def event_types(self) -> list[str]:
        return [event.type for event in self.events]


def build_harness(
    root: Path,
    script: list[Step],
    *,
    config: AgentConfig | None = None,
    library: SkillLibrary | None = None,
    decisions: Sequence[DecisionStep] | ScriptedDecisions | None = None,
    fallback: DecisionBackend | None = None,
    points: DecisionPoints | None = None,
    with_s2: bool = False,
    with_s3: bool = False,
) -> AgentHarness:
    """`decisions` 给一串决策步骤时，脚本用完后按宽松默认回答（D5 值得、D6 新建）；
    要求脚本必须恰好用完时，传入自己构造的 `ScriptedDecisions`。`fallback` 是主后端不可用
    时切换到的降级后端（11）。"""
    clock = FakeClock()
    llm = ScriptedLLM(script, clock=clock)
    if isinstance(decisions, ScriptedDecisions):
        backend = decisions
        backend.clock = backend.clock or clock
    else:
        backend = ScriptedDecisions.permissive(decisions or (), clock=clock)
    ledger = Ledger(root / "ledger.sqlite")
    s1 = S1Scenario.create(root / "scenarios" / "s1")
    s2 = S2Scenario.create(root / "scenarios" / "s2") if with_s2 else None
    s3 = S3Scenario.create(root / "scenarios" / "s3") if with_s3 else None
    scenarios: list[Scenario] = [s1]
    scenarios += [item for item in (s2, s3) if item is not None]
    library = library or SkillLibrary(root / "skills")
    traces = TraceStore(root / "traces")
    bus = EventBus()
    scenario_set = ScenarioSet(scenarios)
    agent = HabitAgent(
        llm=llm,
        scenarios=scenario_set,
        library=library,
        traces=traces,
        events=bus,
        decisions=DecisionClient(
            backend,
            points=points or DecisionPoints.load(),
            ledger=ledger,
            fallback=fallback,
            clock=clock,
            now=lambda: FIXED_NOW,
        ),
        config=config or AgentConfig(),
        clock=clock,
        today=lambda: FIXED_NOW.date(),
        now=lambda: FIXED_NOW,
    )
    harness = AgentHarness(
        agent=agent,
        llm=llm,
        decisions=backend,
        ledger=ledger,
        s1=s1,
        library=library,
        traces=traces,
        clock=clock,
        bus=bus,
        scenarios=scenario_set,
        s2=s2,
        s3=s3,
    )
    bus.subscribe(harness.events.append)
    return harness
