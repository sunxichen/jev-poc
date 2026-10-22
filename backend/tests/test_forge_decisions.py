"""HabitAgent 主入口 seam：技能工坊入口的 D5（是否值得归纳）与 D6（新建 / 合并 / 丢弃）。

只替换大模型（`ScriptedLLM`）、决策后端（`ScriptedDecisions`）和时间；技能库、执行器、
S1 场景、决策客户端、帧组装和 SQLite 账本都用真实实现。
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from habit_agent.agent import Request
from habit_agent.decision import DecisionError, DecisionPoints, Question
from habit_agent.forge.gate import skill_summary
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import ScriptedDecisions, choice, choice_probs, noul
from tests.support.fake_llm import Step
from tests.support.fast_path_steps import no_match
from tests.support.harness import FIXED_NOW
from tests.support.s1_scripts import s1_cold_start_script
from tests.support.s1_skills import S1_SKILL_NAME, forge_reply, s1_skill, upgrade_reply

PARAMS: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=PARAMS)
SECOND: dict[str, Any] = {**PARAMS, "dept": "华南", "month": "2026-08"}
SECOND_REQUEST = Request(text="统计华南区8月的销售额，做成表格", scenario="s1", truth=SECOND)

TOOL_SEQUENCE = [
    "list_tables()",
    "describe_table(table)",
    "query_sql(sql)",
    "query_sql(sql)",
    "write_excel(filename, columns, rows)",
]


def commit_count(root: Path) -> int:
    completed = subprocess.run(
        ["git", "-C", str(root), "rev-list", "--all", "--count"],
        check=True,
        capture_output=True,
        text=True,
    )
    return int(completed.stdout.strip())


def test_low_d5_keeps_the_trace_out_of_the_library(harness_factory: HarnessFactory) -> None:
    decisions = ScriptedDecisions([{"D5": noul(0.2)}])
    harness = harness_factory(s1_cold_start_script(PARAMS), decisions=decisions)

    result = harness.agent.handle(REQUEST)

    assert result.check is not None and result.check.passed
    assert result.forge is not None
    assert result.forge.outcome == "not_worth"
    assert result.forge.attempts == []
    assert harness.library.is_empty()
    assert commit_count(harness.library.root) == 0
    assert harness.llm.remaining == 0  # 没有调用技能工坊模型
    assert decisions.remaining == 0
    assert decisions.questions_asked() == ["D5"]  # D5 不通过就不再问 D6

    [entry] = harness.ledger.entries()
    assert entry.decision_id == "D5.trace.worth_distill"
    assert entry.passed is False
    assert entry.probs == {"yes": 0.2}
    assert entry.threshold == 0.6
    assert (entry.request_id, entry.trace_id) == (result.request_id, result.trace.trace_id)

    types = harness.event_types()
    assert types[-3:] == ["forge_started", "decision_made", "forge_finished"]
    assert harness.events[-1].data["outcome"] == "not_worth"
    assert not {"skill_admitted", "skill_rejected"} & set(types)


def learned(harness_factory: HarnessFactory, second: list[Step], decisions: list[Any]) -> Any:
    """先让第一条请求归纳出 S1 技能（技能库为空时不问 D6），再准备第二条请求的脚本。

    第二条请求先经过快通道：D1 选"以上都不匹配"，回退到慢通道后才到技能工坊。
    """
    harness = harness_factory(
        s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))] + second,
        decisions=[{"D5": noul(0.9)}, no_match(), *decisions],
    )
    harness.agent.handle(REQUEST)
    assert harness.library.skill_names() == [S1_SKILL_NAME]
    return harness


def test_d6_is_not_asked_while_the_library_is_empty(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.outcome == "admitted"
    assert result.forge.review_reason is None
    assert harness.decisions.questions_asked() == ["D5"]
    assert [e.decision_id for e in harness.ledger.entries()] == ["D5.trace.worth_distill"]


def test_d5_and_d6_see_only_their_frame(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory, s1_cold_start_script(SECOND) + [forge_reply(s1_skill(SECOND))], []
    )

    harness.agent.handle(SECOND_REQUEST)

    _, _, d5_call, d6_call = harness.decisions.calls
    # D5 只看请求和步骤形状；D6 另外看到每个启用技能的摘要（用途、参数与取值范围、工具）
    expected_state = {"request": SECOND_REQUEST.text, "tool_sequence": TOOL_SEQUENCE}
    assert d5_call.state == expected_state
    assert d6_call.state == {
        **expected_state,
        "skills": [skill_summary(harness.library.get(S1_SKILL_NAME))],
    }
    [d6] = d6_call.questions
    assert d6.primitive == "choice"
    assert list(d6.options or {}) == ["new", f"merge:{S1_SKILL_NAME}", "discard"]
    assert d6.options is not None
    assert s1_skill(PARAMS)["when_to_use"] in (d6.options[f"merge:{S1_SKILL_NAME}"] or "")


def test_ledger_entry_has_every_design_field(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory, s1_cold_start_script(SECOND) + [forge_reply(s1_skill(SECOND))], []
    )

    result = harness.agent.handle(SECOND_REQUEST)

    d5 = harness.ledger.entries(decision_id="D5.trace.worth_distill")[1]
    [d6] = harness.ledger.entries(decision_id="D6.skill.dedup")
    assert d5.ts == FIXED_NOW.isoformat()
    assert (d5.request_id, d5.trace_id) == (result.request_id, result.trace.trace_id)
    assert (d5.decision_id, d6.decision_id) == ("D5.trace.worth_distill", "D6.skill.dedup")
    assert d5.call_id != d6.call_id
    assert (d5.mode, d5.backend, d5.model_version) == ("active", "fake", "fake-jev")
    assert (d5.degraded, d5.replayed) == (False, False)
    assert len(d5.state_hash) == 64
    assert d5.state_hash != d6.state_hash  # D6 的帧比 D5 多了 skills（已有技能的摘要）
    assert SECOND_REQUEST.text in d5.state_preview and "write_excel" in d5.state_preview
    assert d5.primitive == "noul" and d5.options is None
    assert d5.question.startswith("Does this task belong to a type")
    assert d6.primitive == "choice"
    assert set(d6.options) == {"new", f"merge:{S1_SKILL_NAME}", "discard"}
    assert d5.probs == {"yes": 0.9}
    assert d6.probs == {"new": 0.9, f"merge:{S1_SKILL_NAME}": 0.05, "discard": 0.05}
    assert (d5.picked, d6.picked) == ("yes", "new")
    assert (d5.threshold, d6.threshold) == (0.6, 0.7)
    assert d5.passed and d6.passed
    assert d5.latency_ms == 250  # Fake 后端每次调用声明的耗时
    assert d5.input_tokens == 300
    assert d6.raw == {
        "type": "choice",
        "choice": "new",
        "confidence": 0.9,
        "probabilities": {"new": 0.9, f"merge:{S1_SKILL_NAME}": 0.05, "discard": 0.05},
    }
    # 请求结束后用检查器结论回填（11）：这条请求检查 pass，所以 outcome 是 pass
    assert (d5.outcome, d5.outcome_reason, d5.outcome_ts) == (
        "pass",
        None,
        FIXED_NOW.isoformat(),
    )
    assert (d6.outcome, d6.outcome_ts) == ("pass", FIXED_NOW.isoformat())


def test_discard_from_d6_generates_no_skill(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        s1_cold_start_script(SECOND),
        [{"D5": noul(0.9)}, {"D6": choice("discard", 0.85)}],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.forge is not None
    assert result.forge.outcome == "discarded"
    assert harness.library.skill_names() == [S1_SKILL_NAME]
    assert commit_count(harness.library.root) == 1
    assert harness.llm.remaining == 0  # 没有调用技能工坊模型
    assert harness.decisions.remaining == 0
    d6 = harness.ledger.entries(decision_id="D6.skill.dedup")[0]
    assert (d6.picked, d6.passed) == ("discard", True)
    assert harness.events[-1].data["outcome"] == "discarded"
    assert "skill_admitted" not in harness.event_types()[-4:]


def test_unsure_d6_creates_a_new_skill_marked_for_review(harness_factory: HarnessFactory) -> None:
    harness = learned(
        harness_factory,
        s1_cold_start_script(SECOND) + [forge_reply(s1_skill(SECOND))],
        [
            {"D5": noul(0.9)},
            {"D6": choice_probs({"discard": 0.55, "new": 0.4, f"merge:{S1_SKILL_NAME}": 0.05})},
        ],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.forge is not None
    assert result.forge.outcome == "admitted"
    assert result.forge.review_reason is not None
    assert "D6" in result.forge.review_reason and "0.55" in result.forge.review_reason
    new_skill = f"{S1_SKILL_NAME}_2"
    assert harness.library.skill_names() == [S1_SKILL_NAME, new_skill]
    assert harness.library.meta(new_skill)["review"] == {
        "needed": True,
        "reason": result.forge.review_reason,
    }
    changelog = (harness.library.root / new_skill / "CHANGELOG.md").read_text("utf-8")
    assert "待复核" in changelog
    admitted = [e for e in harness.events if e.type == "skill_admitted"]
    assert [e.data["needs_review"] for e in admitted] == [False, True]
    d6 = harness.ledger.entries(decision_id="D6.skill.dedup")[0]
    assert d6.passed is False


def test_d6_sure_it_is_not_a_new_skill_takes_its_best_other_option(
    harness_factory: HarnessFactory,
) -> None:
    # 真实 Jev 对已被覆盖的请求常在"合并"和"丢弃"之间分票（如 discard 0.64 / merge 0.36 /
    # new 0.00）：哪项都不过阈值，但它很确定这不是新的一类任务，此时不该默认新建一个重复技能。
    harness = learned(
        harness_factory,
        s1_cold_start_script(SECOND),
        [
            {"D5": noul(0.9)},
            {"D6": choice_probs({"discard": 0.64, f"merge:{S1_SKILL_NAME}": 0.36, "new": 0.0})},
        ],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.forge is not None
    assert result.forge.outcome == "discarded"
    assert result.forge.review_reason is None
    assert harness.library.skill_names() == [S1_SKILL_NAME]
    assert harness.llm.remaining == 0 and harness.decisions.remaining == 0
    d6 = harness.ledger.entries(decision_id="D6.skill.dedup")[0]
    assert (d6.picked, d6.passed) == ("discard", False)


def test_confident_new_skill_is_not_marked_for_review(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.review_reason is None
    assert harness.library.meta(S1_SKILL_NAME)["review"] == {"needed": False, "reason": None}


def test_merge_upgrades_the_target_instead_of_creating_a_skill(
    harness_factory: HarnessFactory,
) -> None:
    merge = f"merge:{S1_SKILL_NAME}"
    harness = learned(
        harness_factory,
        [*s1_cold_start_script(SECOND), upgrade_reply(s1_skill(SECOND), pitfall="")],
        [{"D5": noul(0.9)}, {"D6": choice(merge, 0.8)}],
    )

    result = harness.agent.handle(SECOND_REQUEST)

    assert result.forge is not None
    assert (result.forge.operation, result.forge.outcome) == ("merge", "upgraded")
    assert result.forge.merge_target == S1_SKILL_NAME
    assert harness.library.skill_names() == [S1_SKILL_NAME]
    assert harness.library.get(S1_SKILL_NAME).version == 2
    assert commit_count(harness.library.root) == 2
    assert harness.llm.remaining == 0
    finished = harness.events[-1]
    assert (finished.data["outcome"], finished.data["merge_target"]) == (
        "upgraded",
        S1_SKILL_NAME,
    )


def test_shadow_d5_is_recorded_but_does_not_block(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))],
        decisions=[{"D5": noul(0.1)}],
        points=DecisionPoints.load().with_mode("D5", "shadow"),
    )

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.outcome == "admitted"
    d5 = harness.ledger.entries(decision_id="D5.trace.worth_distill")[0]
    assert (d5.mode, d5.passed) == ("shadow", False)


def test_off_points_are_not_asked(harness_factory: HarnessFactory) -> None:
    points = DecisionPoints.load().with_mode("D5", "off").with_mode("D6", "off")
    harness = harness_factory(
        s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))],
        decisions=ScriptedDecisions([]),
        points=points,
    )

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.outcome == "admitted"
    assert harness.decisions.calls == []
    assert harness.ledger.entries() == []


def test_jev_cost_is_counted_in_the_forge_not_the_request(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    assert result.cost.jev_calls == 0
    assert result.forge is not None
    assert (result.forge.cost.jev_calls, result.forge.cost.jev_input_tokens) == (1, 300)
    assert result.forge.cost.jev_ms == 250


def test_unavailable_backend_falls_back_to_new_with_review(
    harness_factory: HarnessFactory,
) -> None:
    def unavailable(state: Mapping[str, Any], questions: Sequence[Question]) -> Any:
        raise DecisionError("TypeSafe 调用失败：503")

    harness = harness_factory(
        s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))],
        decisions=ScriptedDecisions([unavailable]),
    )

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.outcome == "admitted"
    assert result.forge.review_reason is not None
    assert "决策后端不可用" in result.forge.review_reason
    assert harness.ledger.entries() == []
    decide = next(e for e in harness.events if e.type == "forge_step")
    assert (decide.data["stage"], decide.data["ok"]) == ("decide", False)
