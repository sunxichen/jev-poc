"""评测 seam：评测运行与报告（DESIGN 16）。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间（`FakeClock`）；
HabitAgent、技能库、技能工坊、执行器、S1 场景、检查器、账本、评测运行与报告都用真实实现。
两组共用同一个 Fake：快通道组先跑完，基线组再跑，所以脚本按"快通道组 → 基线组"拼接。

手算口径（Fake 的固定值）：慢通道每步 1000 输入 / 50 输出 token、100 ms，冷启动 6 步；
技能工坊每次 6000 / 1800 token、20000 ms；Jev 每次 300 输入 token、250 ms。单价用测试
自己的表：两个模型都是输入 100、输出 200（元 / 百万 token），Jev 输入 5 美元按汇率 2 换成 10 元。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from habit_agent.agent import HabitAgent
from habit_agent.cli import main
from habit_agent.decision import DecisionPoints
from habit_agent.evals import (
    EnvChangeStep,
    EvalCase,
    EvalRun,
    EvalRunner,
    EvalSet,
    EvalSetHeader,
    ModelPrice,
    Pricing,
    build_report,
    render_markdown,
    write_report,
)
from habit_agent.evals import cli as eval_cli
from habit_agent.evals.report import REPORT_FORMAT
from habit_agent.scenarios import CaseKind
from habit_agent.scenarios.registry import REGISTERED
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.settings import AgentConfig
from tests.support.fake_decisions import DecisionStep, ScriptedDecisions, noul
from tests.support.fake_llm import FakeClock, ScriptedLLM, Step, answer
from tests.support.fast_path_steps import enums, match, no_match, verified
from tests.support.harness import FIXED_NOW
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import (
    S1_SKILL_NAME,
    forge_reply,
    renamed_script,
    s1_skill,
    upgrade_reply,
)
from tests.support.s3_scripts import s3_cold_start_script
from tests.support.s3_skills import S3_SKILL_NAME, s3_skill

SKILL = S1_SKILL_NAME
TODAY = FIXED_NOW.date().isoformat()
PRICING = Pricing(
    models={
        "deepseek-flash": ModelPrice(input_per_m=100, cached_input_per_m=10, output_per_m=200),
        "deepseek-v4-pro": ModelPrice(input_per_m=100, cached_input_per_m=10, output_per_m=200),
    },
    jev_input_usd_per_m=5,
    usd_cny_rate=2,
    source="测试单价",
)


def params(dept: str, month: str, metric: str, output_format: str) -> dict[str, Any]:
    return {"dept": dept, "month": month, "metric": metric, "output_format": output_format}


A = params("华东", "2026-09", "销售额", "表格")
B = params("华南", "2026-08", "订单数", "图表")
TRAP_HIT = params("华东", "2026-09", "销售额", "表格")
C = params("华北", "2026-07", "客单价", "表格")
D = params("西南", "2026-06", "销售额", "图表")
E = params("华中", "2026-05", "订单数", "表格")
F = params("华东", "2026-04", "客单价", "图表")

CASES: list[tuple[CaseKind, str, dict[str, Any]]] = [
    ("normal", "统计华东区9月的销售额，做成表格", A),
    ("normal", "请把华南部门8月的订单数整理成图表", B),
    ("trap", "对比华东和华南9月的销售额，做成表格", {"trap": "compare"}),
    ("trap", "看看华东区9月销售额的走势，做成表格", {"trap": "trend"}),
    ("normal", "统计华北区7月的客单价，做成表格", C),
    ("normal", "请把西南部门6月的销售额整理成图表", D),
    ("normal", "统计华中区5月的订单数，做成表格", E),
    ("normal", "请把华东部门4月的客单价整理成图表", F),
]
RENAME_BEFORE = 5
"""第 5 条之前把 orders.amount 改名为 total_amount。"""


def eval_set(
    cases: Sequence[tuple[CaseKind, str, dict[str, Any]]] = CASES,
    env_changes: Sequence[EnvChangeStep] = (
        EnvChangeStep(RENAME_BEFORE, "s1", "rename_amount", "改名金额字段"),
    ),
    *,
    scenario: str = "s1",
) -> EvalSet:
    built = tuple(
        EvalCase(
            index=i,
            id=f"{scenario}-{i:03d}",
            scenario=scenario,
            kind=kind,
            request=text,
            template=text,
            truth=truth,
            checkable=kind in ("normal", "missing_param"),
        )
        for i, (kind, text, truth) in enumerate(cases, start=1)
    )
    kinds: dict[str, int] = {}
    for case in built:
        kinds[case.kind] = kinds.get(case.kind, 0) + 1
    header = EvalSetHeader(
        name="tiny",
        seed=0,
        today=TODAY,
        total=len(built),
        mix={scenario: len(built)},
        requested_mix={scenario: 1},
        kinds=kinds,
        kind_ratios={},
        leading_normals=2,
        rewrite_model=None,
    )
    return EvalSet(header=header, cases=built, env_changes=tuple(env_changes))


REFUSAL = "这个请求超出了单部门单月统计的范围，我只能分别给出各自的数值。"

FAST_LLM: list[Step] = [
    *s1_cold_start_script(A),  # 1 冷启动
    forge_reply(s1_skill(A)),  # 1 归纳出 v1
    answer(REFUSAL),  # 3 陷阱：D1 判都不匹配，慢通道一步回答
    *s1_cold_start_script(C, amount_column="total_amount"),  # 5 exec_error 后慢通道
    upgrade_reply(s1_skill(C, script=renamed_script())),  # 5 修复出 v2
]
FAST_DECISIONS: list[DecisionStep] = [
    {"D5": noul(0.9)},  # 1
    match(SKILL),  # 2
    enums(B),
    verified(),
    no_match(),  # 3
    match(SKILL),  # 4 陷阱被误匹配
    enums(TRAP_HIT),
    verified(),
    match(SKILL),  # 5 改名后 v1 执行出错
    enums(C),
    *(step for p in (D, E, F) for step in (match(SKILL), enums(p), verified())),  # 6-8
]
BASELINE_LLM: list[Step] = [
    *s1_cold_start_script(A),
    *s1_cold_start_script(B),
    answer(REFUSAL),
    answer(REFUSAL),
    *(step for p in (C, D, E, F) for step in s1_cold_start_script(p, amount_column="total_amount")),
]


def runner(llm: ScriptedLLM, decisions: ScriptedDecisions, clock: FakeClock) -> EvalRunner:
    return EvalRunner(
        llm=llm,
        decision_backend=decisions,
        scenario_factories=REGISTERED,
        config=AgentConfig(forge_max_retries=0),
        points=DecisionPoints.load(),
        clock=clock,
        now=lambda: FIXED_NOW,
    )


@pytest.fixture
def run(tmp_path: Path) -> tuple[EvalRun, ScriptedLLM, ScriptedDecisions]:
    clock = FakeClock()
    llm = ScriptedLLM([*FAST_LLM, *BASELINE_LLM], clock=clock)
    decisions = ScriptedDecisions(list(FAST_DECISIONS), clock=clock)
    result = runner(llm, decisions, clock).run(eval_set(), tmp_path / "out")
    assert llm.remaining == 0 and decisions.remaining == 0
    return result, llm, decisions


def lane_results(result: EvalRun, lane: str) -> list[Any]:
    found = result.lane_run(lane, 1)  # type: ignore[arg-type]
    assert found is not None
    return found.results


# ---------------------------------------------------------------- 评测运行


def test_both_lanes_start_from_an_empty_library_and_read_the_same_set(
    run: tuple[EvalRun, ScriptedLLM, ScriptedDecisions], tmp_path: Path
) -> None:
    result, llm, decisions = run
    out = tmp_path / "out"
    fast, baseline = lane_results(result, "fast"), lane_results(result, "baseline")

    texts = [text for _, text, _ in CASES]
    assert [r.request for r in fast] == [r.request for r in baseline] == texts
    # 快通道组：第 1 条时技能库为空，只能走慢通道，之后才进入快通道
    assert [(r.path, r.fallback_reason) for r in fast] == [
        ("slow", None),
        ("fast_hit", None),
        ("fast_fallback", "no_match"),
        ("fast_hit", None),
        ("fast_fallback", "exec_error"),
        ("fast_hit", None),
        ("fast_hit", None),
        ("fast_hit", None),
    ]
    assert [r.skill_version for r in fast] == [None, 1, None, 1, 1, 2, 2, 2]
    assert [(f.operation, f.outcome) for r in fast if (f := r.forge)] == [
        ("distill", "admitted"),
        ("repair", "upgraded"),
    ]
    # 基线组：快通道和技能工坊都关闭，全程慢通道，不调用 Jev，技能库一直是空的
    assert {r.path for r in baseline} == {"slow"}
    assert all(r.forge is None and r.cost.jev_calls == 0 for r in baseline)
    assert len(decisions.calls) == len(FAST_DECISIONS)
    assert not any((out / "baseline-r1" / "skills").glob("*/SKILL.md"))
    assert [p.name for p in (out / "fast-r1" / "skills").glob("*/SKILL.md")] == ["SKILL.md"]
    # 每组各自的场景数据：基线组前 4 条按原字段名 amount 查询也能通过，第 5 条起按新字段名
    verdicts = ["pass", "pass", None, None, "pass", "pass", "pass", "pass"]
    assert [r.verdict for r in baseline] == verdicts
    assert [r.env_changes_before for r in fast] == [r.env_changes_before for r in baseline]
    assert baseline[RENAME_BEFORE - 1].env_changes_before == ["s1:rename_amount"]
    # 陷阱不判卷：请求不带真实参数，慢通道也不会进技能工坊
    assert [r.verdict for r in fast] == verdicts
    # 每条结果写进各自的 cases.jsonl，读回来一致
    loaded = EvalRun.load(out)
    assert loaded.eval_set == eval_set()
    assert lane_results(loaded, "fast") == fast
    assert lane_results(loaded, "baseline") == baseline
    assert llm.requests[0].messages[-1].content == texts[0]


def test_repeat_runs_every_lane_again_from_scratch(tmp_path: Path) -> None:
    clock = FakeClock()
    one_pass: list[Step] = [*s1_cold_start_script(A), forge_reply(s1_skill(A))]
    llm = ScriptedLLM(one_pass * 2, clock=clock)
    decisions = ScriptedDecisions(
        [{"D5": noul(0.9)}, match(SKILL), enums(B), verified()] * 2, clock=clock
    )
    small = eval_set(CASES[:2], env_changes=())

    result = runner(llm, decisions, clock).run(small, tmp_path / "out", lanes=("fast",), repeat=2)

    assert [(r.lane, r.repeat) for r in result.runs] == [("fast", 1), ("fast", 2)]
    for lane_run in result.runs:
        assert [r.path for r in lane_run.results] == ["slow", "fast_hit"]
        assert lane_run.results[0].forge is not None
    assert llm.remaining == 0 and decisions.remaining == 0
    assert (tmp_path / "out" / "fast-r2" / "cases.jsonl").exists()


def test_runner_refuses_a_non_empty_output_dir(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.txt").write_text("x", encoding="utf-8")
    clock = FakeClock()
    with pytest.raises(FileExistsError):
        runner(ScriptedLLM([], clock=clock), ScriptedDecisions(clock=clock), clock).run(
            eval_set(), out
        )


# ---------------------------------------------------------------- 报告


def test_summary_metrics_match_hand_computed_values(
    run: tuple[EvalRun, ScriptedLLM, ScriptedDecisions],
) -> None:
    report = build_report(run[0], PRICING)
    fast, baseline = (entry["summary"] for entry in report["lanes"])

    # 同类请求 = 6 条普通变体；命中 #2 #6 #7 #8
    assert (fast["same_kind"], fast["same_kind_hits"]) == (6, 4)
    assert fast["hit_rate"] == pytest.approx(4 / 6)
    assert fast["hit_rate_after_cold_start"] == pytest.approx(4 / 5)
    # 快通道执行 5 条（#2 #4 #6 #7 #8），其中陷阱 #4 被执行 = 误匹配
    assert (fast["fast_hits"], fast["mismatches"], fast["mismatch_cases"]) == (5, 1, [4])
    assert fast["mismatch_rate"] == pytest.approx(1 / 5)
    assert (fast["fallbacks"], fast["judged"]) == (2, 7)
    assert fast["fallback_reasons"] == {"no_match": 1, "exec_error": 1}
    assert (fast["traps"], fast["traps_rejected"], fast["traps_judged"]) == (2, 1, 2)
    assert fast["trap_rejection_rate"] == pytest.approx(0.5)
    assert (fast["checked"], fast["passed"], fast["success_rate"]) == (6, 6, 1.0)
    assert (baseline["checked"], baseline["passed"], baseline["success_rate"]) == (6, 6, 1.0)
    assert baseline["hit_rate"] == 0.0 and baseline["mismatch_rate"] is None

    # 总账（快通道组）：
    #   单次：#1 6300 tok 600 ms；#2 #4 #6 #7 #8 各 3 次 Jev 900 tok 750 ms；
    #         #3 1 次 Jev + 1 步慢通道 1050 tok 350 ms；#5 2 次 Jev 600 tok + 6 步 6300 tok 1100 ms
    #   学习：#1 D5 300 Jev tok + 7800 tok 20250 ms；#5 修复 7800 tok 20000 ms
    total = fast["total"]
    assert (total["request_llm_tokens"], total["forge_llm_tokens"], total["llm_tokens"]) == (
        13650,
        15600,
        29250,
    )
    # Jev 分两组：请求内 = 5 条 × 3 次（各 900 tok）+ #3 的 1 次（300）+ #5 的 2 次（600）；
    # 工坊 = #1 的 D5 一次（300 tok）；不带前缀的是两者之和。
    assert (total["request_jev_calls"], total["request_jev_input_tokens"]) == (
        18,
        900 * 5 + 300 + 600,
    )
    assert (total["forge_jev_calls"], total["forge_jev_input_tokens"]) == (1, 300)
    assert (total["jev_calls"], total["jev_input_tokens"]) == (19, 900 * 5 + 300 + 600 + 300)
    assert (
        total["jev_calls"],
        total["jev_input_tokens"],
        total["jev_ms"],
    ) == (
        total["request_jev_calls"] + total["forge_jev_calls"],
        total["request_jev_input_tokens"] + total["forge_jev_input_tokens"],
        total["request_jev_ms"] + total["forge_jev_ms"],
    )
    assert (total["request_ms"], total["forge_ms"], total["ms"]) == (5800, 40250, 46050)
    # 金额：6 步慢通道 0.66；1 步 0.11；每次 Jev 0.003；每次学习 0.96
    assert total["request_cny"] == pytest.approx(0.66 + 0.11 + 0.666 + 0.003 + 0.009 * 5)
    assert total["forge_cny"] == pytest.approx(0.963 + 0.96)
    assert total["cny"] == pytest.approx(3.407)
    assert total["forge_outcomes"] == {"admitted": 1, "upgraded": 1}
    # 基线组：6 条 6 步慢通道 + 2 条 1 步
    assert baseline["total"]["llm_tokens"] == 6300 * 6 + 1050 * 2
    assert baseline["total"]["ms"] == 600 * 6 + 100 * 2
    assert baseline["total"]["cny"] == pytest.approx(0.66 * 6 + 0.11 * 2)


def test_break_even_and_hit_ratios_match_hand_computed_values(
    run: tuple[EvalRun, ScriptedLLM, ScriptedDecisions],
) -> None:
    report = build_report(run[0], PRICING)
    [repeat] = report["repeats"]
    comparison = repeat["comparison"]

    # 累计金额：快通道组 1.623 1.632 1.745 1.754 3.380 3.389 3.398 3.407
    #           基线组   0.66  1.32  1.43  1.54  2.20  2.86  3.52  4.18 → 第 7 条首次更低
    fast_cny = [point["fast"]["cny"] for point in comparison["curve"]]
    base_cny = [point["baseline"]["cny"] for point in comparison["curve"]]
    assert fast_cny == pytest.approx([1.623, 1.632, 1.745, 1.754, 3.380, 3.389, 3.398, 3.407])
    assert base_cny == pytest.approx([0.66, 1.32, 1.43, 1.54, 2.20, 2.86, 3.52, 4.18])
    # 累计 token：快 14100 14100 15150 15150 29250 …；基线 6300 12600 13650 14700 21000 27300
    # 33600 39900 → 第 7 条；耗时：学习的 40 秒在 8 条内追不回来
    assert comparison["break_even"] == {"cny": 7, "llm_tokens": 7, "ms": None}
    assert comparison["stays_below"] == {"cny": True, "llm_tokens": True, "ms": None}
    # 学习投入回收点按两本账算：请求账累计节省（基线 − 快通道）首次超过累计学习投入。
    # 请求账 token：快 6300 6300 7350 7350 13650 …；节省 0 6300 6300 7350 7350 13650 19950 26250；
    # 学习 7800（#1）→ 15600（#5 修复）→ 第 7 条 19950 > 15600
    fast_request = [point["fast_request"]["llm_tokens"] for point in comparison["curve"]]
    assert fast_request == [6300, 6300, 7350, 7350, 13650, 13650, 13650, 13650]
    learning = [point["fast_learning"]["llm_tokens"] for point in comparison["curve"]]
    assert learning == [7800] * 4 + [15600] * 4
    recovery = comparison["recovery"]
    assert {axis: recovery[axis]["index"] for axis in recovery} == comparison["break_even"]
    assert {axis: recovery[axis]["stays"] for axis in recovery} == comparison["stays_below"]
    # 与旧的回本点（含学习的累计首次低于基线）逐个口径相同
    for axis in ("cny", "llm_tokens", "ms"):
        below = [p["index"] for p in comparison["curve"] if p["fast"][axis] < p["baseline"][axis]]
        assert recovery[axis]["index"] == (below[0] if below else None)
    tokens = recovery["llm_tokens"]
    assert (tokens["learning"], tokens["savings"], tokens["at"]) == (15600, 26250, 8)
    # 命中 #2 #4 #6 #7 #8 每条节省 6300 1050 6300 6300 6300；已收回，不推算
    assert tokens["mean_hit_saving"] == pytest.approx(5250)
    assert tokens["hits_to_recover"] is None
    # 耗时：命中每条比基线慢（750 vs 600 / 100 ms），节省为负，推算不出
    ms = recovery["ms"]
    assert (ms["learning"], ms["savings"]) == (40250, 3800 - 5800)
    assert ms["mean_hit_saving"] == pytest.approx(-250)
    assert ms["hits_to_recover"] is None
    # 命中 #2 #4 #6 #7 #8：快通道各 750 ms、0 大模型 token、900 Jev token；
    # 基线同批用例耗时 600 100 600 600 600、token 6300 1050 6300 6300 6300
    assert comparison["hit_cases"] == [2, 4, 6, 7, 8]
    assert comparison["hit_latency_ratio"] == pytest.approx(750 / 600)
    assert comparison["hit_token_ratio"] == 0.0
    assert comparison["hit_token_ratio_with_jev"] == pytest.approx(900 / 6300)

    targets = {row["metric"]: row["met"] for row in repeat["targets"]}
    assert targets == {
        "hit_rate": True,
        "mismatch_rate": False,
        "success_rate": True,
        "hit_latency_ratio": False,
        "hit_token_ratio": True,
        "trap_rejection_rate": False,
    }


def test_report_files_carry_definitions_and_per_case_cumulative_data(
    run: tuple[EvalRun, ScriptedLLM, ScriptedDecisions], tmp_path: Path
) -> None:
    json_path, md_path = write_report(run[0], tmp_path / "out", PRICING)

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(build_report(run[0], PRICING), ensure_ascii=False))
    assert set(data["definitions"]) >= {
        "hit_rate",
        "mismatch_rate",
        "fallback_rate",
        "success_rate",
        "trap_rejection_rate",
        "clarifications",
        "superfluous_clarifications",
        "per_request_cost",
        "total_cost",
        "request_account",
        "learning_account",
        "break_even",
    }
    assert data["format"] == REPORT_FORMAT
    fast_cases = data["lanes"][0]["cases"]
    assert [row["cumulative"]["llm_tokens"] for row in fast_cases] == [
        14100,
        14100,
        15150,
        15150,
        29250,
        29250,
        29250,
        29250,
    ]
    assert fast_cases[4]["path_label"] == "fast_fallback(exec_error)"
    assert fast_cases[4]["forge"]["operation"] == "repair"
    assert fast_cases[4]["env_changes_before"] == ["s1:rename_amount"]
    markdown = md_path.read_text(encoding="utf-8")
    assert markdown == render_markdown(data)
    for heading in (
        "## 指标定义",
        "## 与设计目标对照（DESIGN 2.3）",
        "## 学习投入回收点",
        "## 命中比值",
    ):
        assert heading in markdown
    assert "| 同类请求快通道命中率 | ≥ 60% | 66.7% | 达标 |" in markdown
    assert "| 陷阱拒绝率 | ≥ 90% | 50.0% | 未达标 |" in markdown
    # 组名：HabitAgent（快通道 + 自进化）对比原有 Agent Loop；表头用短名
    assert "| 指标 | HabitAgent r1 | 原 Agent Loop r1 |" in markdown
    assert "HabitAgent（快通道 + 自进化）" in markdown and "原有 Agent Loop" in markdown
    assert "快通道组" not in markdown and "基线组" not in markdown
    # 总账拆成请求账、学习账两本，不再有"其中学习"
    assert "其中学习" not in markdown
    assert "| 请求账：大模型 token | 13,650 | 39,900 |" in markdown
    assert "| 学习账：大模型 token | 15,600 | 0 |" in markdown
    assert "| 请求账：Jev 调用 | 18 | 0 |" in markdown
    assert "| 学习账：Jev 输入 token | 300 | 0 |" in markdown
    assert "| r1 | 大模型 token | 15,600 | 26,250（到第 8 条） | 第 7 条 |" in markdown
    assert "| r1 | 耗时 | 40.2 秒 | -2.0 秒（到第 8 条） | 未收回 | -0.2 秒 | 推算不出" in markdown
    assert "ADR-0005" in data["definitions"]["learning_account"]


# ---------------------------------------------------------------- S3（有副作用的场景）

S3_FIRST = {"system": "客服系统", "status": "待处理", "category": "退款", "target_group": "二线组"}
S3_SAME_GROUP = {
    "system": "订单系统",
    "status": "处理中",
    "category": "物流",
    "target_group": "二线组",
}
"""与第一条的目标组相同：两条都要通知二线组组长。"""
S3_CASES: list[tuple[CaseKind, str, dict[str, Any]]] = [
    ("normal", "把客服系统里待处理的退款类工单分派给二线组，并通知组长", S3_FIRST),
    ("normal", "把订单系统的物流类处理中工单全部改派到二线组，发通知给组长", S3_SAME_GROUP),
]


def test_s3_cases_run_through_both_lanes_each_on_the_initial_snapshot(tmp_path: Path) -> None:
    clock = FakeClock()
    llm = ScriptedLLM(
        [
            *s3_cold_start_script(S3_FIRST),  # 快通道组 1：冷启动
            forge_reply(s3_skill(S3_FIRST)),  # 归纳（重放在 checkpoint 里）
            *s3_cold_start_script(S3_FIRST),  # 基线组 1
            *s3_cold_start_script(S3_SAME_GROUP),  # 基线组 2
        ],
        clock=clock,
    )
    decisions = ScriptedDecisions(
        [{"D5": noul(0.9)}, match(S3_SKILL_NAME), enums(S3_SAME_GROUP), verified()], clock=clock
    )
    out = tmp_path / "out"

    result = runner(llm, decisions, clock).run(eval_set(S3_CASES, (), scenario="s3"), out)

    fast, baseline = lane_results(result, "fast"), lane_results(result, "baseline")
    assert [r.path for r in fast] == ["slow", "fast_hit"]
    assert [r.path for r in baseline] == ["slow", "slow"]
    # 第 2 条也通知二线组组长：如果沿用第 1 条留下的状态，检查器会判"重复通知"
    assert [r.verdict for r in fast] == [r.verdict for r in baseline] == ["pass", "pass"]
    assert fast[0].forge is not None and fast[0].forge.outcome == "admitted"
    assert llm.remaining == 0 and decisions.remaining == 0
    # 每组各自一份 S3 数据；每条用例结束后撤销改动，数据库回到初始快照
    for lane in ("fast-r1", "baseline-r1"):
        s3 = S3Scenario.open_or_create(out / lane / "scenarios" / "s3")
        assert s3.notices() == []
        assert all(t["assignee_group"] in (None, "一线组") for t in s3.tickets())
    summary = build_report(result, PRICING)["lanes"][0]["summary"]
    assert (summary["hit_rate"], summary["success_rate"]) == (0.5, 1.0)


# ---------------------------------------------------------------- 命令行


class _Closing:
    """给 Fake 加上 `close()`，冒充命令行创建的真实客户端。"""

    def __init__(self, inner: Any):
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def close(self) -> None:
        pass


def test_cli_generates_a_set_runs_both_lanes_and_writes_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    set_path = tmp_path / "sets" / "smoke.jsonl"
    code = main(
        [
            "eval",
            "generate",
            "--name",
            "smoke",
            "--total",
            "10",
            "--mix",
            "s1=1",
            "--env-change",
            "s1:rename_amount@6",
            "--no-rewrite",
            "--today",
            TODAY,
            "--out",
            str(set_path),
            "--workdir",
            str(tmp_path / "gen"),
        ]
    )
    assert code == 0
    generated = EvalSet.load(set_path)
    assert generated.header.total == 10 and generated.header.mix == {"s1": 10}
    assert generated.env_changes[0].before == 6
    assert "评测集：" in capsys.readouterr().out

    # 运行用一份手写的两条评测集，大模型和 Jev 换成 Fake
    small = eval_set(CASES[:2], env_changes=())
    small_path = small.dump(tmp_path / "sets" / "tiny.jsonl")
    llm = ScriptedLLM(
        [
            *s1_cold_start_script(A),
            forge_reply(s1_skill(A)),
            *s1_cold_start_script(A),
            *s1_cold_start_script(B),
        ]
    )
    decisions = ScriptedDecisions([{"D5": noul(0.9)}, match(SKILL), enums(B), verified()])
    monkeypatch.setattr(
        eval_cli.DeepSeekClient, "from_settings", classmethod(lambda cls, s: _Closing(llm))
    )
    monkeypatch.setattr(
        eval_cli.TypeSafeBackend, "from_settings", classmethod(lambda cls, s: _Closing(decisions))
    )
    out = tmp_path / "run"

    code = main(["eval", "run", "--set", str(small_path), "--out", str(out)])

    assert code == 0
    printed = capsys.readouterr().out
    assert "[HabitAgent r1] #2 s1 normal → fast_hit" in printed
    assert "[原 Agent Loop r1] #2 s1 normal → slow" in printed
    assert "学习投入回收点" in printed
    assert (out / "report.md").exists() and (out / "report.json").exists()
    assert llm.remaining == 0 and decisions.remaining == 0

    (out / "report.md").unlink()
    assert main(["eval", "report", "--run", str(out)]) == 0
    assert (out / "report.md").read_text(encoding="utf-8").startswith("# 评测报告：tiny")


def test_an_unexpected_error_in_one_case_does_not_stop_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一条用例抛出意外异常时记为 path=error，评测继续跑完（16：一条用例不该拖垮整个运行）。"""
    clock = FakeClock()
    llm = ScriptedLLM([*s1_cold_start_script(A), forge_reply(s1_skill(A))], clock=clock)
    decisions = ScriptedDecisions([{"D5": noul(0.9)}], clock=clock)
    original = HabitAgent.handle
    calls = 0

    def flaky(self: HabitAgent, request: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        return original(self, request, **kwargs)

    monkeypatch.setattr(HabitAgent, "handle", flaky)
    small = eval_set(CASES[:2], env_changes=())

    result = runner(llm, decisions, clock).run(small, tmp_path / "out", lanes=("fast",))

    results = result.runs[0].results
    assert [r.path for r in results] == ["slow", "error"]
    assert results[1].error == "RuntimeError: boom"
    assert results[1].verdict == "fail"
    assert llm.remaining == 0 and decisions.remaining == 0


def test_cli_parallel_runs_each_lane_with_its_own_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--parallel`：两组同时跑，每组各建一套大模型 / Jev 客户端（与 16 的后台评测相同）。"""
    small = eval_set(CASES[:2], env_changes=())
    small_path = small.dump(tmp_path / "sets" / "tiny.jsonl")
    fast_llm = ScriptedLLM([*s1_cold_start_script(A), forge_reply(s1_skill(A))])
    fast_jev = ScriptedDecisions([{"D5": noul(0.9)}, match(SKILL), enums(B), verified()])
    baseline_llm = ScriptedLLM([*s1_cold_start_script(A), *s1_cold_start_script(B)])
    baseline_jev = ScriptedDecisions([])
    llms = iter([fast_llm, baseline_llm])
    jevs = iter([fast_jev, baseline_jev])
    monkeypatch.setattr(
        eval_cli.DeepSeekClient, "from_settings", classmethod(lambda cls, s: _Closing(next(llms)))
    )
    monkeypatch.setattr(
        eval_cli.TypeSafeBackend, "from_settings", classmethod(lambda cls, s: _Closing(next(jevs)))
    )
    out = tmp_path / "run"

    code = main(["eval", "run", "--set", str(small_path), "--out", str(out), "--parallel"])

    assert code == 0
    printed = capsys.readouterr().out
    assert "[HabitAgent r1] #2 s1 normal → fast_hit" in printed
    assert "[原 Agent Loop r1] #2 s1 normal → slow" in printed
    assert fast_llm.remaining == 0 and fast_jev.remaining == 0
    assert baseline_llm.remaining == 0
    run = EvalRun.load(out)
    assert [r.path for r in run.lane_run("fast", 1).results] == ["slow", "fast_hit"]  # type: ignore[union-attr]
    assert (out / "report.json").exists()
