"""评测报告：逐条明细、汇总指标、单次成本、总账、回本点，并与 DESIGN 2.3 的目标对照。

输出两份文件：`report.json`（机器可读，逐条明细带累计成本，回合 6 的累计曲线直接用）和
`report.md`（给人看，头部写明每个指标的定义和分母）。指标定义集中在 `METRIC_DEFINITIONS`，
两份文件都会带上，阈值校准（18）时以它为准。
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.evals.eval_set import EvalSet
from habit_agent.evals.runner import LANE_TITLES, CaseResult, EvalRun
from habit_agent.pricing import DEFAULT_PRICING, Pricing, format_cny

Row = dict[str, Any]

METRIC_DEFINITIONS: dict[str, str] = {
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
    "total_cost": (
        "总账 = 一组运行的全部消耗：各条单次成本之和 + 技能工坊（D5/D6 的 Jev 调用、forge 模型、"
        "重放与回归验证的耗时）。估算费用（元）按单价表：单次成本里的大模型 token 按慢通道模型"
        "计价，技能工坊按 forge 模型计价，Jev 按输入 token 计价（与演示界面同一个计价函数）。"
        "Jev 的调用次数、输入 token 和耗时"
        "各给三个数：`request_*` 只算请求内（快通道和慢通道的决策调用），`forge_*` 只算技能工坊"
        "的 D5/D6，不带前缀的是两者合计（与大模型 token、耗时的口径一致）。"
    ),
    "break_even": (
        "回本点 = 快通道组累计总账首次低于基线组累计总账时的用例序号（同一遍内按序号配对）。"
        "分别按估算费用（元）、大模型 token（输入 + 输出，含技能工坊）、耗时（含学习耗时）计算，"
        "并标出之后是否一直低于基线。"
    ),
    "hit_latency_ratio": (
        "命中耗时比 = 快通道组 fast_hit 用例端到端耗时的中位数 / 基线组同一批用例耗时的中位数。"
    ),
    "hit_token_ratio": (
        "命中 token 比 = 快通道组 fast_hit 用例大模型 token（输入 + 输出）的中位数 / 基线组同一批"
        "用例的中位数；另列含 Jev 输入 token 的口径。"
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


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def path_label(path: str, reason: str | None) -> str:
    return f"fast_fallback({reason})" if path == "fast_fallback" else path


def case_rows(
    results: Sequence[CaseResult], pricing: Pricing, *, agent_model: str, forge_model: str
) -> list[Row]:
    """逐条明细：单次成本、学习成本、估算费用（元），以及到这一条为止的累计总账。"""
    rows: list[Row] = []
    totals = dict.fromkeys(AXES, 0.0)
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
        row["cumulative"] = dict(totals)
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
    """同一遍的快通道组与基线组：累计曲线、回本点、命中请求与慢通道的比值。"""
    base_by_index = {row["index"]: row for row in baseline}
    paired = [row for row in fast if row["index"] in base_by_index]
    curve = [
        {
            "index": row["index"],
            "fast": row["cumulative"],
            "baseline": base_by_index[row["index"]]["cumulative"],
        }
        for row in paired
    ]
    break_even: dict[str, int | None] = {}
    stays_below: dict[str, bool | None] = {}
    for axis in AXES:
        below = [point["fast"][axis] < point["baseline"][axis] for point in curve]
        first = next((i for i, flag in enumerate(below) if flag), None)
        break_even[axis] = curve[first]["index"] if first is not None else None
        stays_below[axis] = all(below[first:]) if first is not None else None
    hits = [row for row in paired if row["path"] == "fast_hit"]
    base_hits = [base_by_index[row["index"]] for row in hits]

    def median_ratio(key: Callable[[Row], float]) -> float | None:
        fast_median = _median([key(row) for row in hits])
        base_median = _median([key(row) for row in base_hits])
        if fast_median is None or not base_median:
            return None
        return fast_median / base_median

    return {
        "paired_cases": len(paired),
        "curve": curve,
        "break_even": break_even,
        "stays_below": stays_below,
        "hit_cases": [row["index"] for row in hits],
        "hit_latency_ratio": median_ratio(lambda row: row["ms"]),
        "hit_token_ratio": median_ratio(lambda row: row["llm_tokens"]),
        "hit_token_ratio_with_jev": median_ratio(
            lambda row: row["llm_tokens"] + row["jev_input_tokens"]
        ),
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
        (
            "总账：大模型 token（其中学习）",
            lambda s: f"{_num(s['total']['llm_tokens'])}（{_num(s['total']['forge_llm_tokens'])}）",
        ),
        (
            "总账：Jev 调用（其中学习）",
            lambda s: f"{_num(s['total']['jev_calls'])}（{_num(s['total']['forge_jev_calls'])}）",
        ),
        (
            "总账：Jev 输入 token（其中学习）",
            lambda s: (
                f"{_num(s['total']['jev_input_tokens'])}"
                f"（{_num(s['total']['forge_jev_input_tokens'])}）"
            ),
        ),
        (
            "总账：耗时 ms（其中学习）",
            lambda s: f"{_num(s['total']['ms'])}（{_num(s['total']['forge_ms'])}）",
        ),
        (
            "总账：估算费用（元，其中学习）",
            lambda s: f"{_cny(s['total']['cny'])}（{_cny(s['total']['forge_cny'])}）",
        ),
        ("技能工坊", lambda s: f"{s['total']['forge_runs']} 次 {s['total']['forge_outcomes']}"),
    ]
    out += _table(
        ["指标", *(_lane_title(entry) for entry, _ in summaries)],
        [[name, *(render(summary) for _, summary in summaries)] for name, render in metric_rows],
    )
    out.append("")

    comparisons = [repeat for repeat in report["repeats"] if repeat["comparison"]]
    if comparisons:
        out += ["## 回本点与命中比值", ""]
        rows = []
        for repeat in comparisons:
            comparison = repeat["comparison"]
            point = comparison["break_even"]
            stays = comparison["stays_below"]

            def be(
                axis: str, point: Mapping[str, Any] = point, stays: Mapping[str, Any] = stays
            ) -> str:
                if point[axis] is None:
                    return "未回本"
                return f"第 {point[axis]} 条" + ("" if stays[axis] else "（之后又高于基线）")

            rows.append(
                [
                    f"r{repeat['repeat']}",
                    be("cny"),
                    be("llm_tokens"),
                    be("ms"),
                    _pct(comparison["hit_latency_ratio"]),
                    _pct(comparison["hit_token_ratio"]),
                    _pct(comparison["hit_token_ratio_with_jev"]),
                ]
            )
        out += _table(
            [
                "遍",
                "回本点（费用）",
                "回本点（token）",
                "回本点（耗时）",
                "命中耗时比",
                "命中 token 比",
                "命中 token 比（含 Jev）",
            ],
            rows,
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
                    _cny(row["cumulative"]["cny"]),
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
                "累计费用（元）",
                "请求",
            ],
            rows,
        )
        out.append("")
    return "\n".join(out)
