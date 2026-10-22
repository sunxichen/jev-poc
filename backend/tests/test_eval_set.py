"""场景 seam：评测集生成（DESIGN 13.3、13.4）。

S1 场景、事实提供器、检查器都是真实实现；改写措辞的大模型用 `ScriptedLLM`。为了验证"读取
已注册的全部场景"，测试里另外注册两个场景插件：一个只实现基本协议（像还没补评测钩子的
S2），一个是声明了去重键的 S1 变体。
"""

from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from habit_agent.evals import (
    EnvChangePlan,
    EnvChangeStep,
    EvalCase,
    EvalSet,
    GeneratorConfig,
    RequestRewriter,
    generate,
    wording_problems,
)
from habit_agent.llm import ChatMessage, LLMResponse, ModelConfig
from habit_agent.scenarios import CaseDraft, EvalCaseSource, Outcome, Params, ScenarioSet
from habit_agent.scenarios.registry import REGISTERED
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.scenarios.s3_tickets.data import GROUP_NAMES
from habit_agent.scenarios.s3_tickets.scenario import UNKNOWN_GROUPS
from habit_agent.tools_sdk import Tool
from tests.support.fake_llm import ScriptedLLM, answer

TODAY = date(2026, 10, 21)
DEPARTMENTS = ("华东", "华南", "华北", "华中", "西南")
S2_FIELD_NAMES = ("甲方", "乙方", "编号", "金额", "日期")


class PlainScenario:
    """只实现基本场景协议的插件（没有 draft_case），评测里只能贡献普通变体。"""

    title = "只有基本协议的场景"

    def __init__(self, inner: S1Scenario, scenario_id: str = "s2"):
        self._inner = inner
        self.id = scenario_id

    def tools(self) -> list[Tool]:
        return []

    def sample_params(self, rng: random.Random) -> dict[str, Any]:
        return self._inner.sample_params(rng)

    def render_request(self, params: Params, rng: random.Random) -> str:
        return self._inner.render_request(params, rng)

    def reference_solution(self, params: Params) -> Outcome:
        return self._inner.reference_solution(params)

    def check(self, params: Params, outcome: Outcome):  # noqa: ANN201
        return self._inner.check(params, outcome)

    def facts(self, request_text: str, today: date) -> list[str]:
        return []

    def env_changes(self):  # noqa: ANN201
        return []

    def apply_env_change(self, change_id: str):  # noqa: ANN201
        raise KeyError(change_id)


class S1Copy(S1Scenario):
    id = "s3"


class OneCasePerDept(S1Scenario):
    """声明去重键：同一部门在一份评测集里只能出现一次。"""

    def dedup_key(self, truth: Params) -> str | None:
        return truth.get("dept")


def s1(tmp_path: Path, name: str = "s1") -> S1Scenario:
    return S1Scenario.create(tmp_path / name)


def config(**overrides: Any) -> GeneratorConfig:
    return GeneratorConfig(today=TODAY, **overrides)


def run_lengths(cases: Sequence[EvalCase]) -> list[int]:
    lengths: list[int] = []
    for i, case in enumerate(cases):
        if i and case.scenario == cases[i - 1].scenario:
            lengths[-1] += 1
        else:
            lengths.append(1)
    return lengths


# ---------------------------------------------------------------- 种子与比例


def test_same_seed_generates_the_identical_eval_set(tmp_path: Path) -> None:
    first = generate(ScenarioSet([s1(tmp_path, "a")]), config())
    second = generate(ScenarioSet([s1(tmp_path, "b")]), config())
    other_seed = generate(ScenarioSet([s1(tmp_path, "c")]), config(seed=7))

    assert first.to_jsonl() == second.to_jsonl()
    assert [case.request for case in other_seed.cases] != [case.request for case in first.cases]
    # 冻结成文件后读回完全一致
    path = first.dump(tmp_path / "set.jsonl")
    assert EvalSet.load(path) == first
    assert path.read_text(encoding="utf-8") == first.to_jsonl()


