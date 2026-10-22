"""账本报告与阈值扫描（DESIGN 12；PRD 55、56）。

报告：按决策点列出通过率、平均耗时和与真实结果的一致性。同一次后端调用的多行共享
`call_id`，所以调用次数、耗时和输入 token 都按 `call_id` 去重，口径与 10 的评测报告一致
（10 里 `jev_calls` 就是一次 `DecisionClient.ask`）。

扫描：在一个决策点的历史记录上对每个候选阈值重新判定"是否通过"，算出命中率（判定通过的
比例）和误匹配率（判定通过、但真实结果其实是 fail 的比例），用来选阈值。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from habit_agent.decision.ledger import LedgerEntry

SWEEP_STEPS: tuple[float, ...] = tuple(round(0.05 * index, 2) for index in range(1, 20))
"""候选阈值：0.05 到 0.95，步长 0.05。"""

PASS = "pass"
FAIL = "fail"


def winner_prob(entry: LedgerEntry) -> float:
    """账本行里与阈值比较的值：Noul 用 yes 概率，Choice 用胜出项概率，Score 用期望分。"""
    if entry.primitive == "noul":
        return float(entry.probs.get("yes", 0.0))
    if entry.primitive == "choice":
        return max((float(value) for value in entry.probs.values()), default=0.0)
    return float(entry.score or 0.0)


# ------------------------------------------------------------------ 报告


@dataclass(frozen=True)
class PointSummary:
    decision_id: str
    modes: tuple[str, ...]
    """这条决策点上出现过的模式（active / shadow）。"""
    backends: tuple[str, ...]
    rows: int
    calls: int
    """按 `call_id` 去重的后端调用次数。"""
    passed: int
    pass_rate: float
    avg_latency_ms: float
    input_tokens: int
    degraded: int
    """由降级后端作答的行数。"""
    judged: int
    """有真实结果（回填了 `outcome`）的行数。"""
    agree: int
    agreement: float | None
    false_pass: int
    """判定通过、但真实结果是 fail。"""
    false_block: int
    """判定不通过、但真实结果是 pass。"""

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "modes": list(self.modes),
            "backends": list(self.backends),
            "rows": self.rows,
            "calls": self.calls,
            "passed": self.passed,
            "pass_rate": self.pass_rate,
            "avg_latency_ms": self.avg_latency_ms,
            "input_tokens": self.input_tokens,
            "degraded": self.degraded,
            "judged": self.judged,
            "agree": self.agree,
            "agreement": self.agreement,
            "false_pass": self.false_pass,
            "false_block": self.false_block,
        }


@dataclass(frozen=True)
class LedgerReport:
    path: str
    total_rows: int
    total_calls: int
    requests: int
    degraded_rows: int
    judged_rows: int
    points: tuple[PointSummary, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger": self.path,
            "total_rows": self.total_rows,
            "total_calls": self.total_calls,
            "requests": self.requests,
            "degraded_rows": self.degraded_rows,
            "judged_rows": self.judged_rows,
            "points": [point.to_dict() for point in self.points],
        }


def build_report(entries: Sequence[LedgerEntry], *, path: str = "") -> LedgerReport:
    """按决策点汇总账本。同一次调用的多行只算一次调用次数、耗时和输入 token。"""
    grouped: dict[str, list[LedgerEntry]] = {}
    for entry in entries:
        grouped.setdefault(entry.decision_id, []).append(entry)
    points = tuple(_summarize(decision_id, group) for decision_id, group in grouped.items())
    return LedgerReport(
        path=path,
        total_rows=len(entries),
        total_calls=len({entry.call_id for entry in entries}),
        requests=len({entry.request_id for entry in entries if entry.request_id}),
        degraded_rows=sum(1 for entry in entries if entry.degraded),
        judged_rows=sum(1 for entry in entries if entry.outcome is not None),
        points=points,
    )


def _summarize(decision_id: str, group: Sequence[LedgerEntry]) -> PointSummary:
    rows = len(group)
    calls: dict[str, LedgerEntry] = {}
    for entry in group:
        calls.setdefault(entry.call_id, entry)
    passed = sum(1 for entry in group if entry.passed)
    judged = [entry for entry in group if entry.outcome is not None]
    agree = sum(1 for entry in judged if entry.passed == (entry.outcome == PASS))
    latencies = [entry.latency_ms for entry in calls.values()]
    return PointSummary(
        decision_id=decision_id,
        modes=tuple(sorted({entry.mode for entry in group})),
        backends=tuple(sorted({entry.backend for entry in group})),
        rows=rows,
        calls=len(calls),
        passed=passed,
        pass_rate=passed / rows,
        avg_latency_ms=sum(latencies) / len(latencies),
        input_tokens=sum(entry.input_tokens or 0 for entry in calls.values()),
        degraded=sum(1 for entry in group if entry.degraded),
        judged=len(judged),
        agree=agree,
        agreement=agree / len(judged) if judged else None,
        false_pass=sum(1 for entry in judged if entry.passed and entry.outcome == FAIL),
        false_block=sum(1 for entry in judged if not entry.passed and entry.outcome == PASS),
    )


def render_report(report: LedgerReport) -> str:
    lines = [
        "# 决策账本报告",
        "",
        f"- 账本：`{report.path}`",
        f"- 行数 {report.total_rows} · 后端调用 {report.total_calls}（按 call_id 去重）"
        f" · 请求 {report.requests}",
        f"- 已回填真实结果 {report.judged_rows} 行 · 降级作答 {report.degraded_rows} 行",
        "",
        "| 决策点 | 模式 | 后端 | 行数 | 调用 | 通过率 | 平均耗时 | 输入 token "
        "| 降级 | 一致性 | 误通过 | 误拦截 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for point in report.points:
        lines.append(
            f"| {point.decision_id} | {'/'.join(point.modes)} | {'/'.join(point.backends)} "
            f"| {point.rows} | {point.calls} | {_pct(point.pass_rate)} "
            f"| {point.avg_latency_ms:.0f} ms | {point.input_tokens} | {point.degraded} "
            f"| {_agreement(point)} | {point.false_pass} | {point.false_block} |"
        )
    lines += [
        "",
        "说明：通过率 = 判定通过的行数 / 该决策点的行数；平均耗时与输入 token 按 `call_id` 去重",
        "（同一次调用里 D1 和 D2 共享）；一致性 = 判定通过与否与回填的真实结果一致的行数 /",
        "已回填的行数（`pass` 视为应该通过，`fail` 视为不该通过）；误通过 = 判定通过但真实结果",
        "为 fail，误拦截 = 判定不通过但真实结果为 pass。",
    ]
    return "\n".join(lines) + "\n"


def _agreement(point: PointSummary) -> str:
    if point.agreement is None:
        return "—"
    return f"{_pct(point.agreement)}（{point.agree}/{point.judged}）"


# ------------------------------------------------------------------ 阈值扫描


@dataclass(frozen=True)
class SweepRow:
    threshold: float
    hits: int
    """判定通过的行数。"""
    hit_rate: float
    mismatches: int
    """判定通过、但真实结果是 fail。"""
    mismatch_rate: float | None
    misses: int
    """判定不通过、但真实结果是 pass。"""
    miss_rate: float
    current: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "threshold": self.threshold,
            "hits": self.hits,
            "hit_rate": self.hit_rate,
            "mismatches": self.mismatches,
            "mismatch_rate": self.mismatch_rate,
            "misses": self.misses,
            "miss_rate": self.miss_rate,
            "current": self.current,
        }


@dataclass(frozen=True)
class SweepReport:
    decision_id: str
    rows: int
    judged: int
    skipped: int
    """没有回填真实结果、无法参与扫描的行数。"""
    current_threshold: float | None
    suggested: float | None
    max_mismatch: float
    candidates: tuple[SweepRow, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "rows": self.rows,
            "judged": self.judged,
            "skipped": self.skipped,
            "current_threshold": self.current_threshold,
            "suggested": self.suggested,
            "max_mismatch": self.max_mismatch,
            "candidates": [row.to_dict() for row in self.candidates],
        }


def sweep(
    entries: Sequence[LedgerEntry],
    decision_id: str,
    *,
    steps: Sequence[float] = SWEEP_STEPS,
    max_mismatch: float = 0.02,
) -> SweepReport:
    """在一个决策点的历史记录上扫描候选阈值。

    命中率 = 该阈值下判定通过的行数 / 已回填真实结果的行数；误匹配率 = 判定通过但真实结果
    为 fail 的行数 / 判定通过的行数。推荐阈值取"误匹配率不超过 `max_mismatch` 且命中率最高"
    的候选；命中率相同时取更高的阈值（更保守）。
    """
    point = [entry for entry in entries if entry.decision_id == decision_id]
    judged = [entry for entry in point if entry.outcome is not None]
    thresholds = Counter(entry.threshold for entry in point)
    current = thresholds.most_common(1)[0][0] if thresholds else None
    rows: list[SweepRow] = []
    for step in steps:
        hits = mismatches = misses = 0
        for entry in judged:
            if winner_prob(entry) >= step:
                hits += 1
                if entry.outcome == FAIL:
                    mismatches += 1
            elif entry.outcome == PASS:
                misses += 1
        rows.append(
            SweepRow(
                threshold=step,
                hits=hits,
                hit_rate=hits / len(judged) if judged else 0.0,
                mismatches=mismatches,
                mismatch_rate=mismatches / hits if hits else None,
                misses=misses,
                miss_rate=misses / len(judged) if judged else 0.0,
                current=current is not None and abs(step - current) < 1e-9,
            )
        )
    acceptable = [
        row for row in rows if row.mismatch_rate is not None and row.mismatch_rate <= max_mismatch
    ]
    suggested = (
        max(acceptable, key=lambda row: (row.hit_rate, row.threshold)).threshold
        if acceptable
        else None
    )
    return SweepReport(
        decision_id=decision_id,
        rows=len(point),
        judged=len(judged),
        skipped=len(point) - len(judged),
        current_threshold=current,
        suggested=suggested,
        max_mismatch=max_mismatch,
        candidates=tuple(rows),
    )


def render_sweep(report: SweepReport) -> str:
    lines = [
        f"# 阈值扫描：{report.decision_id}",
        "",
        f"- 该决策点 {report.rows} 行，其中已回填真实结果 {report.judged} 行"
        f"（{report.skipped} 行没有结果，跳过）",
        f"- 当前阈值 {report.current_threshold} · 误匹配率上限 {report.max_mismatch}"
        f" · 推荐阈值 {report.suggested if report.suggested is not None else '—'}",
        "",
        "| 阈值 | 通过 | 命中率 | 误通过 | 误匹配率 | 误拦截 | 漏过率 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report.candidates:
        mark = " ←当前" if row.current else ""
        mismatch = "—" if row.mismatch_rate is None else _pct(row.mismatch_rate)
        lines.append(
            f"| {row.threshold:.2f}{mark} | {row.hits} | {_pct(row.hit_rate)} "
            f"| {row.mismatches} | {mismatch} | {row.misses} | {_pct(row.miss_rate)} |"
        )
    lines += [
        "",
        "说明：命中率 = 该阈值下判定通过的行数 / 已回填真实结果的行数；误匹配率 = 判定通过但",
        "真实结果为 fail 的行数 / 判定通过的行数；漏过率 = 判定不通过但真实结果为 pass 的行数 /",
        "已回填真实结果的行数。推荐阈值 = 误匹配率不超过上限、命中率最高的候选（并列取更高阈值）。",
    ]
    return "\n".join(lines) + "\n"


def write_report(path: Path, text: str, data: Any) -> tuple[Path, Path]:
    """把报告写成 `<path>.md` 和 `<path>.json`，返回两个路径。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    markdown = path.with_suffix(".md")
    payload = path.with_suffix(".json")
    markdown.write_text(text, encoding="utf-8")
    payload.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return markdown, payload


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"
