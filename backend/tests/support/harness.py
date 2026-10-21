"""把 HabitAgent 和它的真实依赖组装起来，只在大模型和时间这两个边界用替身。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from habit_agent.agent import HabitAgent
from habit_agent.events import Event, EventBus
from habit_agent.library import SkillLibrary
from habit_agent.scenarios import ScenarioSet
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.settings import AgentConfig
from habit_agent.trace import TraceStore
from tests.support.fake_llm import FakeClock, ScriptedLLM, Step


@dataclass
class AgentHarness:
    agent: HabitAgent
    llm: ScriptedLLM
    s1: S1Scenario
    library: SkillLibrary
    traces: TraceStore
    clock: FakeClock
    events: list[Event] = field(default_factory=list)

    def event_types(self) -> list[str]:
        return [event.type for event in self.events]


def build_harness(
    root: Path,
    script: list[Step],
    *,
    config: AgentConfig | None = None,
    library: SkillLibrary | None = None,
) -> AgentHarness:
    clock = FakeClock()
    llm = ScriptedLLM(script, clock=clock)
    s1 = S1Scenario.create(root / "scenarios" / "s1")
    library = library or SkillLibrary(root / "skills")
    traces = TraceStore(root / "traces")
    bus = EventBus()
    agent = HabitAgent(
        llm=llm,
        scenarios=ScenarioSet([s1]),
        library=library,
        traces=traces,
        events=bus,
        config=config or AgentConfig(),
        clock=clock,
    )
    harness = AgentHarness(agent=agent, llm=llm, s1=s1, library=library, traces=traces, clock=clock)
    bus.subscribe(harness.events.append)
    return harness
