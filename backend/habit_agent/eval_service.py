"""后台评测（回合 6，DESIGN 15）：演示服务在后台线程里跑一次评测运行，进度推到演示事件流。

- 快通道组和基线组在各自的线程里同时处理同一份冻结评测集（默认取 `backend/evals/sets/`
  下的文件），每组用自己的大模型 / 决策后端客户端。输出目录是 `runtime/evals/<运行>/`，
  技能库、轨迹、账本和场景数据都在里面，和交互式演示的 `runtime/demo/` 互不相干；评测
  运行时交互式演示照常可用（两者不共享忙碌状态）。
- 每组每处理完一条用例，发一条 `eval_progress`：这条用例的路径、判卷结论、单次成本、学习
  成本，以及到这一条为止的累计总账和汇总指标。数字全部来自 10 的报告函数（`case_rows` /
  `summarize`），与最终的 report.json 同口径。开始发 `eval_started`，结束写 report.json /
  report.md 并发 `eval_finished`（带报告摘要）。
- 同一时刻只有一次后台评测；进行中再启动会被拒绝（`EvalRunning`，带上进行中的运行）。
- 已完成的运行（包括命令行 `habit-agent eval run` 跑出来的）可以按目录名读回：进度记录
  由逐条结果重新算出，和实时推送的 `eval_progress` 完全相同，界面用同一套归约展示。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from habit_agent.decision import WallClock, utc_now
from habit_agent.evals.eval_set import EvalSet
from habit_agent.evals.report import (
    REPORT_FORMAT,
    build_report,
    case_rows,
    summarize,
    write_report,
)
from habit_agent.evals.runner import LANES, CaseResult, EvalRun, EvalRunner, Lane, OnCase
from habit_agent.events import EventType
from habit_agent.pricing import DEFAULT_PRICING, Pricing

logger = logging.getLogger(__name__)

RunStatus = Literal["running", "finished", "failed", "incomplete"]
STATUS_FILE = "background.json"
"""后台评测在运行目录里记下的状态（命令行跑出来的运行没有这个文件）。"""
DEFAULT_SET = "default"
_RUN_ID = re.compile(r"^[\w.-]+$")

Row = dict[str, Any]
Publish = Callable[[EventType, dict[str, Any]], None]


@dataclass(frozen=True)
class PreparedEval:
    """一次后台评测要用的评测运行器，以及结束后要关掉的客户端。"""

    runner: EvalRunner
    close: Callable[[], None]


EvalRunnerFactory = Callable[[OnCase], PreparedEval]
"""按"每条用例完成时的回调"创建运行器。缺密钥等无法创建时抛 `RuntimeUnavailable`。"""


class EvalRunning(Exception):
    """已经有一次后台评测在跑。`run` 是进行中那次运行的状态。"""

    def __init__(self, run: dict[str, Any]):
        super().__init__(run["run_id"])
        self.run = run


class UnknownEvalSet(KeyError):
    """评测集目录里没有这个评测集。"""


class UnknownEvalRun(KeyError):
    """评测输出目录里没有这次运行。"""


class EvalNotFinished(Exception):
    """运行还没结束，报告还没生成。"""


def truncate(eval_set: EvalSet, limit: int) -> EvalSet:
    """只取评测集的前 `limit` 条（小评测）；位置超出范围的环境变化一并去掉。"""
    if limit < 1:
        raise ValueError("条数至少为 1")
    if limit >= len(eval_set.cases):
        return eval_set
    cases = eval_set.cases[:limit]
    kinds: dict[str, int] = {}
    for case in cases:
        kinds[case.kind] = kinds.get(case.kind, 0) + 1
    mix: dict[str, int] = {}
    for case in cases:
        mix[case.scenario] = mix.get(case.scenario, 0) + 1
    header = replace(
        eval_set.header,
        total=limit,
        kinds=kinds,
        mix=mix,
        notes=[*eval_set.header.notes, f"只取评测集前 {limit} 条（共 {len(eval_set.cases)} 条）"],
    )
    env_changes = tuple(step for step in eval_set.env_changes if step.before <= limit)
    return replace(eval_set, header=header, cases=cases, env_changes=env_changes)


# ---------------------------------------------------------------- 进度记录与报告摘要


def lane_summary(summary: Mapping[str, Any]) -> Row:
    """report.json 的 summary 里界面要用的部分（`EvalLaneSummaryData`）。"""
    per_request = summary["per_request"]
    return {
        "cases": summary["cases"],
        "checked": summary["checked"],
        "passed": summary["passed"],
        "success_rate": summary["success_rate"],
        "same_kind": summary["same_kind"],
        "same_kind_hits": summary["same_kind_hits"],
        "hit_rate": summary["hit_rate"],
        "hit_rate_after_cold_start": summary["hit_rate_after_cold_start"],
        "fast_hits": summary["fast_hits"],
        "mismatches": summary["mismatches"],
        "mismatch_rate": summary["mismatch_rate"],
        "fallbacks": summary["fallbacks"],
        "fallback_rate": summary["fallback_rate"],
        "traps": summary["traps"],
        "traps_rejected": summary["traps_rejected"],
        "trap_rejection_rate": summary["trap_rejection_rate"],
        "mean_llm_tokens": per_request["mean_llm_tokens"],
        "mean_ms": per_request["mean_ms"],
        "mean_cny": per_request["mean_cny"],
        "forge_runs": summary["total"]["forge_runs"],
    }


def _totals(rows: Sequence[Row]) -> Row:
    forges = [row["forge"] for row in rows if row["forge"] is not None]
    last = rows[-1]["cumulative"] if rows else {"cny": 0.0, "llm_tokens": 0, "ms": 0}
    return {
        "cny": float(last["cny"]),
        "llm_tokens": round(last["llm_tokens"]),
        "ms": round(last["ms"]),
        "jev_input_tokens": sum(row["jev_input_tokens"] for row in rows)
        + sum(forge["jev_input_tokens"] for forge in forges),
        "learning_cny": float(sum(forge["cny"] for forge in forges)),
        "learning_llm_tokens": sum(forge["llm_tokens"] for forge in forges),
        "learning_ms": sum(forge["ms"] for forge in forges),
    }


def progress_data(
    run_id: str, lane: Lane, rows: Sequence[Row], eval_set: EvalSet, total: int
) -> Row:
    """`rows` 是这一组到目前为止的逐条明细（`case_rows`），最后一条是刚完成的用例。"""
    row = rows[-1]
    forge = row["forge"]
    return {
        "run_id": run_id,
        "lane": lane,
        "done": len(rows),
        "total": total,
        "index": row["index"],
        "case_id": row["case_id"],
        "scenario": row["scenario"],
        "kind": row["kind"],
        "request": row["request"],
        "path": row["path"],
        "fallback_reason": row["fallback_reason"],
        "verdict": row["verdict"],
        "reasons": list(row["reasons"]),
        "skill": row["skill"],
        "skill_version": row["skill_version"],
        "error": row["error"],
        "env_changes_before": list(row["env_changes_before"]),
        "cost": {
            "llm_tokens": row["llm_tokens"],
            "llm_cached_tokens": row["llm_cached_tokens"],
            "jev_input_tokens": row["jev_input_tokens"],
            "ms": row["ms"],
            "cny": float(row["request_cny"]),
        },
        "forge": {
            "operation": forge["operation"],
            "outcome": forge["outcome"],
            "skill": forge["skill"],
            "version": forge["version"],
            "llm_tokens": forge["llm_tokens"],
            "jev_input_tokens": forge["jev_input_tokens"],
            "ms": forge["ms"],
            "cny": float(forge["cny"]),
        }
        if forge is not None
        else None,
        "cumulative": _totals(rows),
        "summary": lane_summary(summarize(rows, eval_set)),
    }


def summary_data(report: Mapping[str, Any]) -> Row | None:
    """report.json → `EvalSummaryData`（只看第 1 遍；后台评测只跑一遍）。"""
    lanes = [entry for entry in report["lanes"] if entry["repeat"] == 1]
    if not lanes:
        return None
    first = next((repeat for repeat in report["repeats"] if repeat["repeat"] == 1), None)
    comparison = first["comparison"] if first is not None else None
    targets = first["targets"] if first is not None else []
    return {
        "lanes": [
            {
                "lane": entry["lane"],
                "summary": lane_summary(entry["summary"]),
                "total": _totals(entry["cases"]),
            }
            for entry in lanes
        ],
        "break_even": dict(comparison["break_even"]) if comparison else None,
        "stays_below": dict(comparison["stays_below"]) if comparison else None,
        "hit_latency_ratio": comparison["hit_latency_ratio"] if comparison else None,
        "hit_token_ratio": comparison["hit_token_ratio"] if comparison else None,
        "hit_token_ratio_with_jev": comparison["hit_token_ratio_with_jev"] if comparison else None,
        "targets": [
            {
                "metric": target["metric"],
                "title": target["title"],
                "target": target["target"],
                "actual": target["actual"],
                "baseline": target.get("baseline"),
                "met": target["met"],
            }
            for target in targets
        ],
    }


def started_data(run_id: str, eval_set: EvalSet, lanes: Sequence[Lane], limit: int | None) -> Row:
    return {
        "run_id": run_id,
        "eval_set": eval_set.header.name,
        "total": len(eval_set.cases),
        "lanes": list(lanes),
        "kinds": dict(eval_set.header.kinds),
        "env_changes": [
            {
                "before": step.before,
                "scenario": step.scenario,
                "change_id": step.change_id,
                "title": step.title,
            }
            for step in eval_set.env_changes
        ],
        "limit": limit,
    }


# ---------------------------------------------------------------- 后台运行


@dataclass
class _Active:
    run_id: str
    out_dir: Path
    eval_set: EvalSet
    lanes: tuple[Lane, ...]
    limit: int | None
    agent_model: str
    forge_model: str
    started_at: str
    status: RunStatus = "running"
    error: str | None = None
    finished_at: str | None = None
    results: dict[Lane, list[CaseResult]] = field(default_factory=dict)

    def state(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "eval_set": self.eval_set.header.name,
            "total": len(self.eval_set.cases),
            "lanes": list(self.lanes),
            "limit": self.limit,
            "status": self.status,
            "done": {lane: len(self.results.get(lane, [])) for lane in self.lanes},
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class BackgroundEval:
    def __init__(
        self,
        runner_factory: EvalRunnerFactory,
        *,
        sets_dir: Path,
        runs_dir: Path,
        publish: Publish,
        pricing: Pricing = DEFAULT_PRICING,
        now: WallClock = utc_now,
        default_set: str = DEFAULT_SET,
    ):
        """`publish`：把评测事件发到演示事件流（线程安全）。"""
        self._factory = runner_factory
        self._sets_dir = sets_dir
        self._runs_dir = runs_dir
        self._publish = publish
        self._pricing = pricing
        self._now = now
        self._default_set = default_set
        self._lock = threading.Lock()
        self._active: _Active | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ 评测集

    def sets(self) -> list[dict[str, Any]]:
        """可选的冷冻评测集，默认的那个排第一。"""
        items: list[dict[str, Any]] = []
        for path in self._set_paths():
            header = EvalSet.load(path)
            items.append(
                {
                    "name": path.stem,
                    "total": len(header.cases),
                    "kinds": dict(header.header.kinds),
                    "mix": dict(header.header.mix),
                    "env_changes": len(header.env_changes),
                    "default": path.stem == self._resolve_default(),
                }
            )
        return sorted(items, key=lambda item: (not item["default"], item["name"]))

    def _set_paths(self) -> list[Path]:
        return sorted(self._sets_dir.glob("*.jsonl")) if self._sets_dir.exists() else []

    def _resolve_default(self) -> str | None:
        names = [path.stem for path in self._set_paths()]
        if self._default_set in names:
            return self._default_set
        return names[0] if names else None

    def _load_set(self, name: str | None) -> EvalSet:
        name = name or self._resolve_default()
        if name is None or not _RUN_ID.match(name):
            raise UnknownEvalSet(f"没有评测集：{name}")
        path = self._sets_dir / f"{name}.jsonl"
        if not path.exists():
            raise UnknownEvalSet(f"没有评测集：{name}")
        return EvalSet.load(path)

    # ------------------------------------------------------------ 启动与状态

    def start(self, set_name: str | None = None, limit: int | None = None) -> dict[str, Any]:
        """在后台启动一次评测运行并立即返回它的状态。已经有一次在跑时抛 `EvalRunning`。"""
        with self._lock:
            if self._active is not None and self._active.status == "running":
                raise EvalRunning(self._active.state())
            eval_set = self._load_set(set_name)
            if limit is not None:
                eval_set = truncate(eval_set, limit)
            prepared = self._factory(self._on_case)
            run_id = self._new_run_id(eval_set, limit)
            out_dir = self._runs_dir / run_id
            active = _Active(
                run_id=run_id,
                out_dir=out_dir,
                eval_set=eval_set,
                lanes=LANES,
                limit=limit,
                agent_model=prepared.runner.agent_model,
                forge_model=prepared.runner.forge_model,
                started_at=self._stamp(),
                results={lane: [] for lane in LANES},
            )
            self._active = active
            self._publish("eval_started", started_data(run_id, eval_set, LANES, limit))
            thread = threading.Thread(
                target=self._run, args=(active, prepared), name="habit-agent-eval", daemon=True
            )
            self._thread = thread
            thread.start()
            return active.state()

    def current(self) -> dict[str, Any] | None:
        """本进程最近一次后台评测的状态；还没启动过时为 None。"""
        with self._lock:
            return self._active.state() if self._active is not None else None

    def wait(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        current = self.current()
        return current is None or current["status"] != "running"

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    def _new_run_id(self, eval_set: EvalSet, limit: int | None) -> str:
        stamp = self._now().strftime("%Y%m%d-%H%M%S")
        size = f"-n{len(eval_set.cases)}" if limit is not None else ""
        base = f"{eval_set.header.name}{size}-{stamp}"
        run_id, suffix = base, 1
        while (self._runs_dir / run_id).exists():
            suffix += 1
            run_id = f"{base}-{suffix}"
        return run_id

    def _on_case(self, result: CaseResult) -> None:
        with self._lock:
            active = self._active
            if active is None:
                return
            results = active.results.setdefault(result.lane, [])
            results.append(result)
            rows = case_rows(
                results,
                self._pricing,
                agent_model=active.agent_model,
                forge_model=active.forge_model,
            )
            data = progress_data(
                active.run_id, result.lane, rows, active.eval_set, len(active.eval_set.cases)
            )
            self._publish("eval_progress", data)

    def _run(self, active: _Active, prepared: PreparedEval) -> None:
        summary: Row | None = None
        error: str | None = None
        try:
            run = prepared.runner.run(
                active.eval_set, active.out_dir, lanes=active.lanes, parallel=True
            )
            write_report(run, active.out_dir, self._pricing)
            summary = summary_data(build_report(run, self._pricing))
        except Exception as exc:
            logger.exception("后台评测失败")
            error = f"{type(exc).__name__}: {exc}"[:2000]
            summary = self._partial_summary(active.out_dir)
        finally:
            prepared.close()
        with self._lock:
            active.status = "failed" if error else "finished"
            active.error = error
            active.finished_at = self._stamp()
            self._write_status(active)
            self._publish(
                "eval_finished",
                {
                    "run_id": active.run_id,
                    "status": active.status,
                    "error": error,
                    "summary": summary,
                },
            )

    def _partial_summary(self, out_dir: Path) -> Row | None:
        """失败时按已完成的用例写一份报告，界面和报告照样能看到前面的结果。"""
        try:
            run = EvalRun.load(out_dir)
            write_report(run, out_dir, self._pricing)
            return summary_data(build_report(run, self._pricing))
        except Exception:
            logger.exception("失败的后台评测没能生成部分报告")
            return None

    def _write_status(self, active: _Active) -> None:
        if active.out_dir.exists():
            (active.out_dir / STATUS_FILE).write_text(
                json.dumps(active.state(), ensure_ascii=False, indent=2), encoding="utf-8"
            )

    # ------------------------------------------------------------ 已完成的运行

    def runs(self) -> list[dict[str, Any]]:
        """评测输出目录里的全部运行（有 run.json 的目录），新的在前。"""
        if not self._runs_dir.exists():
            return []
        found = [path for path in self._runs_dir.iterdir() if (path / "run.json").exists()]
        found.sort(key=lambda path: (path / "run.json").stat().st_mtime, reverse=True)
        items: list[dict[str, Any]] = []
        for path in found:
            try:
                run = EvalRun.load(path)
            except Exception:
                logger.exception("读不了评测运行 %s", path)
                continue
            items.append(
                {
                    "run_id": path.name,
                    "eval_set": run.eval_set.header.name,
                    "total": len(run.eval_set.cases),
                    "lanes": list(run.lanes),
                    "status": self._status(path),
                    "done": {r.lane: len(r.results) for r in run.runs if r.repeat == 1},
                }
            )
        return items

    def snapshot(self, run_id: str) -> dict[str, Any]:
        """一次运行的完整记录：开始信息、全部进度记录（与实时推送的 `eval_progress` 相同，
        按用例序号排列）、状态和报告摘要。"""
        path = self._run_dir(run_id)
        run = EvalRun.load(path)
        status = self._status(path)
        progress: list[Row] = []
        for lane_run in run.runs:
            if lane_run.repeat != 1:
                continue
            rows = case_rows(
                lane_run.results,
                self._pricing,
                agent_model=run.agent_model,
                forge_model=run.forge_model,
            )
            progress += [
                progress_data(
                    run_id, lane_run.lane, rows[: i + 1], run.eval_set, len(run.eval_set.cases)
                )
                for i in range(len(rows))
            ]
        order = {lane: i for i, lane in enumerate(LANES)}
        progress.sort(key=lambda item: (item["index"], order[item["lane"]]))
        limit = self._limit(path)
        summary = None if status == "running" else summary_data(build_report(run, self._pricing))
        return {
            "started": started_data(run_id, run.eval_set, run.lanes, limit),
            "progress": progress,
            "status": status,
            "error": self._saved(path).get("error"),
            "summary": summary,
        }

    def report(self, run_id: str) -> dict[str, Any]:
        path = self._ready_report(run_id) / "report.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def report_markdown(self, run_id: str) -> str:
        return (self._ready_report(run_id) / "report.md").read_text(encoding="utf-8")

    def _ready_report(self, run_id: str) -> Path:
        path = self._run_dir(run_id)
        if self._status(path) == "running":
            raise EvalNotFinished(run_id)
        if not self._report_is_current(path):
            # 命令行中途退出的运行没有报告：按已完成的用例补一份。单价表变过（例如旧报告
            # 还是美元）或报告格式变过（例如总账还没拆成两本账）时重算，逐条结果不变，
            # 不需要重新调用模型
            write_report(EvalRun.load(path), path, self._pricing)
        return path

    def _report_is_current(self, path: Path) -> bool:
        json_path = path / "report.json"
        if not json_path.exists() or not (path / "report.md").exists():
            return False
        try:
            saved = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return (
            saved.get("pricing") == self._pricing.to_dict() and saved.get("format") == REPORT_FORMAT
        )

    def _run_dir(self, run_id: str) -> Path:
        path = self._runs_dir / run_id
        if not _RUN_ID.match(run_id) or not (path / "run.json").exists():
            raise UnknownEvalRun(f"没有评测运行：{run_id}")
        return path

    def _status(self, path: Path) -> RunStatus:
        with self._lock:
            active = self._active
            if active is not None and active.out_dir == path:
                return active.status
        saved = self._saved(path).get("status")
        if saved in ("finished", "failed"):
            return saved
        return "finished" if (path / "report.json").exists() else "incomplete"

    def _saved(self, path: Path) -> dict[str, Any]:
        file = path / STATUS_FILE
        return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}

    def _limit(self, path: Path) -> int | None:
        limit = self._saved(path).get("limit")
        return limit if isinstance(limit, int) else None
