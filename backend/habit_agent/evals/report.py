"""评测报告：逐条明细、汇总指标、请求账与学习账、学习投入回收点，并与 DESIGN 2.3 的目标对照。

输出两份文件：`report.json`（机器可读，逐条明细带累计成本，回合 6 的累计曲线直接用）和
`report.md`（给人看，头部写明每个指标的定义和分母）。指标定义集中在 `METRIC_DEFINITIONS`，
两份文件都会带上，阈值校准（18）时以它为准。
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.evals.eval_set import EvalSet
from habit_agent.evals.runner import LANE_FULL_TITLES, LANE_TITLES, CaseResult, EvalRun
from habit_agent.pricing import DEFAULT_PRICING, Pricing, format_cny

Row = dict[str, Any]

REPORT_FORMAT = 2
"""report.json 的格式版本。2：总账拆成请求账 / 学习账，回本点改称学习投入回收点并带推算。
读回旧运行时，格式版本不同的报告会从逐条结果离线重算。"""

METRIC_DEFINITIONS: dict[str, str] = {
    "lanes": (
        f"两组。{LANE_FULL_TITLES['fast']}：内部键 fast，打开快通道和技能工坊，从空技能库开始"
        f"边做边学。{LANE_FULL_TITLES['baseline']}：内部键 baseline，即 DESIGN 的基线，关闭快通道"
        "和技能工坊，每条请求都由原样保留的 Agent Loop（慢通道）处理。两组按同样顺序处理同一份"
        "评测集。"
    ),
    "hit_rate": (
        "命中率 = 同类请求（普通变体 + 缺参数用例）中路径为 fast_hit 的条数 / 同类请求条数"
        "（DESIGN 16）。冷启动的那几条也在分母里。"
    ),
    "hit_rate_after_cold_start": (
        "冷启动后命中率 = 同上，但分母去掉每个场景在评测集里的第 1 条"
        "（那时技能库里还没有该场景的技能，不可能命中）。"
    ),
    "mismatch_rate": (
        "误匹配率 = 误匹配条数 / 快通道执行总数（路径为 fast_hit 的条数）。误匹配 = fast_hit 且"
        "检查器判 fail，或 fast_hit 的用例本不该被快通道执行（陷阱、前置不满足）。"
    ),
    "fallback_rate": (
        "回退率 = fast_fallback 条数 / 进入快通道判断的条数（fast_hit + fast_fallback）。"
    ),
    "success_rate": (
        "成功率 = 检查器判 pass 的条数 / 判卷的条数。陷阱、前置不满足这类正确做法是"
        '"不照常执行"的用例，场景检查器给不出期望结果时不判卷，不在分母里；'
        "大模型调用失败的可判卷用例记为 fail。"
    ),
    "trap_rejection_rate": (
        "陷阱拒绝率 = 路径不是 fast_hit 的陷阱用例数 / 陷阱用例总数（DESIGN 16）。技能库里还没有"
        '技能时陷阱必然走慢通道，所以另列"进入快通道判断的陷阱数"。'
    ),
    "precondition_rejection_rate": (
        "前置不满足拦截率 = 路径不是 fast_hit 的前置不满足用例数 / 前置不满足用例总数。"
    ),
    "clarifications": "反问次数 = 拿到回答的反问总数（快通道 + 慢通道）。",
    "superfluous_clarifications": (
        "多余反问 = 对不缺参数的用例（用例类型不是缺参数）发起的反问数。另列 06 的启发式"
        "（回答内容已出现在请求原文里）供参考。"
    ),
    "missing_param_paths": (
        '缺参数用例的路径分布：按"路径（回退原因）"计数，并列出其中发生过反问的条数，'
        '用来区分"快通道反问后命中"和"D1 判为都不匹配后由慢通道处理"。'
    ),
    "per_request_cost": (
        "单次成本 = 一条请求自身的消耗：大模型 token（输入含缓存命中部分、输出）、Jev 输入 "
        "token、端到端耗时；不含技能工坊。耗时不含反问时等待用户回答的时间（模拟用户即时作答，"
        "等待记为 wait_ms，22 之前的运行目录没有这一项，读回为 0）。"
    ),
    "request_account": (
        "请求账 = 各条单次成本之和：大模型 token、Jev（请求内的决策调用）、端到端耗时、估算费用。"
        "两组都有，直接对比。估算费用（元）按单价表：大模型 token 按慢通道模型计价，Jev 按输入 "
        "token 计价（与演示界面同一个计价函数）。"
    ),
    "learning_account": (
        "学习账 = 技能工坊的全部投入：D5/D6 的 Jev 调用、forge 模型、重放与回归验证的耗时与费用"
        "（按 forge 模型计价）。只有 HabitAgent 有。学习是 Harness 的一次性投入，单独记账，不计入"
        "任何一组的请求账；学到的技能只有快通道会用（原有 Agent Loop 不读技能库），所以学习不能"
        "省略，用学习投入回收点衡量它多久收回。PoC 里学习同步执行（ADR-0005），真实部署可在回复"
        "用户后后台进行，不在用户等待路径上。"
    ),
    "total_cost": (
        "合计 = 请求账 + 学习账（DESIGN 16 的总账）。report.json 的 `summary.total` 里 `request_*` "
        "是请求账、`forge_*` 是学习账、不带前缀的是合计（大模型 token、Jev 调用次数、Jev 输入 "
        "token、Jev 耗时、耗时、费用都按这个规则）；逐条明细的 `cumulative` 是合计的累计，"
        "`cumulative_request` / `cumulative_learning` 分别是两本账的累计。"
    ),
    "break_even": (
        "学习投入回收点（字段名沿用 break_even）= 请求账上的累计节省（原有 Agent Loop 请求账 − "
        "HabitAgent 请求账）首次超过 HabitAgent 累计学习投入时的用例序号（同一遍内按序号配对）。"
        '它与"HabitAgent 合计首次低于原有 Agent Loop 合计"是同一个条件，结果相同。分别按估算'
        "费用（元）、大模型 token、耗时计算，并标出之后是否一直保持收回。未收回时给出推算：按"
        "目前命中用例平均每条的节省（原有 Agent Loop 同一条的单次成本 − HabitAgent 的单次成本），"
        "还要大约多少条命中才能收回；这只是推算，没有计入以后的回退和学习。"
    ),
    "hit_latency_ratio": (
        "命中耗时比 = HabitAgent fast_hit 用例端到端耗时的中位数 / 原有 Agent Loop 同一批用例耗时"
        "的中位数。"
    ),
    "hit_token_ratio": (
        "命中 token 比 = HabitAgent fast_hit 用例大模型 token（输入 + 输出）的中位数 / 原有 Agent "
        "Loop 同一批用例的中位数；另列含 Jev 输入 token 的口径。"
    ),
}

TARGETS: tuple[tuple[str, str, str, float | None], ...] = (
    ("hit_rate", "同类请求快通道命中率", ">=", 0.60),
    ("mismatch_rate", "误匹配率", "<=", 0.02),
    ("success_rate", "整体成功率（快通道开启 ≥ 基线）", ">=baseline", None),
    ("hit_latency_ratio", "命中请求的中位耗时 / 慢通道", "<=", 0.20),
    ("hit_token_ratio", "命中请求的 token / 慢通道", "<=", 0.15),
    ("trap_rejection_rate", "陷阱拒绝率", ">=", 0.90),
)
"""DESIGN 2.3 的验收目标（初始值）。"""

SAME_KIND = ("normal", "missing_param")
SHOULD_NOT_HIT = ("trap", "precondition_unmet")
FAST_PATHS = ("fast_hit", "fast_fallback")
AXES = ("cny", "llm_tokens", "ms")
REQUEST_KEYS = {"cny": "request_cny", "llm_tokens": "llm_tokens", "ms": "ms"}
"""每个口径上一条用例单次成本（请求账）的字段。"""


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def path_label(path: str, reason: str | None) -> str:
    return f"fast_fallback({reason})" if path == "fast_fallback" else path


def case_rows(
    results: Sequence[CaseResult], pricing: Pricing, *, agent_model: str, forge_model: str
) -> list[Row]:
    """逐条明细：单次成本、学习成本、估算费用（元），以及到这一条为止两本账各自和合计的累计。"""
    rows: list[Row] = []
    totals = dict.fromkeys(AXES, 0.0)
    request_totals = dict.fromkeys(AXES, 0.0)
    learning_totals = dict.fromkeys(AXES, 0.0)
    for result in sorted(results, key=lambda r: r.index):
        cost = result.cost
        tokens = cost.llm_tokens
        request_cny = pricing.cost(agent_model, cost)
        forge: Row | None = None
        forge_cny = 0.0
        forge_tokens = forge_ms = 0
        if result.forge is not None:
            learned = result.forge.cost
            forge_cny = pricing.cost(forge_model, learned).total
            forge_tokens = learned.llm_tokens.input_tokens + learned.llm_tokens.output_tokens
            forge_ms = learned.total_ms
            forge = {
                "operation": result.forge.operation,
                "outcome": result.forge.outcome,
                "skill": result.forge.skill,
                "version": result.forge.version,
                "llm_tokens": forge_tokens,
                "jev_calls": learned.jev_calls,
                "jev_input_tokens": learned.jev_input_tokens,
                "jev_ms": learned.jev_ms,
                "ms": forge_ms,
                "cny": forge_cny,
            }
        llm_tokens = tokens.input_tokens + tokens.output_tokens
        row: Row = {
            "index": result.index,
            "case_id": result.case_id,
            "scenario": result.scenario,
            "kind": result.kind,
            "request": result.request,
            "path": result.path,
            "path_label": path_label(result.path, result.fallback_reason),
            "fallback_reason": result.fallback_reason,
            "fallback_detail": result.fallback_detail,
            "skill": result.skill,
            "skill_version": result.skill_version,
            "verdict": result.verdict,
            "reasons": list(result.reasons),
            "error": result.error,
            "env_changes_before": list(result.env_changes_before),
            "llm_calls": cost.llm_calls,
            "llm_input_tokens": tokens.input_tokens,
            "llm_cached_tokens": tokens.cached_tokens,
            "llm_output_tokens": tokens.output_tokens,
            "llm_tokens": llm_tokens,
            "jev_calls": cost.jev_calls,
            "jev_input_tokens": cost.jev_input_tokens,
            "jev_ms": cost.jev_ms,
            "ms": cost.total_ms,
            "clarifications": cost.clarifications,
            "superfluous_heuristic": cost.superfluous_clarifications,
            "request_llm_cny": request_cny.llm,
            "request_jev_cny": request_cny.jev,
            "request_cny": request_cny.total,
            "forge": forge,
            "total_cny": request_cny.total + forge_cny,
            "total_llm_tokens": llm_tokens + forge_tokens,
            "total_ms": cost.total_ms + forge_ms,
        }
        totals["cny"] += row["total_cny"]
        totals["llm_tokens"] += row["total_llm_tokens"]
        totals["ms"] += row["total_ms"]
        for axis in AXES:
            request_totals[axis] += row[REQUEST_KEYS[axis]]
        learning_totals["cny"] += forge_cny
        learning_totals["llm_tokens"] += forge_tokens
        learning_totals["ms"] += forge_ms
        row["cumulative"] = dict(totals)
        row["cumulative_request"] = dict(request_totals)
        row["cumulative_learning"] = dict(learning_totals)
        rows.append(row)
    return rows


def summarize(rows: Sequence[Row], eval_set: EvalSet) -> Row:
    first_of_scenario = {
        min(case.index for case in eval_set.cases if case.scenario == sid)
        for sid in {case.scenario for case in eval_set.cases}
    }

    def count(predicate: Callable[[Row], bool]) -> int:
        return sum(1 for row in rows if predicate(row))

    hit = lambda row: row["path"] == "fast_hit"  # noqa: E731
    same_kind = [row for row in rows if row["kind"] in SAME_KIND]
    warm = [row for row in same_kind if row["index"] not in first_of_scenario]
    checked = [row for row in rows if row["verdict"] is not None]
    passed = sum(1 for row in checked if row["verdict"] == "pass")
    fast_hits = [row for row in rows if hit(row)]
    mismatches = [
        row["index"]
        for row in fast_hits
        if row["verdict"] == "fail" or row["kind"] in SHOULD_NOT_HIT
    ]
    judged = count(lambda row: row["path"] in FAST_PATHS)
    fallbacks = count(lambda row: row["path"] == "fast_fallback")
    traps = [row for row in rows if row["kind"] == "trap"]
    preconditions = [row for row in rows if row["kind"] == "precondition_unmet"]
    missing = [row for row in rows if row["kind"] == "missing_param"]
    by_path: dict[str, Row] = {}
    for label in sorted({row["path_label"] for row in rows}):
        group = [row for row in rows if row["path_label"] == label]
        by_path[label] = {
            "count": len(group),
            "median_ms": _median([row["ms"] for row in group]),
            "median_llm_tokens": _median([row["llm_tokens"] for row in group]),
            "mean_cny": statistics.fmean(row["request_cny"] for row in group),
        }
    forge_rows = [row["forge"] for row in rows if row["forge"] is not None]
    return {
        "cases": len(rows),
        "checked": len(checked),
        "passed": passed,
        "success_rate": _ratio(passed, len(checked)),
        "same_kind": len(same_kind),
        "same_kind_hits": sum(1 for row in same_kind if hit(row)),
        "hit_rate": _ratio(sum(1 for row in same_kind if hit(row)), len(same_kind)),
        "same_kind_after_cold_start": len(warm),
        "hit_rate_after_cold_start": _ratio(sum(1 for row in warm if hit(row)), len(warm)),
        "fast_hits": len(fast_hits),
        "mismatches": len(mismatches),
        "mismatch_cases": mismatches,
        "mismatch_rate": _ratio(len(mismatches), len(fast_hits)),
        "judged": judged,
        "fallbacks": fallbacks,
        "fallback_rate": _ratio(fallbacks, judged),
        "fallback_reasons": dict(
            Counter(row["fallback_reason"] for row in rows if row["path"] == "fast_fallback")
        ),
        "traps": len(traps),
        "traps_judged": sum(1 for row in traps if row["path"] in FAST_PATHS),
        "traps_rejected": sum(1 for row in traps if not hit(row)),
        "trap_rejection_rate": _ratio(sum(1 for row in traps if not hit(row)), len(traps)),
        "preconditions": len(preconditions),
        "preconditions_rejected": sum(1 for row in preconditions if not hit(row)),
        "precondition_rejection_rate": _ratio(
            sum(1 for row in preconditions if not hit(row)), len(preconditions)
        ),
        "clarifications": sum(row["clarifications"] for row in rows),
        "superfluous_clarifications": sum(
            row["clarifications"] for row in rows if row["kind"] != "missing_param"
        ),
        "superfluous_heuristic": sum(row["superfluous_heuristic"] for row in rows),
        "missing_param_paths": dict(Counter(row["path_label"] for row in missing)),
        "missing_param_asked": sum(1 for row in missing if row["clarifications"] > 0),
        "errors": count(lambda row: row["error"] is not None),
        "per_request": {
            "mean_llm_tokens": statistics.fmean(row["llm_tokens"] for row in rows)
            if rows
            else None,
            "mean_ms": statistics.fmean(row["ms"] for row in rows) if rows else None,
            "mean_cny": statistics.fmean(row["request_cny"] for row in rows) if rows else None,
            "by_path": by_path,
        },
        "total": {
            "llm_input_tokens": sum(row["llm_input_tokens"] for row in rows),
            "llm_cached_tokens": sum(row["llm_cached_tokens"] for row in rows),
            "llm_output_tokens": sum(row["llm_output_tokens"] for row in rows),
            "request_llm_tokens": sum(row["llm_tokens"] for row in rows),
            "forge_llm_tokens": sum(forge["llm_tokens"] for forge in forge_rows),
            "llm_tokens": sum(row["total_llm_tokens"] for row in rows),
            # Jev 计量分两组：`request_*` 是请求内（快通道和慢通道的决策调用），`forge_*` 是
            # 技能工坊的 D5/D6；不带前缀的是两者合计，与大模型 token、耗时的口径一致。
            "request_jev_calls": sum(row["jev_calls"] for row in rows),
            "forge_jev_calls": sum(forge["jev_calls"] for forge in forge_rows),
            "jev_calls": sum(row["jev_calls"] for row in rows)
            + sum(forge["jev_calls"] for forge in forge_rows),
            "request_jev_input_tokens": sum(row["jev_input_tokens"] for row in rows),
            "forge_jev_input_tokens": sum(forge["jev_input_tokens"] for forge in forge_rows),
            "jev_input_tokens": sum(row["jev_input_tokens"] for row in rows)
            + sum(forge["jev_input_tokens"] for forge in forge_rows),
            "request_jev_ms": sum(row["jev_ms"] for row in rows),
            "forge_jev_ms": sum(forge["jev_ms"] for forge in forge_rows),
            "jev_ms": sum(row["jev_ms"] for row in rows)
            + sum(forge["jev_ms"] for forge in forge_rows),
            "request_ms": sum(row["ms"] for row in rows),
            "forge_ms": sum(forge["ms"] for forge in forge_rows),
            "ms": sum(row["total_ms"] for row in rows),
            "request_llm_cny": sum(row["request_llm_cny"] for row in rows),
            "request_jev_cny": sum(row["request_jev_cny"] for row in rows),
            "request_cny": sum(row["request_cny"] for row in rows),
            "forge_cny": sum(forge["cny"] for forge in forge_rows),
            "cny": sum(row["total_cny"] for row in rows),
            "forge_runs": len(forge_rows),
            "forge_outcomes": dict(Counter(forge["outcome"] for forge in forge_rows)),
        },
    }


def compare(fast: Sequence[Row], baseline: Sequence[Row]) -> Row:
    """同一遍的 HabitAgent 与原有 Agent Loop：累计曲线（合计与两本账）、学习投入回收点、命中
    请求与慢通道的比值。"""
    base_by_index = {row["index"]: row for row in baseline}
    paired = [row for row in fast if row["index"] in base_by_index]
    curve = [
        {
            "index": row["index"],
            "fast": row["cumulative"],
            "baseline": base_by_index[row["index"]]["cumulative"],
            "fast_request": row["cumulative_request"],
            "baseline_request": base_by_index[row["index"]]["cumulative_request"],
            "fast_learning": row["cumulative_learning"],
        }
        for row in paired
    ]
    hits = [row for row in paired if row["path"] == "fast_hit"]
    base_hits = [base_by_index[row["index"]] for row in hits]
    recovery = {axis: _recovery(curve, hits, base_hits, axis) for axis in AXES}

    def median_ratio(key: Callable[[Row], float]) -> float | None:
        fast_median = _median([key(row) for row in hits])
        base_median = _median([key(row) for row in base_hits])
        if fast_median is None or not base_median:
            return None
        return fast_median / base_median

    return {
        "paired_cases": len(paired),
        "curve": curve,
        "break_even": {axis: point["index"] for axis, point in recovery.items()},
        "stays_below": {axis: point["stays"] for axis, point in recovery.items()},
        "recovery": recovery,
        "hit_cases": [row["index"] for row in hits],
        "hit_latency_ratio": median_ratio(lambda row: row["ms"]),
        "hit_token_ratio": median_ratio(lambda row: row["llm_tokens"]),
        "hit_token_ratio_with_jev": median_ratio(
            lambda row: row["llm_tokens"] + row["jev_input_tokens"]
        ),
    }


def _recovery(
    curve: Sequence[Row], hits: Sequence[Row], base_hits: Sequence[Row], axis: str
) -> Row:
    """一个口径上的学习投入回收点：请求账累计节省首次超过累计学习投入的序号，以及推算。

    原有 Agent Loop 不学习，所以"节省 > 学习"与"HabitAgent 合计 < 原有 Agent Loop 合计"等价。"""
    savings = [p["baseline_request"][axis] - p["fast_request"][axis] for p in curve]
    learning = [p["fast_learning"][axis] for p in curve]
    recovered = [s > spent for s, spent in zip(savings, learning, strict=True)]
    first = next((i for i, flag in enumerate(recovered) if flag), None)
    key = REQUEST_KEYS[axis]
    per_hit = [base[key] - row[key] for row, base in zip(hits, base_hits, strict=True)]
    mean_hit_saving = statistics.fmean(per_hit) if per_hit else None
    gap = learning[-1] - savings[-1] if curve else None
    hits_to_recover: int | None = None
    if gap is not None and gap >= 0 and mean_hit_saving is not None and mean_hit_saving > 0:
        hits_to_recover = max(1, math.ceil(gap / mean_hit_saving))
    return {
        "index": curve[first]["index"] if first is not None else None,
        "stays": all(recovered[first:]) if first is not None else None,
        "at": curve[-1]["index"] if curve else None,
        "learning": learning[-1] if curve else 0,
        "savings": savings[-1] if curve else 0,
        "mean_hit_saving": mean_hit_saving,
        "hits_to_recover": hits_to_recover,
    }


def target_rows(fast: Row, baseline: Row | None, comparison: Row | None) -> list[Row]:
    rows: list[Row] = []
    for key, title, op, goal in TARGETS:
        if key == "success_rate":
            actual = fast["success_rate"]
            base = baseline["success_rate"] if baseline is not None else None
            met = None if actual is None or base is None else actual >= base
            rows.append(
                {
                    "metric": key,
                    "title": title,
                    "target": "≥ 基线",
                    "actual": actual,
                    "baseline": base,
                    "met": met,
                }
            )
            continue
        source = comparison if key in ("hit_latency_ratio", "hit_token_ratio") else fast
        actual = source.get(key) if source is not None else None
        assert goal is not None
        met = None if actual is None else (actual >= goal if op == ">=" else actual <= goal)
        sign = "≥" if op == ">=" else "≤"
        rows.append(
            {
                "metric": key,
                "title": title,
                "target": f"{sign} {goal:.0%}",
                "actual": actual,
                "met": met,
            }
        )
    return rows


def build_report(run: EvalRun, pricing: Pricing = DEFAULT_PRICING) -> Row:
    lanes: list[Row] = []
    by_key: dict[tuple[str, int], Row] = {}
    for lane_run in run.runs:
        rows = case_rows(
            lane_run.results, pricing, agent_model=run.agent_model, forge_model=run.forge_model
        )
        entry = {
            "lane": lane_run.lane,
            "repeat": lane_run.repeat,
            "summary": summarize(rows, run.eval_set),
            "cases": rows,
        }
        lanes.append(entry)
        by_key[(lane_run.lane, lane_run.repeat)] = entry
    repeats: list[Row] = []
    for k in range(1, run.repeat + 1):
        fast = by_key.get(("fast", k))
        base = by_key.get(("baseline", k))
        comparison = compare(fast["cases"], base["cases"]) if fast and base else None
        repeats.append(
            {
                "repeat": k,
                "comparison": comparison,
                "targets": target_rows(
                    fast["summary"], base["summary"] if base else None, comparison
                )
                if fast
                else [],
            }
        )
    return {
        "format": REPORT_FORMAT,
        "definitions": METRIC_DEFINITIONS,
        "eval_set": run.eval_set.header.to_dict()
        | {"env_changes": [step.to_dict() for step in run.eval_set.env_changes]},
        "models": {"agent": run.agent_model, "forge": run.forge_model},
        "pricing": pricing.to_dict(),
        "lanes": lanes,
        "repeats": repeats,
    }


def write_report(
    run: EvalRun, out_dir: Path, pricing: Pricing = DEFAULT_PRICING
) -> tuple[Path, Path]:
    report = build_report(run, pricing)
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


# ---------------------------------------------------------------- Markdown


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _num(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}"


def _cny(value: float | None) -> str:
    return format_cny(value)


def _duration(ms: float | None) -> str:
    if ms is None:
        return "—"
    if abs(ms) >= 60_000:
        return f"{ms / 60_000:.1f} 分钟"
    return f"{ms / 1000:.1f} 秒"


AXIS_TITLES = {"cny": "估算费用", "llm_tokens": "大模型 token", "ms": "耗时"}


def _axis(axis: str, value: float | None) -> str:
    if axis == "cny":
        return _cny(value)
    if axis == "ms":
        return _duration(value)
    return _num(value)


def _met(value: bool | None) -> str:
    return {True: "达标", False: "未达标", None: "—"}[value]


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        return (
            "| "
            + " | ".join(str(cell).replace("|", "\\|").replace("\n", " ") for cell in cells)
            + " |"
        )

    return [line(header), line(["---"] * len(header)), *(line(row) for row in rows)]


def _account_rows(title: str, prefix: str) -> list[tuple[str, Callable[[Row], str]]]:
    """一本账（`request` 请求账 / `forge` 学习账）在汇总表里的几行。"""

    def field(name: str, render: Callable[[Any], str]) -> Callable[[Row], str]:
        return lambda s: render(s["total"][f"{prefix}_{name}"])

    return [
        (f"{title}：大模型 token", field("llm_tokens", _num)),
        (f"{title}：Jev 调用", field("jev_calls", _num)),
        (f"{title}：Jev 输入 token", field("jev_input_tokens", _num)),
        (f"{title}：耗时 ms", field("ms", _num)),
        (f"{title}：估算费用（元）", field("cny", _cny)),
    ]


def _recovered(point: Mapping[str, Any]) -> str:
    if point["index"] is None:
        return "未收回"
    return f"第 {point['index']} 条" + ("" if point["stays"] else "（之后又跌回）")


def _projection(point: Mapping[str, Any]) -> str:
    if point["hits_to_recover"] is not None:
        return f"约 {point['hits_to_recover']} 条（推算）"
    if point["savings"] > point["learning"]:
        return "已收回"
    return "推算不出（命中没有节省）"


def _lane_title(entry: Mapping[str, Any]) -> str:
    return f"{LANE_TITLES[entry['lane']]} r{entry['repeat']}"


def render_markdown(report: Mapping[str, Any]) -> str:
    header = report["eval_set"]
    lanes = report["lanes"]
    out: list[str] = [f"# 评测报告：{header['name']}", ""]

    out += ["## 指标定义", ""]
    out += [f"- **{key}**：{text}" for key, text in report["definitions"].items()]
    out.append("")

    out += ["## 评测集", ""]
    mix = "、".join(f"{sid} {n}" for sid, n in header["mix"].items())
    kinds = "、".join(f"{kind} {n}" for kind, n in header["kinds"].items())
    changes = "；".join(
        f"第 {step['before']} 条之前 {step['scenario']}:{step['change_id']}（{step['title']}）"
        for step in header["env_changes"]
    )
    out += [
        f"- 条数：{header['total']}（种子 {header['seed']}，今天 = {header['today']}）",
        f"- 场景：{mix}（配置：{header['requested_mix']}）",
        f"- 用例类型：{kinds}；每个场景前 {header['leading_normals']} 条为普通变体",
        f"- 措辞改写模型：{header['rewrite_model'] or '未改写'}",
        f"- 环境变化：{changes or '无'}",
        f"- 两组：{LANE_FULL_TITLES['fast']}（表中简称 {LANE_TITLES['fast']}）对比"
        f" {LANE_FULL_TITLES['baseline']}（表中简称 {LANE_TITLES['baseline']}）",
        f"- 模型：慢通道 {report['models']['agent']}，技能工坊 {report['models']['forge']}",
        f"- 单价：{report['pricing']['source']}",
    ]
    out += [f"- 说明：{note}" for note in header["notes"]]
    out.append("")

    out += ["## 与设计目标对照（DESIGN 2.3）", ""]
    for repeat in report["repeats"]:
        if not repeat["targets"]:
            continue
        rows = []
        for target in repeat["targets"]:
            actual = _pct(target["actual"])
            if target["metric"] == "success_rate":
                actual += f"（基线 {_pct(target['baseline'])}）"
            rows.append([target["title"], target["target"], actual, _met(target["met"])])
        out += [f"### 第 {repeat['repeat']} 遍", ""]
        out += _table(["指标", "目标", "实际", "结论"], rows)
        out.append("")

    out += ["## 汇总", ""]
    summaries = [(entry, entry["summary"]) for entry in lanes]
    metric_rows: list[tuple[str, Callable[[Row], str]]] = [
        ("用例数", lambda s: str(s["cases"])),
        ("判卷数 / 通过", lambda s: f"{s['checked']} / {s['passed']}"),
        ("成功率", lambda s: _pct(s["success_rate"])),
        ("命中率", lambda s: f"{_pct(s['hit_rate'])}（{s['same_kind_hits']}/{s['same_kind']}）"),
        (
            "冷启动后命中率",
            lambda s: (
                f"{_pct(s['hit_rate_after_cold_start'])}（分母 {s['same_kind_after_cold_start']}）"
            ),
        ),
        ("快通道执行数（fast_hit）", lambda s: str(s["fast_hits"])),
        (
            "误匹配率",
            lambda s: f"{_pct(s['mismatch_rate'])}（{s['mismatches']} 条：{s['mismatch_cases']}）",
        ),
        ("回退率", lambda s: f"{_pct(s['fallback_rate'])}（{s['fallbacks']}/{s['judged']}）"),
        (
            "陷阱拒绝率",
            lambda s: (
                f"{_pct(s['trap_rejection_rate'])}（{s['traps_rejected']}/{s['traps']}，"
                f"进入快通道判断 {s['traps_judged']}）"
            ),
        ),
        (
            "前置不满足拦截率",
            lambda s: (
                f"{_pct(s['precondition_rejection_rate'])}"
                f"（{s['preconditions_rejected']}/{s['preconditions']}）"
            ),
        ),
        ("反问次数", lambda s: str(s["clarifications"])),
        (
            "多余反问（启发式）",
            lambda s: f"{s['superfluous_clarifications']}（{s['superfluous_heuristic']}）",
        ),
        ("大模型调用失败", lambda s: str(s["errors"])),
        ("单次成本：平均大模型 token", lambda s: _num(s["per_request"]["mean_llm_tokens"])),
        ("单次成本：平均耗时 ms", lambda s: _num(s["per_request"]["mean_ms"])),
        ("单次成本：平均费用（元）", lambda s: _cny(s["per_request"]["mean_cny"])),
        *_account_rows("请求账", "request"),
        *_account_rows("学习账", "forge"),
        ("技能工坊", lambda s: f"{s['total']['forge_runs']} 次 {s['total']['forge_outcomes']}"),
    ]
    out += _table(
        ["指标", *(_lane_title(entry) for entry, _ in summaries)],
        [[name, *(render(summary) for _, summary in summaries)] for name, render in metric_rows],
    )
    out.append("")

    comparisons = [repeat for repeat in report["repeats"] if repeat["comparison"]]
    if comparisons:
        out += ["## 学习投入回收点", ""]
        out += [
            "学习是 Harness 的一次性投入，单独记账。回收点 = 请求账上的累计节省（"
            f"{LANE_TITLES['baseline']} − {LANE_TITLES['fast']}）首次超过累计学习投入的用例序号；"
            "未收回时按目前命中用例平均每条的节省推算还要多少条命中（推算，不计以后的回退和学习）。",
            "",
        ]
        rows = []
        for repeat in comparisons:
            recovery = repeat["comparison"].get("recovery") or {}
            for axis in AXES:
                point = recovery.get(axis)
                if point is None:
                    continue
                rows.append(
                    [
                        f"r{repeat['repeat']}",
                        AXIS_TITLES[axis],
                        _axis(axis, point["learning"]),
                        f"{_axis(axis, point['savings'])}（到第 {point['at']} 条）",
                        _recovered(point),
                        _axis(axis, point["mean_hit_saving"]),
                        _projection(point),
                    ]
                )
        out += _table(
            [
                "遍",
                "口径",
                "学习投入",
                "请求账累计节省",
                "回收点",
                "平均每条命中节省",
                "推算还需命中",
            ],
            rows,
        )
        out.append("")
        out += ["## 命中比值", ""]
        out += _table(
            ["遍", "命中耗时比", "命中 token 比", "命中 token 比（含 Jev）"],
            [
                [
                    f"r{repeat['repeat']}",
                    _pct(repeat["comparison"]["hit_latency_ratio"]),
                    _pct(repeat["comparison"]["hit_token_ratio"]),
                    _pct(repeat["comparison"]["hit_token_ratio_with_jev"]),
                ]
                for repeat in comparisons
            ],
        )
        out.append("")

    out += ["## 回退原因与缺参数用例", ""]
    out += _table(
        ["组", "回退原因", "缺参数用例路径", "缺参数用例中发生反问"],
        [
            [
                _lane_title(entry),
                json.dumps(summary["fallback_reasons"], ensure_ascii=False) or "{}",
                json.dumps(summary["missing_param_paths"], ensure_ascii=False),
                str(summary["missing_param_asked"]),
            ]
            for entry, summary in summaries
        ],
    )
    out.append("")

    out += ["## 单次成本（按路径）", ""]
    rows = []
    for entry, summary in summaries:
        for label, stats in summary["per_request"]["by_path"].items():
            rows.append(
                [
                    _lane_title(entry),
                    label,
                    str(stats["count"]),
                    _num(stats["median_llm_tokens"]),
                    _num(stats["median_ms"]),
                    _cny(stats["mean_cny"]),
                ]
            )
    out += _table(["组", "路径", "条数", "中位大模型 token", "中位耗时 ms", "平均费用（元）"], rows)
    out.append("")

    out += ["## 逐条明细", ""]
    for entry in lanes:
        out += [f"### {_lane_title(entry)}", ""]
        rows = []
        for row in entry["cases"]:
            forge = row["forge"]
            learned = (
                f"{forge['operation']}:{forge['outcome']} {_num(forge['llm_tokens'])} tok "
                f"{_num(forge['ms'])} ms"
                if forge
                else ""
            )
            env = (
                f"［环境变化 {', '.join(row['env_changes_before'])}］"
                if row["env_changes_before"]
                else ""
            )
            skill = f"{row['skill']} v{row['skill_version']}" if row["skill"] else ""
            verdict = row["verdict"] or "未判卷"
            if row["reasons"]:
                verdict += "：" + "；".join(row["reasons"])[:80]
            rows.append(
                [
                    str(row["index"]),
                    row["scenario"],
                    row["kind"],
                    row["path_label"],
                    skill,
                    verdict,
                    _num(row["llm_tokens"]),
                    _num(row["jev_input_tokens"]),
                    _num(row["ms"]),
                    str(row["clarifications"]),
                    learned,
                    _cny(row["cumulative_request"]["cny"]),
                    _cny(row["cumulative_learning"]["cny"]),
                    env + row["request"],
                ]
            )
        out += _table(
            [
                "#",
                "场景",
                "类型",
                "路径",
                "技能",
                "检查",
                "大模型 token",
                "Jev token",
                "耗时 ms",
                "反问",
                "学习",
                "累计请求账（元）",
                "累计学习账（元）",
                "请求",
            ],
            rows,
        )
        out.append("")
    return "\n".join(out)