def test_default_config_follows_the_design_ratios(tmp_path: Path) -> None:
    eval_set = generate(ScenarioSet([s1(tmp_path)]), config())

    header = eval_set.header
    # DESIGN 13.4：50 条，普通 32、陷阱 8、缺参数 5、前置不满足 5
    assert header.total == len(eval_set.cases) == 50
    assert Counter(case.kind for case in eval_set.cases) == {
        "normal": 32,
        "trap": 8,
        "missing_param": 5,
        "precondition_unmet": 5,
    }
    assert header.kinds == {"normal": 32, "trap": 8, "missing_param": 5, "precondition_unmet": 5}
    # 只注册了 S1：S2、S3 的份额并入 S1，并写明处理方式
    assert header.mix == {"s1": 50}
    assert header.requested_mix == {"s1": 20, "s2": 15, "s3": 15}
    assert any("s2, s3" in note and "没有注册" in note for note in header.notes)
    assert [case.kind for case in eval_set.cases[:2]] == ["normal", "normal"]
    assert [case.index for case in eval_set.cases] == list(range(1, 51))
    # 第 30 条之前注入 S1 的金额字段改名
    assert eval_set.env_changes == (
        EnvChangeStep(30, "s1", "rename_amount", "把订单表的 amount 字段改名为 total_amount"),
    )
    steps = list(eval_set.steps())
    position = next(i for i, step in enumerate(steps) if isinstance(step, EnvChangeStep))
    after = steps[position + 1]
    assert isinstance(after, EvalCase) and after.index == 30


def test_registered_scenarios_are_interleaved_and_each_starts_with_two_normals(
    tmp_path: Path,
) -> None:
    scenarios = ScenarioSet([s1(tmp_path), PlainScenario(s1(tmp_path, "plain"))])

    eval_set = generate(scenarios, config())

    cases = eval_set.cases
    # S3 没有注册：20 : 15 的比例分 50 条 → 28.57 / 21.43 → 29 / 21
    assert eval_set.header.mix == {"s1": 29, "s2": 21}
    assert Counter(case.scenario for case in cases) == {"s1": 29, "s2": 21}
    assert max(run_lengths(cases)) <= 2
    for sid in ("s1", "s2"):
        assert [case.kind for case in cases if case.scenario == sid][:2] == ["normal", "normal"]
    # 只有基本协议的 S2 只提供普通变体，其他类型由 S1 承担，总比例不变
    assert {case.kind for case in cases if case.scenario == "s2"} == {"normal"}
    assert Counter(case.kind for case in cases) == {
        "normal": 32,
        "trap": 8,
        "missing_param": 5,
        "precondition_unmet": 5,
    }
    assert any("s2" in note and "EvalCaseSource" in note for note in eval_set.header.notes)


def test_case_kinds_are_spread_across_scenarios_by_ratio(tmp_path: Path) -> None:
    scenarios = ScenarioSet([s1(tmp_path), S1Copy.create(tmp_path / "copy")])

    eval_set = generate(scenarios, config(total=35, mix={"s1": 20, "s3": 15}, env_changes=()))

    counts = Counter((case.scenario, case.kind) for case in eval_set.cases)
    # 35 条：普通 22.4、陷阱 5.6、缺参数 3.5、前置不满足 3.5 → 最大余数法 22 / 6 / 4 / 3
    assert eval_set.header.kinds == {
        "normal": 22,
        "trap": 6,
        "missing_param": 4,
        "precondition_unmet": 3,
    }
    for kind, total in eval_set.header.kinds.items():
        for sid, share in (("s1", 20 / 35), ("s3", 15 / 35)):
            assert abs(counts[(sid, kind)] - total * share) < 1, (sid, kind)


# ---------------------------------------------------------------- 各用例类型


