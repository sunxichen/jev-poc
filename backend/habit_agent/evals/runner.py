"""评测运行（CONTEXT：评测运行、基线）。

读取一份评测集，按组（快通道组 `fast`、基线组 `baseline`）和遍数（`--repeat`）各跑一次。
每一组的每一遍都从空技能库、全新的场景数据、独立的轨迹目录和账本开始，依次处理全部
用例，在评测集指定的位置执行环境变化，由模拟用户按真实参数回答反问。有副作用的场景（实现了
`SupportsCheckpoint`，如 S3）每条用例在场景的初始快照上执行，结束后撤销改动，用例之间互不影响。

- 快通道组：快通道和技能工坊都开启。
- 基线组：快通道和技能工坊都关闭（全部走慢通道；学到的技能不会被用到，学习只会白白花钱）。

逐条结果在处理完后立即追加到 `<out>/<组>-r<遍>/cases.jsonl`，中途失败也不会丢掉已有数据。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

from habit_agent.agent import HabitAgent, Request, RequestResult
from habit_agent.clarification import SimulatedUser
from habit_agent.decision import DecisionBackend, DecisionClient, DecisionPoints, Ledger
from habit_agent.decision.ledger import WallClock, utc_now
from habit_agent.evals.eval_set import EnvChangeStep, EvalCase, EvalSet
from habit_agent.events import EventBus
from habit_agent.executor import SkillExecutor
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMClient, LLMError
from habit_agent.metering import Clock, PerRequestCost, default_clock
from habit_agent.scenarios import CaseKind, ScenarioSet, Verdict, scenario_checkpoint
from habit_agent.scenarios.registry import ScenarioFactory
from habit_agent.settings import AgentConfig
from habit_agent.trace import TraceStore

logger = logging.getLogger(__name__)

Lane = Literal["fast", "baseline"]
LANES: tuple[Lane, ...] = ("fast", "baseline")
LANE_TITLES: Mapping[str, str] = {"fast": "HabitAgent", "baseline": "原 Agent Loop"}
"""表头、命令行输出等窄处用的组名。"""
LANE_FULL_TITLES: Mapping[str, str] = {
    "fast": "HabitAgent（快通道 + 自进化）",
    "baseline": "原有 Agent Loop",
}

CasePath = Literal["slow", "fast_hit", "fast_fallback", "error"]


@dataclass(frozen=True)
class ForgeRecord:
    """技能工坊对这条请求做的工作。成本计入总账，不计入单次成本。"""

    operation: str
    outcome: str
    skill: str | None
    version: int | None
    cost: PerRequestCost

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "outcome": self.outcome,
            "skill": self.skill,
            "version": self.version,
            "cost": self.cost.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ForgeRecord:
        return cls(
            operation=str(data["operation"]),
            outcome=str(data["outcome"]),
            skill=data.get("skill"),
            version=data.get("version"),
            cost=PerRequestCost.from_dict(dict(data["cost"])),
        )


@dataclass(frozen=True)
class CaseResult:
    lane: Lane
    repeat: int
    index: int
    case_id: str
    scenario: str
    kind: CaseKind
    request: str
    path: CasePath
    fallback_reason: str | None
    fallback_detail: str | None
    skill: str | None
    """快通道选中的技能（命中或执行后回退时）。"""
    skill_version: int | None
    verdict: Verdict | None
    """检查器结论；不判卷的用例（陷阱、前置不满足）为 None。"""
    reasons: list[str]
    cost: PerRequestCost
    """单次成本（快通道 + 回退后的慢通道），不含技能工坊。"""
    forge: ForgeRecord | None = None
    env_changes_before: list[str] = field(default_factory=list)
    """在这条用例之前执行的环境变化（`场景:操作`）。"""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane": self.lane,
            "repeat": self.repeat,
            "index": self.index,
            "case_id": self.case_id,
            "scenario": self.scenario,
            "kind": self.kind,
            "request": self.request,
            "path": self.path,
            "fallback_reason": self.fallback_reason,
            "fallback_detail": self.fallback_detail,
            "skill": self.skill,
            "skill_version": self.skill_version,
            "verdict": self.verdict,
            "reasons": list(self.reasons),
            "cost": self.cost.to_dict(),
            "forge": self.forge.to_dict() if self.forge is not None else None,
            "env_changes_before": list(self.env_changes_before),
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CaseResult:
        forge = data.get("forge")
        return cls(
            lane=cast(Lane, data["lane"]),
            repeat=int(data["repeat"]),
            index=int(data["index"]),
            case_id=str(data["case_id"]),
            scenario=str(data["scenario"]),
            kind=cast(CaseKind, data["kind"]),
            request=str(data["request"]),
            path=cast(CasePath, data["path"]),
            fallback_reason=data.get("fallback_reason"),
            fallback_detail=data.get("fallback_detail"),
            skill=data.get("skill"),
            skill_version=data.get("skill_version"),
            verdict=data.get("verdict"),
            reasons=list(data.get("reasons", [])),
            cost=PerRequestCost.from_dict(dict(data["cost"])),
            forge=ForgeRecord.from_dict(forge) if forge else None,
            env_changes_before=list(data.get("env_changes_before", [])),
            error=data.get("error"),
        )


@dataclass(frozen=True)
class LaneRun:
    lane: Lane
    repeat: int
    results: list[CaseResult]


@dataclass(frozen=True)
class EvalRun:
    eval_set: EvalSet
    lanes: tuple[Lane, ...]
    repeat: int
    agent_model: str
    """慢通道与参数填充的模型（单次成本按它计价）。"""
    forge_model: str
    """技能工坊的模型（学习成本按它计价）。"""
    runs: list[LaneRun]

    def lane_run(self, lane: Lane, repeat: int) -> LaneRun | None:
        for run in self.runs:
            if run.lane == lane and run.repeat == repeat:
                return run
        return None

    def meta(self) -> dict[str, Any]:
        return {
            "eval_set": self.eval_set.to_jsonl(),
            "lanes": list(self.lanes),
            "repeat": self.repeat,
            "agent_model": self.agent_model,
            "forge_model": self.forge_model,
        }

    @classmethod
    def load(cls, out_dir: Path) -> EvalRun:
        """从评测输出目录读回（报告可以离线重算）。"""
        meta = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        lanes: tuple[Lane, ...] = tuple(cast(Lane, lane) for lane in meta["lanes"])
        runs: list[LaneRun] = []
        for repeat in range(1, int(meta["repeat"]) + 1):
            for lane in lanes:
                path = out_dir / lane_dir_name(lane, repeat) / "cases.jsonl"
                results = (
                    [
                        CaseResult.from_dict(json.loads(line))
                        for line in path.read_text(encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                    if path.exists()
                    else []
                )
                runs.append(LaneRun(lane, repeat, results))
        return cls(
            eval_set=EvalSet.from_jsonl(meta["eval_set"]),
            lanes=lanes,
            repeat=int(meta["repeat"]),
            agent_model=str(meta["agent_model"]),
            forge_model=str(meta["forge_model"]),
            runs=runs,
        )


def lane_dir_name(lane: Lane, repeat: int) -> str:
    return f"{lane}-r{repeat}"


OnCase = Callable[[CaseResult], None]
OnEnvChange = Callable[[Lane, int, EnvChangeStep], None]


@dataclass(frozen=True)
class LaneBackends:
    """一组专用的外部边界：两组并行跑时各用一套，互不共享客户端和时钟。"""

    llm: LLMClient
    decision_backend: DecisionBackend
    clock: Clock = default_clock
    fallback: DecisionBackend | None = None


class EvalRunner:
    def __init__(
        self,
        *,
        llm: LLMClient,
        decision_backend: DecisionBackend,
        scenario_factories: Mapping[str, ScenarioFactory],
        config: AgentConfig,
        points: DecisionPoints,
        fallback_backend: DecisionBackend | None = None,
        clock: Clock = default_clock,
        now: WallClock = utc_now,
        on_case: OnCase | None = None,
        on_env_change: OnEnvChange | None = None,
        events: Callable[[Lane, int], EventBus] | None = None,
        lane_backends: Callable[[Lane], LaneBackends] | None = None,
    ):
        """`lane_backends`：按组给出各自的大模型、决策后端和时钟（并行运行时用）；不给时
        各组共用 `llm` / `decision_backend` / `clock`。"""
        self._llm = llm
        self._backend = decision_backend
        self._fallback = fallback_backend
        self._factories = scenario_factories
        self._config = config
        self._points = points
        self._clock = clock
        self._now = now
        self._on_case = on_case
        self._on_env_change = on_env_change
        self._events = events
        self._lane_backends = lane_backends

    @property
    def agent_model(self) -> str:
        return self._config.models.agent.name

    @property
    def forge_model(self) -> str:
        return self._config.models.forge.name

    def run(
        self,
        eval_set: EvalSet,
        out_dir: Path,
        *,
        lanes: Sequence[Lane] = LANES,
        repeat: int = 1,
        parallel: bool = False,
    ) -> EvalRun:
        """`parallel`：同一遍的各组在各自的线程里同时跑（`on_case` 会从多个线程回调）。
        共用一套客户端时它们必须是线程安全的；更稳妥的做法是给 `lane_backends`。"""
        if repeat < 1:
            raise ValueError("--repeat 至少为 1")
        unknown = sorted({case.scenario for case in eval_set.cases} - set(self._factories))
        if unknown:
            raise ValueError(f"评测集里的场景没有注册：{', '.join(unknown)}")
        out_dir.mkdir(parents=True, exist_ok=True)
        if any(out_dir.iterdir()):
            raise FileExistsError(f"评测输出目录不是空的：{out_dir}")
        run = EvalRun(
            eval_set=eval_set,
            lanes=tuple(lanes),
            repeat=repeat,
            agent_model=self.agent_model,
            forge_model=self.forge_model,
            runs=[],
        )
        (out_dir / "run.json").write_text(
            json.dumps(run.meta(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for k in range(1, repeat + 1):
            if parallel and len(lanes) > 1:
                with ThreadPoolExecutor(len(lanes), thread_name_prefix="eval-lane") as pool:
                    futures = [
                        pool.submit(self._run_lane, eval_set, out_dir, lane, k) for lane in lanes
                    ]
                    run.runs.extend(future.result() for future in futures)
            else:
                for lane in lanes:
                    run.runs.append(self._run_lane(eval_set, out_dir, lane, k))
        return run

    def _run_lane(self, eval_set: EvalSet, out_dir: Path, lane: Lane, repeat: int) -> LaneRun:
        workdir = out_dir / lane_dir_name(lane, repeat)
        workdir.mkdir(parents=True)
        scenarios = ScenarioSet(
            factory(workdir / "scenarios" / sid) for sid, factory in self._factories.items()
        )
        enabled = lane == "fast"
        config = self._config.model_copy(
            update={"fast_path_enabled": enabled, "forge_enabled": enabled}
        )
        backends = (
            self._lane_backends(lane)
            if self._lane_backends is not None
            else LaneBackends(self._llm, self._backend, self._clock, self._fallback)
        )
        clock = backends.clock
        today = date.fromisoformat(eval_set.header.today)
        agent = HabitAgent(
            llm=backends.llm,
            scenarios=scenarios,
            library=SkillLibrary(workdir / "skills"),
            traces=TraceStore(workdir / "traces"),
            events=self._events(lane, repeat) if self._events else EventBus(),
            decisions=DecisionClient(
                backends.decision_backend,
                points=self._points,
                ledger=Ledger(workdir / "ledger.sqlite"),
                fallback=backends.fallback,
                clock=clock,
                now=self._now,
            ),
            config=config,
            clock=clock,
            today=lambda: today,
            now=self._now,
            executor=SkillExecutor(timeout_seconds=config.script_timeout_seconds, clock=clock),
        )
        results: list[CaseResult] = []
        applied: list[str] = []
        sink = workdir / "cases.jsonl"
        for step in eval_set.steps():
            if isinstance(step, EnvChangeStep):
                scenarios.get(step.scenario).apply_env_change(step.change_id)
                applied.append(f"{step.scenario}:{step.change_id}")
                if self._on_env_change is not None:
                    self._on_env_change(lane, repeat, step)
                continue
            # 有副作用的场景（S3）每条用例都在初始快照上执行、结束后撤销改动：检查器按
            # 初始快照判卷，只看目标组和组长，前面用例的分派和通知会让后面的判卷误判
            # （比如同一组长收到两条通知被判为重复通知）。S1 没有 checkpoint，是空操作。
            with scenario_checkpoint(scenarios.get(step.scenario)):
                result = self._run_case(agent, step, lane, repeat, applied)
            applied = []
            results.append(result)
            with sink.open("a", encoding="utf-8") as file:
                file.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")
            if self._on_case is not None:
                self._on_case(result)
        return LaneRun(lane, repeat, results)

    def _run_case(
        self, agent: HabitAgent, case: EvalCase, lane: Lane, repeat: int, applied: list[str]
    ) -> CaseResult:
        request = Request(
            text=case.request,
            scenario=case.scenario,
            truth=case.truth if case.checkable else None,
        )
        base = {
            "lane": lane,
            "repeat": repeat,
            "index": case.index,
            "case_id": case.id,
            "scenario": case.scenario,
            "kind": case.kind,
            "request": case.request,
            "env_changes_before": list(applied),
        }
        try:
            result = agent.handle(request, clarify=SimulatedUser(case.truth))
        except LLMError as exc:
            return CaseResult(
                **base,
                path="error",
                fallback_reason=None,
                fallback_detail=None,
                skill=None,
                skill_version=None,
                verdict="fail" if case.checkable else None,
                reasons=[f"大模型调用失败：{exc}"],
                cost=PerRequestCost.zero(),
                error=str(exc),
            )
        except Exception as exc:
            # 一条用例的意外错误（比如技能工坊的缺陷）不该拖垮整个评测运行
            logger.exception("用例 %s 处理出错", case.id)
            return CaseResult(
                **base,
                path="error",
                fallback_reason=None,
                fallback_detail=None,
                skill=None,
                skill_version=None,
                verdict="fail" if case.checkable else None,
                reasons=[f"处理出错：{type(exc).__name__}: {exc}"],
                cost=PerRequestCost.zero(),
                error=f"{type(exc).__name__}: {exc}",
            )
        return CaseResult(**base, **_from_request_result(result))


def _from_request_result(result: RequestResult) -> dict[str, Any]:
    fast = result.fast
    forge = result.forge
    return {
        "path": result.path,
        "fallback_reason": result.fallback_reason,
        "fallback_detail": fast.detail if fast is not None and not fast.hit else None,
        "skill": fast.skill if fast is not None else None,
        "skill_version": fast.skill_version if fast is not None else None,
        "verdict": result.check.verdict if result.check is not None else None,
        "reasons": list(result.check.reasons) if result.check is not None else [],
        "cost": result.cost,
        "forge": ForgeRecord(
            operation=forge.operation,
            outcome=forge.outcome,
            skill=forge.skill.name if forge.skill is not None else None,
            version=forge.skill.version if forge.skill is not None else None,
            cost=forge.cost,
        )
        if forge is not None
        else None,
    }
