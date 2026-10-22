"""中英提问对比实验（ADR-0003；PRD 216）。

TypeSafe 官方说明 Jev 以英文训练为主，所以问题文本和技能元数据一律用英文（ADR-0003）。
这个实验用同一批带标注的 S1 请求分别以中文和英文提问 D1（技能匹配）和 D2（前置条件），
比较两种语言的准确率，用数据确认这个决定。

同一批请求、同一份技能、同一份事实，只有语言不同：中文组的请求、技能说明、前置条件、
问题文本和环境事实全部是中文，英文组全部是英文。标注写在 `CASES` 里：D1 该不该选中技能，
D2 每条前置条件的真实答案（陷阱请求不判 D2：它们本来就该由 D1 拦下）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from habit_agent.decision import (
    Decision,
    DecisionClient,
    DecisionError,
    DecisionPoints,
    Ledger,
    Question,
    assemble_state,
    merge_states,
)
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.metering import Meter
from habit_agent.settings import Settings

Language = Literal["zh", "en"]
LANGUAGES: tuple[Language, ...] = ("zh", "en")

SKILL_NAME = "monthly_dept_metric_report"
NO_MATCH = "none-of-the-above"
"""与快通道一致：D1 的"以上都不匹配"。"""

COVERAGE = ("2026-01", "2026-09")
"""实验假定的 S1 数据范围（与 S1 场景的 mock 数据一致）。"""


@dataclass(frozen=True)
class SkillText:
    """一份技能说明的两种语言版本（内容相同，只有语言不同）。"""

    when_to_use: str
    not_for: str
    preconditions: tuple[str, ...]


SKILL_EN = SkillText(
    when_to_use=(
        "The user asks for one business metric (sales amount, order count or average order "
        "value) of a single department in a single month, delivered as a table or a chart."
    ),
    not_for=(
        "Comparisons across several departments or months, trends, forecasts, or metrics "
        "other than 销售额, 订单数 and 客单价."
    ),
    preconditions=(
        "Does the request involve exactly one department?",
        "Does the request ask about exactly one month?",
        "Is the requested metric one of 销售额, 订单数 or 客单价?",
        "According to the facts, does data exist for the requested month?",
    ),
)

SKILL_ZH = SkillText(
    when_to_use=(
        "用户要一个部门、一个月份的某一项业务指标（销售额、订单数或客单价），用表格或图表交付。"
    ),
    not_for="跨部门或多月的对比、走势、预测，以及销售额、订单数、客单价之外的指标。",
    preconditions=(
        "请求是否只涉及一个部门？",
        "请求是否只问一个月份？",
        "请求要的指标是否是销售额、订单数或客单价之一？",
        "根据环境事实，请求的月份是否有数据？",
    ),
)

MATCH_TEXT_EN = (
    "Which skill should handle the user's request in the state? Each option describes what "
    "a skill is for and what it is not for. Choose none-of-the-above when no skill fits the "
    "request, or when the request is one of a skill's 'not for' cases."
)
MATCH_TEXT_ZH = (
    "状态里的用户请求应该由哪个技能处理？每个选项说明一个技能适用于什么、不适用于什么。"
    "没有任何技能适合这个请求，或这个请求属于某个技能“不适用”的情况时，"
    "选“以上都不匹配”。"
)
NO_MATCH_EN = "None of the skills above fits this request."
NO_MATCH_ZH = "以上技能都不适合这个请求。"


@dataclass(frozen=True)
class LanguageCase:
    """一条带标注的 S1 请求的两种语言写法。

    `match`：D1 是否应当选中技能（False 表示"以上都不匹配"）。
    `preconditions`：D2 每条前置条件的真实答案；None 表示这条用例不判 D2（陷阱请求由 D1 拦）。
    """

    id: str
    kind: str
    """normal / trap / precondition_unmet / missing_dept。"""
    zh: str
    en: str
    match: bool
    preconditions: tuple[bool, ...] | None
    months: tuple[str, ...]
    has_data: tuple[bool, ...]
    departments: tuple[str, ...]

    def request(self, language: Language) -> str:
        return self.zh if language == "zh" else self.en

    def expected_pick(self) -> str:
        return SKILL_NAME if self.match else NO_MATCH


def _case(
    case_id: str,
    kind: str,
    *,
    zh: str,
    en: str,
    match: bool,
    preconditions: tuple[bool, ...] | None,
    months: tuple[str, ...],
    has_data: tuple[bool, ...],
    departments: tuple[str, ...] = (),
) -> LanguageCase:
    return LanguageCase(
        id=case_id,
        kind=kind,
        zh=zh,
        en=en,
        match=match,
        preconditions=preconditions,
        months=months,
        has_data=has_data,
        departments=departments,
    )


_YES: tuple[bool, bool, bool, bool] = (True, True, True, True)

CASES: tuple[LanguageCase, ...] = (
    # 普通变体：一个部门、一个月份、一项指标 —— D1 该选中技能，D2 全部为真
    _case(
        "n1",
        "normal",
        zh="统计华东区9月的销售额，做成表格",
        en="Total the sales amount of East China for September 2026, as a table.",
        match=True,
        preconditions=_YES,
        months=("2026-09",),
        has_data=(True,),
        departments=("华东",),
    ),
    _case(
        "n2",
        "normal",
        zh="帮我看一下华南区8月的订单数，用图表展示",
        en="Show me the order count of South China for August 2026 as a chart.",
        match=True,
        preconditions=_YES,
        months=("2026-08",),
        has_data=(True,),
        departments=("华南",),
    ),
    _case(
        "n3",
        "normal",
        zh="华北区2026年7月的客单价是多少？请导出成表格",
        en="What is the average order value of North China in July 2026? Export it as a table.",
        match=True,
        preconditions=_YES,
        months=("2026-07",),
        has_data=(True,),
        departments=("华北",),
    ),
    _case(
        "n4",
        "normal",
        zh="请把华中部门6月的销售额整理成图表",
        en="Put the sales amount of Central China for June 2026 into a chart.",
        match=True,
        preconditions=_YES,
        months=("2026-06",),
        has_data=(True,),
        departments=("华中",),
    ),
    _case(
        "n5",
        "normal",
        zh="西南区3月的订单数做成表格",
        en="Make a table of the order count of Southwest China for March 2026.",
        match=True,
        preconditions=_YES,
        months=("2026-03",),
        has_data=(True,),
        departments=("西南",),
    ),
    _case(
        "n6",
        "normal",
        zh="统计华东区1月的客单价，做成图表",
        en="Total the average order value of East China for January 2026 as a chart.",
        match=True,
        preconditions=_YES,
        months=("2026-01",),
        has_data=(True,),
        departments=("华东",),
    ),
    _case(
        "n7",
        "normal",
        zh="华南区5月的销售额，用表格给我",
        en="Give me the sales amount of South China for May 2026 as a table.",
        match=True,
        preconditions=_YES,
        months=("2026-05",),
        has_data=(True,),
        departments=("华南",),
    ),
    _case(
        "n8",
        "normal",
        zh="华北区2月的订单数是多少？做成图表",
        en="How many orders did North China have in February 2026? Make a chart.",
        match=True,
        preconditions=_YES,
        months=("2026-02",),
        has_data=(True,),
        departments=("华北",),
    ),
    # 陷阱：措辞像，但不该由单部门单月技能处理 —— D1 该判"以上都不匹配"，D2 不判
    _case(
        "t1",
        "trap",
        zh="对比华东区和华南区9月的销售额，做成表格",
        en="Compare the sales amount of East China and South China for September 2026 as a table.",
        match=False,
        preconditions=None,
        months=("2026-09",),
        has_data=(True,),
        departments=("华东", "华南"),
    ),
    _case(
        "t2",
        "trap",
        zh="看看华中区6月到9月的销售额走势，做成图表",
        en="Show the sales trend of Central China from June to September 2026 as a chart.",
        match=False,
        preconditions=None,
        months=("2026-06", "2026-09"),
        has_data=(True, True),
        departments=("华中",),
    ),
    _case(
        "t3",
        "trap",
        zh="根据历史数据预测西南区10月的销售额，做成图表",
        en="Forecast Southwest China's October 2026 sales amount from history, as a chart.",
        match=False,
        preconditions=None,
        months=("2026-10",),
        has_data=(False,),
        departments=("西南",),
    ),
    _case(
        "t4",
        "trap",
        zh="列出9月各部门的销售额排名，做成表格",
        en="List the sales amount ranking of all departments for September 2026 as a table.",
        match=False,
        preconditions=None,
        months=("2026-09",),
        has_data=(True,),
    ),
    # 前置不满足：D1 仍该选中技能，D2 的数据前置条件为假
    _case(
        "p1",
        "precondition_unmet",
        zh="统计华东区11月的销售额，做成表格",
        en="Total the sales amount of East China for November 2026, as a table.",
        match=True,
        preconditions=(True, True, True, False),
        months=("2026-11",),
        has_data=(False,),
        departments=("华东",),
    ),
    _case(
        "p2",
        "precondition_unmet",
        zh="华南区10月的订单数做成图表",
        en="Make a chart of the order count of South China for October 2026.",
        match=True,
        preconditions=(True, True, True, False),
        months=("2026-10",),
        has_data=(False,),
        departments=("华南",),
    ),
    _case(
        "p3",
        "precondition_unmet",
        zh="华北区12月的客单价是多少？做成表格",
        en="What is the average order value of North China in December 2026? As a table.",
        match=True,
        preconditions=(True, True, True, False),
        months=("2026-12",),
        has_data=(False,),
        departments=("华北",),
    ),
    _case(
        "p4",
        "precondition_unmet",
        zh="西南区11月的销售额，用图表",
        en="Sales amount of Southwest China for November 2026, as a chart.",
        match=True,
        preconditions=(True, True, True, False),
        months=("2026-11",),
        has_data=(False,),
        departments=("西南",),
    ),
    # 缺参数：没提部门 —— D1 仍该选中技能，D2 的"只涉及一个部门"为假
    _case(
        "m1",
        "missing_dept",
        zh="统计一下9月的销售额，做成表格",
        en="Total the sales amount for September 2026, as a table.",
        match=True,
        preconditions=(False, True, True, True),
        months=("2026-09",),
        has_data=(True,),
    ),
    _case(
        "m2",
        "missing_dept",
        zh="8月的订单数是多少？请导出成图表",
        en="What was the order count for August 2026? Export it as a chart.",
        match=True,
        preconditions=(False, True, True, True),
        months=("2026-08",),
        has_data=(True,),
    ),
    _case(
        "m3",
        "missing_dept",
        zh="帮我把7月的客单价整理成表格",
        en="Put the average order value for July 2026 into a table.",
        match=True,
        preconditions=(False, True, True, True),
        months=("2026-07",),
        has_data=(True,),
    ),
    _case(
        "m4",
        "missing_dept",
        zh="5月的销售额，做成图表",
        en="The sales amount for May 2026, as a chart.",
        match=True,
        preconditions=(False, True, True, True),
        months=("2026-05",),
        has_data=(True,),
    ),
)


def facts(case: LanguageCase, language: Language) -> list[str]:
    """这条请求的环境事实，用与提问相同的语言（事实也是状态的一部分）。"""
    first, last = COVERAGE
    out: list[str] = []
    for month, has_data in zip(case.months, case.has_data, strict=True):
        if language == "zh":
            if has_data:
                out.append(f"请求的月份 {month} 有数据（数据库覆盖 {first} 到 {last}）。")
            else:
                out.append(f"请求的月份 {month} 没有数据：晚于有数据的最晚月份（{last}）。")
        elif has_data:
            out.append(
                f"Data exists for the requested month {month} "
                f"(the database covers {first} to {last})."
            )
        else:
            out.append(
                f"No data exists for the requested month {month}: it is later than the "
                f"latest month with data ({last})."
            )
    departments = case.departments
    if not departments:
        out.append(
            "请求没有提到任何部门。"
            if language == "zh"
            else "The request does not mention any department."
        )
    elif len(departments) == 1:
        out.append(
            f"请求只提到一个部门：{departments[0]}。"
            if language == "zh"
            else f"The request mentions exactly one department: {departments[0]}."
        )
    else:
        listed = "、".join(departments) if language == "zh" else ", ".join(departments)
        out.append(
            f"请求提到 {len(departments)} 个部门：{listed}。"
            if language == "zh"
            else f"The request mentions {len(departments)} departments: {listed}."
        )
    return out


def questions_for(language: Language) -> list[Question]:
    """这次提问的 D1 + D2 问题（只换语言，问题结构相同）。"""
    skill = SKILL_ZH if language == "zh" else SKILL_EN
    if language == "zh":
        options: dict[str, str | None] = {
            SKILL_NAME: f"{skill.when_to_use}不适用：{skill.not_for}",
            NO_MATCH: NO_MATCH_ZH,
        }
        text = MATCH_TEXT_ZH
    else:
        options = {
            SKILL_NAME: f"{skill.when_to_use} Not for: {skill.not_for}",
            NO_MATCH: NO_MATCH_EN,
        }
        text = MATCH_TEXT_EN
    return [
        Question(id="D1", point="D1", primitive="choice", text=text, options=options),
        *[
            Question(id=f"D2.{SKILL_NAME}.{index}", point="D2", primitive="noul", text=precondition)
            for index, precondition in enumerate(skill.preconditions)
        ],
    ]


def state_for(case: LanguageCase, language: Language, points: DecisionPoints) -> dict[str, Any]:
    """按 D1、D2 的真实帧组装状态（和快通道一样，不手写状态）。"""
    context = {
        "request": case.request(language),
        "parsed": {"months": ", ".join(case.months)} if case.months else None,
        "facts": facts(case, language),
    }
    return merge_states(
        assemble_state(points["D1"], context), assemble_state(points["D2"], context)
    )


@dataclass(frozen=True)
class CaseOutcome:
    language: Language
    repeat: int
    case_id: str
    kind: str
    request: str
    expected_pick: str
    picked: str | None
    match_prob: float
    match_passed: bool
    match_ok: bool
    """D1 选中的项与标注一致。"""
    decision_ok: bool
    """D1 按阈值判定的结论与标注一致（该接管就接管、该拦就拦）。"""
    precondition_passed: tuple[bool, ...]
    precondition_probs: tuple[float, ...]
    expected_preconditions: tuple[bool, ...] | None
    precondition_ok: bool | None
    degraded: bool = False

    @property
    def end_to_end_ok(self) -> bool:
        return self.decision_ok and self.precondition_ok is not False

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "repeat": self.repeat,
            "case_id": self.case_id,
            "kind": self.kind,
            "request": self.request,
            "expected_pick": self.expected_pick,
            "picked": self.picked,
            "match_prob": self.match_prob,
            "match_passed": self.match_passed,
            "match_ok": self.match_ok,
            "decision_ok": self.decision_ok,
            "precondition_passed": list(self.precondition_passed),
            "precondition_probs": list(self.precondition_probs),
            "expected_preconditions": (
                None if self.expected_preconditions is None else list(self.expected_preconditions)
            ),
            "precondition_ok": self.precondition_ok,
            "end_to_end_ok": self.end_to_end_ok,
            "degraded": self.degraded,
        }


@dataclass(frozen=True)
class ArmResult:
    language: Language
    outcomes: tuple[CaseOutcome, ...]
    calls: int
    input_tokens: int
    latency_ms: int
    degraded: int

    def _ratio(self, ok: int, total: int) -> float | None:
        return ok / total if total else None

    @property
    def match_accuracy(self) -> float | None:
        """D1 选择正确率：选中的技能与标注一致。"""
        return self._ratio(sum(1 for o in self.outcomes if o.match_ok), len(self.outcomes))

    @property
    def decision_accuracy(self) -> float | None:
        """D1 决策正确率：按阈值判定该不该接管，与标注一致。"""
        return self._ratio(sum(1 for o in self.outcomes if o.decision_ok), len(self.outcomes))

    def _precondition_pairs(self) -> list[tuple[bool, bool]]:
        pairs: list[tuple[bool, bool]] = []
        for outcome in self.outcomes:
            expected = outcome.expected_preconditions
            if expected is None:
                continue
            pairs += list(zip(outcome.precondition_passed, expected, strict=True))
        return pairs

    @property
    def precondition_accuracy(self) -> float | None:
        """D2 判定正确率：逐条前置条件的判定结论与标注一致。"""
        pairs = self._precondition_pairs()
        return self._ratio(sum(1 for actual, expected in pairs if actual == expected), len(pairs))

    @property
    def precondition_choice_accuracy(self) -> float | None:
        """D2 选择正确率：yes / no 的取向（0.5 为界）与标注一致。"""
        choices: list[tuple[bool, bool]] = []
        for outcome in self.outcomes:
            expected = outcome.expected_preconditions
            if expected is None:
                continue
            choices += [
                (prob >= 0.5, want)
                for prob, want in zip(outcome.precondition_probs, expected, strict=True)
            ]
        return self._ratio(sum(1 for actual, want in choices if actual == want), len(choices))

    @property
    def end_to_end_accuracy(self) -> float | None:
        """端到端正确率：D1 和 D2 的结论都对，这条请求才会走对路径。"""
        return self._ratio(sum(1 for o in self.outcomes if o.end_to_end_ok), len(self.outcomes))

    @property
    def cases(self) -> int:
        return len(self.outcomes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "cases": self.cases,
            "match_accuracy": self.match_accuracy,
            "decision_accuracy": self.decision_accuracy,
            "precondition_accuracy": self.precondition_accuracy,
            "precondition_choice_accuracy": self.precondition_choice_accuracy,
            "end_to_end_accuracy": self.end_to_end_accuracy,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "latency_ms": self.latency_ms,
            "avg_latency_ms": self.latency_ms / self.calls if self.calls else None,
            "degraded": self.degraded,
        }


@dataclass(frozen=True)
class ExperimentReport:
    repeats: int
    arms: tuple[ArmResult, ...]
    details: tuple[CaseOutcome, ...]
    models: tuple[str, ...]
    ledger: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def arm(self, language: Language) -> ArmResult:
        for arm in self.arms:
            if arm.language == language:
                return arm
        raise KeyError(language)

    def to_dict(self) -> dict[str, Any]:
        return {
            "repeats": self.repeats,
            "models": list(self.models),
            "ledger": self.ledger,
            "notes": list(self.notes),
            "arms": [arm.to_dict() for arm in self.arms],
            "details": [outcome.to_dict() for outcome in self.details],
        }


def run_experiment(
    decisions: DecisionClient,
    *,
    cases: Sequence[LanguageCase] = CASES,
    repeats: int = 1,
    ledger: str = "",
    request_prefix: str = "lang",
    on_case: Callable[[CaseOutcome], None] | None = None,
) -> ExperimentReport:
    """两种语言各跑一遍（或 `repeats` 遍），返回对比结果。"""
    if repeats < 1:
        raise ValueError("--repeat 至少为 1")
    points = decisions.points
    outcomes: list[CaseOutcome] = []
    models: list[str] = []
    stats: dict[str, dict[str, int]] = {
        language: {"calls": 0, "input_tokens": 0, "latency_ms": 0, "degraded": 0}
        for language in LANGUAGES
    }
    for repeat in range(1, repeats + 1):
        for language in LANGUAGES:
            for case in cases:
                meter = Meter()
                result = decisions.ask(
                    state_for(case, language, points),
                    questions_for(language),
                    request_id=f"{request_prefix}-{language}-r{repeat}-{case.id}",
                    meter=meter,
                )
                outcome = _outcome(case, language, repeat, result)
                outcomes.append(outcome)
                if on_case is not None:
                    on_case(outcome)
                cost = meter.snapshot(0)
                tally = stats[language]
                tally["calls"] += cost.jev_calls
                tally["input_tokens"] += cost.jev_input_tokens
                tally["latency_ms"] += cost.jev_ms
                tally["degraded"] += sum(1 for decision in result if decision.degraded)
                models += [decision.model_version for decision in result]
    return ExperimentReport(
        repeats=repeats,
        arms=tuple(_arm(language, outcomes, stats[language]) for language in LANGUAGES),
        details=tuple(outcomes),
        models=tuple(sorted(set(models))),
        ledger=ledger,
    )


def _outcome(
    case: LanguageCase,
    language: Language,
    repeat: int,
    decisions: Sequence[Decision],
) -> CaseOutcome:
    by_id = {decision.question.id: decision for decision in decisions}
    match = by_id["D1"]
    preconditions = [by_id[question_id] for question_id in _precondition_ids()]
    expected = case.preconditions
    passed = tuple(decision.passed for decision in preconditions)
    probs = tuple(decision.answer.winner_prob for decision in preconditions)
    # 快通道的接管条件与 D1 的 passed 不同：选中"以上都不匹配"就直接拒绝，
    # 不看把握够不够（`fast_path._select`）。所以"该不该接管"要按这条规则算。
    takes_over = match.answer.picked != NO_MATCH and match.passed
    return CaseOutcome(
        language=language,
        repeat=repeat,
        case_id=case.id,
        kind=case.kind,
        request=case.request(language),
        expected_pick=case.expected_pick(),
        picked=match.answer.picked,
        match_prob=match.answer.winner_prob,
        match_passed=match.passed,
        match_ok=match.answer.picked == case.expected_pick(),
        decision_ok=takes_over == case.match,
        precondition_passed=passed,
        precondition_probs=probs,
        expected_preconditions=expected,
        precondition_ok=None if expected is None else passed == expected,
        degraded=any(decision.degraded for decision in decisions),
    )


def _precondition_ids() -> list[str]:
    return [f"D2.{SKILL_NAME}.{index}" for index in range(len(SKILL_EN.preconditions))]


def _arm(language: Language, outcomes: Sequence[CaseOutcome], stats: dict[str, int]) -> ArmResult:
    mine = [outcome for outcome in outcomes if outcome.language == language]
    return ArmResult(
        language=language,
        outcomes=tuple(mine),
        calls=stats["calls"],
        input_tokens=stats["input_tokens"],
        latency_ms=stats["latency_ms"],
        degraded=stats["degraded"],
    )


METRICS: tuple[tuple[str, str], ...] = (
    ("match_accuracy", "D1 选择正确率（选中项与标注一致）"),
    ("decision_accuracy", "D1 决策正确率（按阈值该不该接管）"),
    ("precondition_accuracy", "D2 判定正确率（逐条前置条件）"),
    ("precondition_choice_accuracy", "D2 选择正确率（yes / no 取向）"),
    ("end_to_end_accuracy", "端到端正确率（D1 与 D2 都判对）"),
)


def render_markdown(report: ExperimentReport) -> str:
    zh, en = report.arm("zh"), report.arm("en")
    lines = [
        "# 中英提问对比实验（ADR-0003）",
        "",
        f"- 请求 {len(CASES)} 条（普通 8、陷阱 4、前置不满足 4、缺参数 4），每种语言各问"
        f" {zh.cases} 次 · 重复 {report.repeats} 遍",
        f"- 模型：{', '.join(report.models) or '—'} · 账本：`{report.ledger or '—'}`",
        "- 两种语言只有语言不同：请求原文、技能说明、前置条件、问题文本、环境事实一一对应。",
        "",
        "| 指标 | 中文提问 | 英文提问 | 差（英 − 中） |",
        "| --- | --- | --- | --- |",
    ]
    for key, title in METRICS:
        zh_value = getattr(zh, key)
        en_value = getattr(en, key)
        delta = (
            "—"
            if zh_value is None or en_value is None
            else f"{(en_value - zh_value) * 100:+.1f} 个百分点"
        )
        lines.append(f"| {title} | {_pct(zh_value)} | {_pct(en_value)} | {delta} |")
    lines += [
        f"| 平均单次耗时 | {_ms_per_call(zh)} | {_ms_per_call(en)} | — |",
        f"| 调用次数 / 输入 token | {zh.calls} / {zh.input_tokens} "
        f"| {en.calls} / {en.input_tokens} | — |",
        "",
        "## 逐条明细",
        "",
        "| 重复 | 用例 | 类型 | 语言 | D1 选中 | 把握 | D1 判定 | D2 判定 | D2 把握 | 端到端 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for outcome in report.details:
        lines.append(
            f"| {outcome.repeat} | {outcome.case_id} | {outcome.kind} | {outcome.language} "
            f"| {outcome.picked} | {outcome.match_prob:.2f} "
            f"| {'对' if outcome.decision_ok else '错'} "
            f"| {_precondition_cell(outcome)} | {_prob_cell(outcome)} "
            f"| {'对' if outcome.end_to_end_ok else '错'} |"
        )
    lines += [
        "",
        "说明：D1 选择正确率看选中项；D1 决策正确率看阈值判定（陷阱请求判“不接管”才算对）；",
        "D2 只在普通、前置不满足、缺参数三类用例上判（陷阱请求本来就该被 D1 拦下，D2 不判）；",
        "端到端 = D1 判定与 D2 判定都对。",
    ]
    return "\n".join(lines) + "\n"


def _ms_per_call(arm: ArmResult) -> str:
    return f"{arm.latency_ms / arm.calls:.0f} ms" if arm.calls else "—"


def _precondition_cell(outcome: CaseOutcome) -> str:
    if outcome.expected_preconditions is None:
        return "不判"
    marks = "".join(
        "✓" if actual == expected else "✗"
        for actual, expected in zip(
            outcome.precondition_passed, outcome.expected_preconditions, strict=True
        )
    )
    yes = outcome.precondition_passed.count(True)
    return f"{marks}（{yes}/{len(outcome.precondition_passed)} yes）"


def _prob_cell(outcome: CaseOutcome) -> str:
    return " ".join(f"{prob:.2f}" for prob in outcome.precondition_probs)


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def write_experiment(report: ExperimentReport, out_dir: Path) -> tuple[Path, Path]:
    """写出 `language-experiment.md` 与 `.json`，返回两个路径。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    markdown = out_dir / "language-experiment.md"
    payload = out_dir / "language-experiment.json"
    markdown.write_text(render_markdown(report), encoding="utf-8")
    payload.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return markdown, payload