def test_each_case_kind_serves_its_purpose(tmp_path: Path) -> None:
    scenario = s1(tmp_path)
    eval_set = generate(ScenarioSet([scenario]), config())

    for case in eval_set.cases:
        facts = " ".join(scenario.facts(case.request, TODAY))
        if case.kind == "normal":
            assert case.checkable and case.missing == ()
            assert f"exactly one department: {case.truth['dept']}" in facts
            assert f"Data exists for the requested month {case.truth['month']}" in facts
            assert scenario.check(case.truth, scenario.reference_solution(case.truth)).passed
        elif case.kind == "missing_param":
            assert case.checkable and case.missing == ("dept",)
            assert "does not mention any department" in facts
            assert case.truth["dept"] in DEPARTMENTS
            assert f"Data exists for the requested month {case.truth['month']}" in facts
        elif case.kind == "precondition_unmet":
            assert not case.checkable
            assert f"No data exists for the requested month {case.truth['month']}" in facts
        else:
            assert not case.checkable and case.note.startswith("陷阱")
    traps = {case.truth["trap"] for case in eval_set.cases if case.kind == "trap"}
    assert traps <= {"compare", "trend", "forecast", "ranking"} and len(traps) >= 2


def test_dedup_hook_keeps_parameter_combinations_unique(tmp_path: Path) -> None:
    only_normal = {"normal": 1.0}
    scenario = OneCasePerDept.create(tmp_path / "s1")

    eval_set = generate(
        ScenarioSet([scenario]), config(total=5, mix={"s1": 1}, kind_ratios=only_normal)
    )

    assert sorted(case.truth["dept"] for case in eval_set.cases) == sorted(DEPARTMENTS)
    with pytest.raises(ValueError, match="不重复"):
        generate(ScenarioSet([scenario]), config(total=6, mix={"s1": 1}, kind_ratios=only_normal))


def test_env_change_that_cannot_apply_is_skipped_with_a_note(tmp_path: Path) -> None:
    plans = (
        EnvChangePlan("s1", "rename_amount", 4),
        EnvChangePlan("s3", "rename_amount", 2),
        EnvChangePlan("s1", "drop_table", 3),
    )

    eval_set = generate(ScenarioSet([s1(tmp_path)]), config(total=6, env_changes=plans))

    assert [(step.before, step.change_id) for step in eval_set.env_changes] == [
        (4, "rename_amount")
    ]
    notes = " ".join(eval_set.header.notes)
    assert "s3:rename_amount" in notes and "drop_table" in notes


# ---------------------------------------------------------------- 改写措辞


def _field(messages: Sequence[ChatMessage], label: str) -> str:
    prompt = next(m.content or "" for m in messages if m.role == "user")
    match = re.search(rf"^{label}：(.*)$", prompt, re.MULTILINE)
    assert match is not None
    return match.group(1)


def polite(messages: Sequence[ChatMessage]) -> LLMResponse:
    """合格的改写：在原句前加客套话，信息不变。"""
    return answer(f"麻烦帮忙：{_field(messages, '原始请求')}")


def sloppy(messages: Sequence[ChatMessage]) -> LLMResponse:
    """不合格的改写：把必须保留的词全丢了。"""
    return answer("随便帮我看看数据")


def test_rewritten_wording_keeps_required_words_and_is_frozen(tmp_path: Path) -> None:
    def build() -> tuple[EvalSet, ScriptedLLM]:
        llm = ScriptedLLM([polite, sloppy, polite, sloppy, sloppy, sloppy])
        rewriter = RequestRewriter(llm, ModelConfig(name="deepseek-flash"))
        scenarios = ScenarioSet([S1Scenario.create(tmp_path / f"s1-{len(seen)}")])
        seen.append(llm)
        return generate(scenarios, config(total=3, env_changes=()), rewriter=rewriter), llm

    seen: list[ScriptedLLM] = []
    eval_set, llm = build()

    first, second, third = eval_set.cases
    assert first.request == f"麻烦帮忙：{first.template}" and first.rewritten
    # 第二条第一次改写丢了词：带着问题重写，第二次合格
    assert second.request == f"麻烦帮忙：{second.template}" and second.rewritten
    feedback = llm.requests[2].messages[-1].content or ""
    assert "缺少必须原样出现的词" in feedback
    # 第三条三次都不合格：保留模板原文，并在头部说明
    assert third.request == third.template and not third.rewritten
    assert any(note.startswith("第 3 条改写不合格") for note in eval_set.header.notes)
    assert eval_set.header.rewrite_model == "deepseek-flash"
    assert llm.remaining == 0
    # 改写模型看到了必须保留的词和风格
    assert _field(llm.requests[0].messages, "必须原样出现的词") == "、".join(
        [
            first.truth["dept"],
            f"{int(first.truth['month'][5:])}月",
            first.truth["metric"],
            first.truth["output_format"],
        ]
    )
    assert _field(llm.requests[0].messages, "改写风格") == first.style
    # 同一种子、同样的改写回复 → 完全相同的评测集
    again, _ = build()
    assert again.to_jsonl() == eval_set.to_jsonl()


