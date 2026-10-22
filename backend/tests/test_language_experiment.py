"""中英提问对比实验（ADR-0003）：用例标注、两种语言的问题、准确率统计与对比表。

决策后端用 `ScriptedDecisions` 替身（离线，不花钱）；用例、事实、状态组装、账本和
报告渲染都是真实实现。真实 key 的那一次运行在报告里贴出。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from habit_agent.cli import main
from habit_agent.decision import DecisionClient, DecisionPoints, Ledger
from habit_agent.evals import language
from habit_agent.evals.language import (
    CASES,
    NO_MATCH,
    SKILL_NAME,
    LanguageCase,
    facts,
    questions_for,
    render_markdown,
    run_experiment,
    write_experiment,
)
from habit_agent.metering import Meter
from tests.support.fake_decisions import AnswerSpec, ScriptedDecisions, choice, noul

BY_REQUEST = {text: case for case in CASES for text in (case.zh, case.en)}


class _Closing:
    """给 Fake 加上 `close()`，冒充命令行创建的真实后端。"""

    def __init__(self, inner: Any):
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def close(self) -> None:
        pass


def correct(state: Mapping[str, Any], questions: Sequence[Any]) -> dict[str, AnswerSpec]:
    """按标注作答的替身：D1 选对的项，D2 每条前置条件给对的答案。

    陷阱用例的 D2 不判（它们本来就该由 D1 拦下），替身照样作答，只是不进准确率。
    """
    case = BY_REQUEST[state["request"]]
    answers: dict[str, AnswerSpec] = {}
    for question in questions:
        if question.point == "D1":
            answers[question.id] = choice(case.expected_pick(), 0.95)
        else:
            index = int(question.id.rsplit(".", 1)[1])
            want = True if case.preconditions is None else case.preconditions[index]
            answers[question.id] = noul(0.95 if want else 0.05)
    return answers


def conservative(state: Mapping[str, Any], questions: Sequence[Any]) -> dict[str, AnswerSpec]:
    """永远判"以上都不匹配"、前置条件一律 no 的替身。"""
    answers: dict[str, AnswerSpec] = {}
    for question in questions:
        answers[question.id] = choice(NO_MATCH, 0.9) if question.point == "D1" else noul(0.05)
    return answers


def client(tmp_path: Path, backend: ScriptedDecisions) -> DecisionClient:
    return DecisionClient(
        backend,
        points=DecisionPoints.load(),
        ledger=Ledger(tmp_path / "ledger.sqlite"),
    )


def test_the_case_set_covers_the_four_kinds_and_has_parallel_languages() -> None:
    kinds = [case.kind for case in CASES]
    assert len(CASES) == 20
    assert {kind: kinds.count(kind) for kind in set(kinds)} == {
        "normal": 8,
        "trap": 4,
        "precondition_unmet": 4,
        "missing_dept": 4,
    }
    # 每条用例两种语言都在，且只有陷阱不判 D2
    for case in CASES:
        assert case.zh and case.en and case.zh != case.en
        assert (case.preconditions is None) == (case.kind == "trap")
        assert len(case.months) == len(case.has_data)
    assert [case.id for case in CASES] == [
        "n1",
        "n2",
        "n3",
        "n4",
        "n5",
        "n6",
        "n7",
        "n8",
        "t1",
        "t2",
        "t3",
        "t4",
        "p1",
        "p2",
        "p3",
        "p4",
        "m1",
        "m2",
        "m3",
        "m4",
    ]


def test_facts_and_questions_are_rendered_in_the_matching_language() -> None:
    normal = next(case for case in CASES if case.id == "n1")
    missing = next(case for case in CASES if case.id == "m1")

    assert facts(normal, "zh") == [
        "请求的月份 2026-09 有数据（数据库覆盖 2026-01 到 2026-09）。",
        "请求只提到一个部门：华东。",
    ]
    assert facts(normal, "en") == [
        "Data exists for the requested month 2026-09 (the database covers 2026-01 to 2026-09).",
        "The request mentions exactly one department: 华东.",
    ]
    assert facts(missing, "zh")[1] == "请求没有提到任何部门。"
    assert facts(missing, "en")[1] == "The request does not mention any department."

    zh, en = questions_for("zh"), questions_for("en")
    assert (
        [question.id for question in zh]
        == [question.id for question in en]
        == [
            "D1",
            f"D2.{SKILL_NAME}.0",
            f"D2.{SKILL_NAME}.1",
            f"D2.{SKILL_NAME}.2",
            f"D2.{SKILL_NAME}.3",
        ]
    )
    assert "不适用" in (zh[0].options or {})[SKILL_NAME]  # type: ignore[index]
    assert "Not for:" in (en[0].options or {})[SKILL_NAME]  # type: ignore[index]
    assert (zh[0].options or {})[NO_MATCH] == language.NO_MATCH_ZH
    assert zh[1].text == language.SKILL_ZH.preconditions[0]
    assert en[1].text == language.SKILL_EN.preconditions[0]
    # 状态按真实帧组装：D1 看请求和规则预解析，D2 多看事实
    state = language.state_for(normal, "zh", DecisionPoints.load())
    assert set(state) == {"request", "parsed", "facts"}
    assert state["parsed"] == {"months": "2026-09"}


def test_a_perfect_backend_scores_one_in_both_languages(tmp_path: Path) -> None:
    backend = ScriptedDecisions(default=correct)
    decisions = client(tmp_path, backend)

    report = run_experiment(decisions, ledger=str(tmp_path / "ledger.sqlite"))

    assert report.repeats == 1
    assert len(report.details) == 40  # 20 条 × 2 种语言
    assert report.models == ("fake-jev",)
    for arm in report.arms:
        assert arm.cases == 20
        assert arm.match_accuracy == 1.0
        assert arm.decision_accuracy == 1.0
        assert arm.precondition_accuracy == 1.0
        assert arm.precondition_choice_accuracy == 1.0
        assert arm.end_to_end_accuracy == 1.0
        assert arm.calls == 20 and arm.input_tokens == 20 * 300
        assert arm.degraded == 0
    # 一次请求 = 一次 Jev 调用（D1 + 全部 D2 合并），账本按 call_id 去重后也是 40 次
    entries = Ledger(tmp_path / "ledger.sqlite").entries()
    assert len(entries) == 40 * 5
    assert len({entry.call_id for entry in entries}) == 40
    assert {entry.request_id for entry in entries} == {
        f"lang-{lang}-r1-{case.id}" for case in CASES for lang in ("zh", "en")
    }


def test_accuracy_is_hand_computable_for_a_conservative_backend(tmp_path: Path) -> None:
    """永远判"都不匹配"、前置条件一律 no：只有 4 条陷阱的 D1 结论是对的。"""
    report = run_experiment(client(tmp_path, ScriptedDecisions(default=conservative)))

    zh = report.arm("zh")
    assert zh.match_accuracy == 4 / 20
    assert zh.decision_accuracy == 4 / 20
    # 16 条判卷用例 × 4 条前置条件 = 64 对；普通 8 条全错，另两类各对 1 条
    assert zh.precondition_accuracy == (8 * 0 + 4 * 1 + 4 * 1) / 64
    assert zh.precondition_choice_accuracy == 8 / 64
    # 端到端要求 D1 与 D2 都对：只有陷阱的 4 条
    assert zh.end_to_end_accuracy == 4 / 20
    assert zh.end_to_end_accuracy == report.arm("en").end_to_end_accuracy


def test_repeats_accumulate_and_the_report_renders_a_comparison_table(tmp_path: Path) -> None:
    seen: list[Any] = []
    report = run_experiment(
        client(tmp_path, ScriptedDecisions(default=correct)),
        repeats=2,
        ledger=str(tmp_path / "ledger.sqlite"),
        on_case=seen.append,
    )

    assert report.repeats == 2
    assert len(report.details) == 80
    assert [outcome.repeat for outcome in seen] == [1] * 40 + [2] * 40
    assert report.arm("zh").calls == 40

    markdown = render_markdown(report)
    assert "# 中英提问对比实验（ADR-0003）" in markdown
    assert "| D1 选择正确率（选中项与标注一致） | 100.0% | 100.0% | +0.0 个百分点 |" in markdown
    assert "| D2 判定正确率（逐条前置条件） | 100.0% | 100.0% | +0.0 个百分点 |" in markdown
    assert "| 端到端正确率（D1 与 D2 都判对） | 100.0% | 100.0% | +0.0 个百分点 |" in markdown
    assert (
        "| 重复 | 用例 | 类型 | 语言 | D1 选中 | 把握 | D1 判定 | D2 判定 | D2 把握 | 端到端 |"
        in markdown
    )
    assert (
        "| 2 | n1 | normal | en | monthly_dept_metric_report | 0.95 | 对 | ✓✓✓✓（4/4 yes）"
        in markdown
    )
    assert "| 1 | t1 | trap | zh | none-of-the-above | 0.95 | 对 | 不判 |" in markdown

    markdown_path, json_path = write_experiment(report, tmp_path / "out")
    assert markdown_path.read_text(encoding="utf-8") == markdown
    assert '"repeats": 2' in json_path.read_text(encoding="utf-8")


def test_a_case_that_answers_the_wrong_language_style_is_counted_as_wrong(tmp_path: Path) -> None:
    """替身对中文提问答成英文语义的结论：中文组判错，英文组判对。"""
    bilingual: dict[str, LanguageCase] = {case.zh: case for case in CASES}

    def only_chinese_works(state: Mapping[str, Any], questions: Sequence[Any]) -> dict[str, Any]:
        assert state["request"] in BY_REQUEST
        if state["request"] in bilingual:  # 中文提问：一律判"都不匹配"
            return conservative(state, questions)
        return correct(state, questions)

    report = run_experiment(client(tmp_path, ScriptedDecisions(default=only_chinese_works)))

    assert report.arm("zh").match_accuracy == 4 / 20
    assert report.arm("en").match_accuracy == 1.0


def test_cli_runs_the_experiment_and_writes_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend = _Closing(ScriptedDecisions(default=correct))
    monkeypatch.setattr(
        language.TypeSafeBackend, "from_settings", classmethod(lambda cls, settings: backend)
    )
    out = tmp_path / "experiment"

    code = main(["experiment", "language", "--out", str(out)])

    assert code == 0
    printed = capsys.readouterr().out
    assert "中英提问对比实验：20 条请求 × 2 种语言 × 1 遍" in printed
    assert (
        "  zh r1 n1（normal）：D1 monthly_dept_metric_report 0.95"
        " · D2 (True, True, True, True) · 对" in printed
    )
    assert "# 中英提问对比实验（ADR-0003）" in printed
    assert (out / "language-experiment.md").is_file()
    assert (out / "language-experiment.json").is_file()
    assert (out / "ledger.sqlite").is_file()
    # 账本报告能直接读这份账本
    assert main(["ledger", "report", "--ledger", str(out / "ledger.sqlite")]) == 0
    assert "D1.skill.match" in capsys.readouterr().out


def test_cli_needs_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(cls: Any, settings: Any) -> Any:
        raise language.DecisionError("缺少 TYPESAFE_API_KEY，无法调用 TypeSafe 决策后端")

    monkeypatch.setattr(language.TypeSafeBackend, "from_settings", classmethod(boom))

    assert main(["experiment", "language", "--out", str(tmp_path / "x")]) == 2


def test_the_experiment_records_a_meter_per_case() -> None:
    """每条用例一次调用：计量与账本口径一致（这里只核对 Meter 的累加方式）。"""
    meter = Meter()
    meter.record_decision(300, 250)
    cost = meter.snapshot(0)

    assert (cost.jev_calls, cost.jev_input_tokens, cost.jev_ms) == (1, 300, 250)
