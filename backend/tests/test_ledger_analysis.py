"""账本报告与阈值扫描：在一份构造的账本上核对逐项统计和扫描结果（手算值写在各断言旁）。

账本是临时目录下真实的 SQLite 文件；报告和扫描只读它。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from habit_agent.cli import main
from habit_agent.decision import Ledger, LedgerEntry
from habit_agent.decision.analysis import (
    build_report,
    render_report,
    render_sweep,
    sweep,
    winner_prob,
)


def entry(
    call_id: str,
    *,
    decision_id: str = "D1.skill.match",
    question_id: str = "D1",
    primitive: str = "choice",
    probs: dict[str, float],
    passed: bool,
    outcome: str | None,
    threshold: float = 0.8,
    latency_ms: int = 300,
    input_tokens: int | None = 400,
    request_id: str = "req_0001",
    mode: str = "active",
    backend: str = "typesafe",
    model_version: str = "jev-1.14.0",
    degraded: bool = False,
) -> LedgerEntry:
    return LedgerEntry(
        ts="2026-10-21T09:30:00+00:00",
        request_id=request_id,
        trace_id=f"trace_{request_id}",
        call_id=call_id,
        decision_id=decision_id,
        question_id=question_id,
        mode=mode,
        backend=backend,
        model_version=model_version,
        degraded=degraded,
        replayed=False,
        state_hash="0" * 64,
        state_preview="{}",
        primitive=primitive,
        question="question",
        options=None,
        probs=probs,
        picked=None,
        score=None,
        threshold=threshold,
        passed=passed,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        raw={},
        outcome=outcome,
        outcome_reason=None if outcome == "pass" else "检查器判 fail",
        outcome_ts=None if outcome is None else "2026-10-21T09:30:00+00:00",
    )


def _write(path: Path, entries: list[LedgerEntry]) -> Ledger:
    ledger = Ledger(path)
    ledger.record(entries)
    return ledger


def test_report_matches_hand_computed_values(tmp_path: Path) -> None:
    """6 行 / 4 次调用 / 3 条请求：D1 与 D2 共用一次调用，D2 在同一调用里有两行。"""
    ledger = _write(
        tmp_path / "ledger.sqlite",
        [
            # call_00001（req_0001，检查 pass）：D1 通过、D2 一通过一不通过
            entry(
                "call_00001",
                probs={"skill": 0.9, "none-of-the-above": 0.1},
                passed=True,
                outcome="pass",
            ),
            entry(
                "call_00001",
                decision_id="D2.skill.precondition",
                question_id="D2.skill.0",
                primitive="noul",
                probs={"yes": 0.8},
                passed=True,
                outcome="pass",
            ),
            entry(
                "call_00001",
                decision_id="D2.skill.precondition",
                question_id="D2.skill.1",
                primitive="noul",
                probs={"yes": 0.4},
                passed=False,
                outcome="pass",
            ),
            # call_00002（req_0002，检查 fail）：D1 通过但真实结果是 fail
            entry(
                "call_00002",
                probs={"skill": 0.9, "none-of-the-above": 0.1},
                passed=True,
                outcome="fail",
                latency_ms=500,
                input_tokens=500,
                request_id="req_0002",
            ),
            # call_00003（req_0002）：D5 不通过，与真实结果一致
            entry(
                "call_00003",
                decision_id="D5.trace.worth_distill",
                question_id="D5",
                primitive="noul",
                probs={"yes": 0.2},
                passed=False,
                outcome="fail",
                threshold=0.6,
                latency_ms=250,
                input_tokens=300,
                request_id="req_0002",
            ),
            # call_00004（req_0003）：降级后端作答，没有真实结果
            entry(
                "call_00004",
                decision_id="D5.trace.worth_distill",
                question_id="D5",
                primitive="noul",
                probs={"yes": 0.9},
                passed=True,
                outcome=None,
                threshold=0.6,
                latency_ms=250,
                input_tokens=300,
                request_id="req_0003",
                backend="llm_judge",
                model_version="deepseek-flash",
                degraded=True,
            ),
        ],
    )

    report = build_report(ledger.entries(), path=str(ledger.path))

    assert (report.total_rows, report.total_calls) == (6, 4)
    assert report.requests == 3
    assert report.judged_rows == 5
    assert report.degraded_rows == 1
    assert [point.decision_id for point in report.points] == [
        "D1.skill.match",
        "D2.skill.precondition",
        "D5.trace.worth_distill",
    ]

    d1, d2, d5 = report.points
    # D1：两行、两次调用，都通过；一次与真实结果一致（pass/pass），一次不一致（pass/fail）
    assert (d1.rows, d1.calls, d1.passed, d1.pass_rate) == (2, 2, 2, 1.0)
    assert d1.avg_latency_ms == 400  # (300 + 500) / 2
    assert d1.input_tokens == 900  # 400 + 500
    assert (d1.judged, d1.agree, d1.agreement) == (2, 1, 0.5)
    assert (d1.false_pass, d1.false_block) == (1, 0)
    # D2：两行共享一次调用，所以调用次数、耗时和 token 只算一次
    assert (d2.rows, d2.calls, d2.passed, d2.pass_rate) == (2, 1, 1, 0.5)
    assert (d2.avg_latency_ms, d2.input_tokens) == (300, 400)
    assert (d2.judged, d2.agree, d2.agreement) == (2, 1, 0.5)
    assert (d2.false_pass, d2.false_block) == (0, 1)
    # D5：一行有真实结果、一行没有（降级那次），所以一致性分母是 1
    assert (d5.rows, d5.calls, d5.passed, d5.pass_rate) == (2, 2, 1, 0.5)
    assert (d5.avg_latency_ms, d5.input_tokens, d5.degraded) == (250, 600, 1)
    assert (d5.judged, d5.agree, d5.agreement) == (1, 1, 1.0)
    assert d5.backends == ("llm_judge", "typesafe")

    markdown = render_report(report)
    assert (
        "| D1.skill.match | active | typesafe | 2 | 2 | 100.0% | 400 ms | 900 | 0 "
        "| 50.0%（1/2） | 1 | 0 |" in markdown
    )
    assert "已回填真实结果 5 行 · 降级作答 1 行" in markdown


SWEEP_ENTRIES: list[tuple[float, str]] = [
    (0.95, "pass"),
    (0.90, "pass"),
    (0.85, "pass"),
    (0.82, "fail"),
    (0.75, "fail"),
    (0.60, "fail"),
    (0.55, "pass"),
    (0.40, "fail"),
    (0.20, "fail"),
    (0.10, "fail"),
]


def test_sweep_matches_hand_computed_hit_and_mismatch_rates(tmp_path: Path) -> None:
    """10 行 D2 记录（Noul，阈值 0.70），yes 概率从 0.95 降到 0.10（见 SWEEP_ENTRIES）。"""
    entries = [
        entry(
            f"call_{index:05d}",
            decision_id="D2.skill.precondition",
            question_id=f"D2.skill.{index}",
            primitive="noul",
            probs={"yes": prob},
            passed=prob >= 0.7,
            outcome=outcome,
            threshold=0.7,
            request_id=f"req_{index:04d}",
        )
        for index, (prob, outcome) in enumerate(SWEEP_ENTRIES, start=1)
    ]
    ledger = _write(tmp_path / "ledger.sqlite", entries)

    report = sweep(ledger.entries(), "D2.skill.precondition")

    assert (report.rows, report.judged, report.skipped) == (10, 10, 0)
    assert report.current_threshold == 0.7
    by_threshold = {row.threshold: row for row in report.candidates}
    # 阈值 0.85：通过 3 条（0.95/0.90/0.85），都是 pass；0.82 那条 fail 被拦下，
    # 但 0.55 那条本该通过（漏过 1 条）
    row = by_threshold[0.85]
    assert (row.hits, row.hit_rate) == (3, 0.3)
    assert (row.mismatches, row.mismatch_rate) == (0, 0.0)
    assert (row.misses, row.miss_rate) == (1, 0.1)
    # 阈值 0.80：通过 4 条，其中 0.82 那条真实结果是 fail → 误匹配率 1/4
    row = by_threshold[0.80]
    assert (row.hits, row.hit_rate) == (4, 0.4)
    assert (row.mismatches, row.mismatch_rate) == (1, 0.25)
    assert (row.misses, row.miss_rate) == (1, 0.1)
    # 当前阈值 0.70：通过 5 条（0.82 和 0.75 是误通过），漏过 0.55 那条
    row = by_threshold[0.70]
    assert row.current
    assert (row.hits, row.hit_rate) == (5, 0.5)
    assert (row.mismatches, row.mismatch_rate) == (2, 0.4)
    assert (row.misses, row.miss_rate) == (1, 0.1)
    # 阈值 0.20：9 条通过，其中 5 条真实结果是 fail
    row = by_threshold[0.20]
    assert (row.hits, row.hit_rate) == (9, 0.9)
    assert row.mismatch_rate == pytest.approx(5 / 9)
    assert (row.misses, row.miss_rate) == (0, 0.0)
    # 阈值 0.10：全部通过，6 条误匹配
    row = by_threshold[0.10]
    assert (row.hits, row.mismatches, row.mismatch_rate) == (10, 6, 0.6)
    # 误匹配率上限 2% 时，0.85 是命中率最高的候选
    assert report.suggested == 0.85

    # 放宽到 30%：0.80 的误匹配率 25% 可以接受，命中率 40% 最高
    relaxed = sweep(ledger.entries(), "D2.skill.precondition", max_mismatch=0.3)
    assert relaxed.suggested == 0.80

    markdown = render_sweep(report)
    assert "| 0.85 | 3 | 30.0% | 0 | 0.0% | 1 | 10.0% |" in markdown
    assert "| 0.70 ←当前 | 5 | 50.0% | 2 | 40.0% | 1 | 10.0% |" in markdown
    assert "推荐阈值 0.85" in markdown


def test_sweep_skips_rows_without_a_backfilled_outcome(tmp_path: Path) -> None:
    ledger = _write(
        tmp_path / "ledger.sqlite",
        [
            entry("call_00001", probs={"skill": 0.9, "none": 0.1}, passed=True, outcome="pass"),
            entry("call_00002", probs={"skill": 0.9, "none": 0.1}, passed=True, outcome=None),
            entry("call_00003", probs={"skill": 0.7, "none": 0.3}, passed=False, outcome="pass"),
        ],
    )

    report = sweep(ledger.entries(), "D1.skill.match")

    assert (report.rows, report.judged, report.skipped) == (3, 2, 1)
    # 分母只有回填过的 2 行：0.90 通过、0.70 不通过
    by_threshold = {row.threshold: row for row in report.candidates}
    assert by_threshold[0.80].hit_rate == 0.5
    assert by_threshold[0.80].misses == 1  # 0.70 那条真实结果是 pass
    assert by_threshold[0.70].hit_rate == 1.0


def test_winner_prob_follows_the_primitive() -> None:
    noul = entry("call_00001", primitive="noul", probs={"yes": 0.42}, passed=False, outcome="fail")
    choice = entry("call_00002", probs={"a": 0.3, "b": 0.55}, passed=False, outcome="fail")
    scored = replace(
        entry(
            "call_00003",
            primitive="score",
            probs={"0": 0.5, "1": 0.5},
            passed=False,
            outcome="fail",
        ),
        score=1.2,
    )

    assert winner_prob(noul) == 0.42
    assert winner_prob(choice) == 0.55  # 胜出项概率，不是第一个选项
    assert winner_prob(scored) == 1.2


def test_empty_ledger_reports_nothing(tmp_path: Path) -> None:
    report = build_report(Ledger(tmp_path / "ledger.sqlite").entries())

    assert report.points == ()
    assert (report.total_rows, report.total_calls, report.requests) == (0, 0, 0)
    assert sweep([], "D1.skill.match").rows == 0


def test_sweep_reports_a_decision_point_that_is_not_in_the_ledger(tmp_path: Path) -> None:
    ledger = _write(
        tmp_path / "ledger.sqlite",
        [entry("call_00001", probs={"skill": 0.9, "none": 0.1}, passed=True, outcome="pass")],
    )

    report = sweep(ledger.entries(), "D3.param.enum")

    assert report.rows == 0
    assert report.suggested is None
    assert report.current_threshold is None


# ---------------------------------------------------------------- 命令行


def test_cli_writes_the_report_and_the_sweep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "ledger.sqlite"
    _write(
        path,
        [
            entry(
                f"call_{index:05d}",
                decision_id="D2.skill.precondition",
                question_id=f"D2.skill.{index}",
                primitive="noul",
                probs={"yes": prob},
                passed=prob >= 0.7,
                outcome=outcome,
                threshold=0.7,
            )
            for index, (prob, outcome) in enumerate(SWEEP_ENTRIES, start=1)
        ],
    )
    out = tmp_path / "out"

    assert main(["ledger", "report", "--ledger", str(path), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "# 决策账本报告" in printed and "D2.skill.precondition" in printed
    assert "已回填真实结果 10 行" in printed
    assert (out / "ledger-report.md").is_file() and (out / "ledger-report.json").is_file()
    assert "行数 10 · 后端调用 10" in (out / "ledger-report.md").read_text(encoding="utf-8")

    code = main(
        [
            "ledger",
            "sweep",
            "D2.skill.precondition",
            "--ledger",
            str(path),
            "--max-mismatch",
            "0.3",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "# 阈值扫描：D2.skill.precondition" in printed
    assert "推荐阈值 0.8" in printed
    sweep_md = (out / "sweep-D2-skill-precondition.md").read_text(encoding="utf-8")
    assert "| 0.70 ←当前 | 5 | 50.0% | 2 | 40.0% | 1 | 10.0% |" in sweep_md


def test_cli_rejects_a_missing_ledger_and_an_unknown_decision_point(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "nope.sqlite"

    assert main(["ledger", "report", "--ledger", str(missing)]) == 2
    assert "账本文件不存在" in capsys.readouterr().err

    path = tmp_path / "ledger.sqlite"
    _write(
        path,
        [entry("call_00001", probs={"skill": 0.9, "none": 0.1}, passed=True, outcome="pass")],
    )
    assert main(["ledger", "sweep", "D5.trace.worth_distill", "--ledger", str(path)]) == 2
    error = capsys.readouterr().err
    assert "账本里没有决策点 D5.trace.worth_distill" in error
    assert "D1.skill.match" in error