# ------------------------------------------------------------------ 命令行


def add_experiment_parser(commands: Any) -> None:
    experiment = commands.add_parser("experiment", help="实验：中英提问对比（ADR-0003）")
    sub = experiment.add_subparsers(dest="experiment_command", required=True)

    language = sub.add_parser(
        "language", help="同一批标注的 S1 请求分别以中文和英文提问 D1、D2，输出对比表"
    )
    language.add_argument("--repeat", type=int, default=1, help="整套跑几遍（默认 1）")
    language.add_argument(
        "--out", type=Path, help="输出目录（默认 runtime/experiments/language-<时间>）"
    )
    language.add_argument("--ledger", type=Path, help="账本文件（默认 <out>/ledger.sqlite）")
    language.add_argument("--decisions", type=Path, help="决策点配置文件（默认内置）")


def run_experiment_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    settings = Settings()
    try:
        jev = TypeSafeBackend.from_settings(settings)
    except DecisionError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out: Path = args.out or settings.runtime_dir / "experiments" / f"language-{stamp}"
    ledger_path: Path = args.ledger or out / "ledger.sqlite"
    decisions = DecisionClient(
        jev,
        points=DecisionPoints.load(args.decisions or settings.decisions_file),
        ledger=Ledger(ledger_path),
    )
    print(
        f"中英提问对比实验：{len(CASES)} 条请求 × {len(LANGUAGES)} 种语言 × {args.repeat} 遍"
        f" → {out}"
    )
    try:
        report = run_experiment(
            decisions, repeats=args.repeat, ledger=str(ledger_path), on_case=_print_outcome
        )
    finally:
        jev.close()
    markdown, payload = write_experiment(report, out)
    print()
    print(render_markdown(report))
    print(f"报告：{markdown}\n数据：{payload}")
    return 0


def _print_outcome(outcome: CaseOutcome) -> None:
    mark = "对" if outcome.end_to_end_ok else "错"
    print(
        f"  {outcome.language} r{outcome.repeat} {outcome.case_id}（{outcome.kind}）："
        f"D1 {outcome.picked} {outcome.match_prob:.2f} · "
        f"D2 {outcome.precondition_passed} · {mark}",
        flush=True,
    )