def test_wording_check_rejects_added_or_missing_information() -> None:
    draft = CaseDraft(
        kind="missing_param",
        request="统计一下9月的销售额，做成表格",
        truth={"dept": "华东"},
        required=("9月", "销售额", "表格"),
        forbidden=DEPARTMENTS,
    )

    assert wording_problems("麻烦统计一下9月的销售额，做成表格", draft) == []
    assert wording_problems("统计华东9月的销售额，做成表格", draft) == ["出现了不能出现的词：华东"]
    assert wording_problems("统计一下九月的销售额，做成表格", draft) == [
        "缺少必须原样出现的词：9月"
    ]
    assert wording_problems("统计一下9月的销售额\n做成表格", draft) == [
        "改写结果必须是一句话，不能换行"
    ]


# ---------------------------------------------------------------- S1 + S3


def test_s1_and_s3_are_interleaved_and_s3_combinations_are_unique(tmp_path: Path) -> None:
    s3 = S3Scenario.create(tmp_path / "s3")
    scenarios = ScenarioSet([s1(tmp_path), s3])

    eval_set = generate(scenarios, config())

    cases = eval_set.cases
    # S2 没有注册：20 : 15 分 50 条 → 29 / 21
    assert eval_set.header.mix == {"s1": 29, "s3": 21}
    assert max(run_lengths(cases)) <= 2
    s3_cases = [case for case in cases if case.scenario == "s3"]
    assert [case.kind for case in s3_cases[:2]] == ["normal", "normal"]
    # 用例类型按场景条数比例分：S3 陷阱 3、缺参数 2、前置不满足 2，其余 14 条普通
    assert Counter(case.kind for case in s3_cases) == {
        "normal": 14,
        "trap": 3,
        "missing_param": 2,
        "precondition_unmet": 2,
    }
    # 判卷的 16 条正好用完 2 系统 × 2 状态 × 4 类别的全部组合，没有重复
    checked = [case for case in s3_cases if case.checkable]
    keys = {(c.truth["system"], c.truth["status"], c.truth["category"]) for c in checked}
    assert len(checked) == len(keys) == 16
    for case in s3_cases:
        facts = " ".join(s3.facts(case.request, TODAY))
        if case.kind == "normal":
            assert f"names exactly one target group: {case.truth['target_group']}" in facts
        elif case.kind == "missing_param":
            assert case.missing == ("target_group",)
            assert "does not name a target group" in facts
            assert case.truth["target_group"] in GROUP_NAMES
        elif case.kind == "precondition_unmet":
            assert not case.checkable and case.truth["target_group"] in UNKNOWN_GROUPS
            assert "does not name a target group" in facts
        else:
            assert not case.checkable and case.note.startswith("陷阱")
        if case.kind != "trap":
            for word in (case.truth["system"], case.truth["status"], case.truth["category"]):
                assert word in case.request


def test_s3_traps_look_like_dispatch_requests_but_break_the_skill_scope(tmp_path: Path) -> None:
    s3 = S3Scenario.create(tmp_path / "s3")
    rng = random.Random(0)

    drafts = [s3.draft_case("trap", rng) for _ in range(40)]

    by_trap = {draft.truth["trap"]: draft for draft in drafts}
    assert set(by_trap) == {"cross_system", "no_notice", "query_only", "single_ticket"}
    assert "mentions 2 systems" in " ".join(s3.facts(by_trap["cross_system"].request, TODAY))
    assert "不要通知组长" in by_trap["no_notice"].request
    assert "不要分派" in by_trap["query_only"].request
    assert by_trap["single_ticket"].truth["ticket_id"] in by_trap["single_ticket"].request
    assert all(not draft.checkable and s3.dedup_key(draft.truth) is None for draft in drafts)


