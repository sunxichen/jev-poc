"""演示环境的真实组装：DeepSeek + TypeSafe Jev + S1 / S3 场景，目录在 `runtime/demo/`。

演示要求全部真实执行（DESIGN 14.3），所以决策后端不包录制回放层。

重置演示环境（反复排练用）就是把 `runtime/demo/` 整个移到 `runtime/demo-archive/<时间>/`：
下次创建运行时会得到新的空技能库、新的轨迹和账本，S1 / S3 的 mock 数据也从初始数据重建。
旧环境留作排查记录，不删除。
"""

from __future__ import annotations

from habit_agent.agent import HabitAgent
from habit_agent.decision import (
    DecisionClient,
    DecisionError,
    DecisionPoints,
    Ledger,
    LLMJudgeBackend,
    WallClock,
    utc_now,
)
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

DEMO_DIR = "demo"
ARCHIVE_DIR = "demo-archive"


def build_demo_runtime(settings: Settings) -> DemoRuntime:
    workdir = settings.runtime_dir / DEMO_DIR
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
    scenarios = ScenarioSet(
        [
            S1Scenario.create(workdir / "scenarios" / "s1"),
            # 与 CLI 一致：S3 的工单改动和通知记录要跨重启延续，只在重置演示环境时重建
            S3Scenario.open_or_create(workdir / "scenarios" / "s3"),
        ]
    )
    library = SkillLibrary(workdir / "skills")
    agent = HabitAgent(
        llm=llm,
        scenarios=scenarios,
        library=library,
        traces=TraceStore(workdir / "traces"),
        events=events,
        decisions=DecisionClient(
            jev,
            points=DecisionPoints.load(settings.decisions_file),
            ledger=Ledger(workdir / "ledger.sqlite"),
            # Jev 不可用时切到降级后端，演示不中断（PRD 50）
            fallback=LLMJudgeBackend(llm, settings.agent.models.judge),
        ),
        config=settings.agent,
    )

    def close() -> None:
        llm.close()
        jev.close()

    return DemoRuntime(
        agent=agent, events=events, scenarios=scenarios, library=library, close=close
    )


def reset_demo_workdir(settings: Settings, *, now: WallClock = utc_now) -> str | None:
    """把当前演示环境归档，返回归档目录（相对 runtime 目录）；没有演示环境时返回 None。"""
    workdir = settings.runtime_dir / DEMO_DIR
    if not workdir.exists():
        return None
    stamp = now().strftime("%Y%m%d-%H%M%S")
    archive = settings.runtime_dir / ARCHIVE_DIR / stamp
    suffix = 1
    while archive.exists():
        suffix += 1
        archive = settings.runtime_dir / ARCHIVE_DIR / f"{stamp}-{suffix}"
    archive.parent.mkdir(parents=True, exist_ok=True)
    workdir.rename(archive)
    return archive.relative_to(settings.runtime_dir).as_posix()