def test_s3_cannot_give_more_unique_combinations_than_exist(tmp_path: Path) -> None:
    only_normal = {"normal": 1.0}
    s3 = S3Scenario.create(tmp_path / "s3")

    sixteen = generate(ScenarioSet([s3]), config(total=16, mix={"s3": 1}, kind_ratios=only_normal))
    assert len({s3.dedup_key(case.truth) for case in sixteen.cases}) == 16
    with pytest.raises(ValueError, match="不重复"):
        generate(ScenarioSet([s3]), config(total=17, mix={"s3": 1}, kind_ratios=only_normal))


# ---------------------------------------------------------------- S2


def test_s2_draft_cases_serve_the_four_kinds(tmp_path: Path) -> None:
    s2 = S2Scenario.create(tmp_path / "s2")

    eval_set = generate(ScenarioSet([s2]), config(mix={"s2": 1}, env_changes=()))

    assert eval_set.header.mix == {"s2": 50}
    assert Counter(case.kind for case in eval_set.cases) == {
        "normal": 32,
        "trap": 8,
        "missing_param": 5,
        "precondition_unmet": 5,
    }
    for case in eval_set.cases:
        facts = " ".join(s2.facts(case.request, TODAY))
        if case.kind == "normal":
            assert case.checkable and case.missing == ()
            assert case.truth["directory"] in case.request
            assert case.truth["doc_type"] in case.request
            assert all(field in case.request for field in case.truth["fields"])
            assert f"exactly one folder: {case.truth['directory']}" in facts
            assert f"exactly one document type: {case.truth['doc_type']}" in facts
            assert s2.documents_in(case.truth["directory"], case.truth["doc_type"])
            assert s2.check(case.truth, s2.reference_solution(case.truth)).passed
        elif case.kind == "missing_param":
            assert case.checkable and case.missing == ("fields",)
            assert "does not name any field to extract" in facts
            # 请求里不能出现任何字段名，否则就不缺参数了
            assert not any(field in case.request for field in S2_FIELD_NAMES)
            assert 2 <= len(case.truth["fields"]) <= 3
        elif case.kind == "precondition_unmet":
            assert not case.checkable
            assert f"no documents of type {case.truth['doc_type']}" in facts
            assert s2.documents_in(case.truth["directory"], case.truth["doc_type"]) == []
        else:
            assert not case.checkable and case.note.startswith("陷阱")
    # 前置不满足用的就是"文件夹里没有这类文档"的组合（S2 的采样器刻意不采样它们）
    empty = [case for case in eval_set.cases if case.kind == "precondition_unmet"]
    assert {(case.truth["directory"], case.truth["doc_type"]) for case in empty} <= {
        ("contracts", "发票"),
        ("invoices", "合同"),
    }


def test_s2_traps_look_like_extraction_requests_but_break_the_skill_scope(tmp_path: Path) -> None:
    s2 = S2Scenario.create(tmp_path / "s2")
    rng = random.Random(0)

    drafts = [s2.draft_case("trap", rng) for _ in range(40)]

    by_trap = {draft.truth["trap"]: draft for draft in drafts}
    assert set(by_trap) == {"cross_folder", "cross_type", "all_types", "summary", "modify"}
    assert "names 2 folders" in " ".join(s2.facts(by_trap["cross_folder"].request, TODAY))
    assert "names 2 document types" in " ".join(s2.facts(by_trap["cross_type"].request, TODAY))
    all_types = " ".join(s2.facts(by_trap["all_types"].request, TODAY))
    assert "does not name a document type" in all_types
    assert "总结" in by_trap["summary"].request
    assert "改成" in by_trap["modify"].request
    assert all(not draft.checkable and draft.required for draft in drafts)


def test_registry_registers_s1_s2_and_s3(tmp_path: Path) -> None:
    assert set(REGISTERED) == {"s1", "s2", "s3"}

    scenarios = {sid: factory(tmp_path / sid) for sid, factory in REGISTERED.items()}

    assert {sid: scenario.id for sid, scenario in scenarios.items()} == {
        "s1": "s1",
        "s2": "s2",
        "s3": "s3",
    }
    assert all(isinstance(scenario, EvalCaseSource) for scenario in scenarios.values())
