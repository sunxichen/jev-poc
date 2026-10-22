"""HabitAgent 主入口 seam：慢通道成功后，技能工坊归纳并入库（或丢弃）技能。

只替换大模型（`ScriptedLLM`，慢通道和技能工坊共用）和时间；技能脚本执行器、
技能库（含它自己的 git 仓库）、S1 场景和检查器都用真实实现。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from habit_agent.agent import Request
from habit_agent.forge.draft import parse_draft
from habit_agent.settings import AgentConfig
from tests.conftest import HarnessFactory
from tests.support.fake_decisions import noul
from tests.support.fake_llm import answer
from tests.support.fast_path_steps import no_match
from tests.support.harness import AgentHarness
from tests.support.s1_scripts import S1_COLD_START_STEPS, s1_cold_start_script
from tests.support.s1_skills import (
    FORGE_USAGE,
    S1_SKILL_NAME,
    S1_SKILL_SCRIPT,
    forge_reply,
    miscalculating_script,
    s1_skill,
)

PARAMS: dict[str, Any] = {
    "dept": "华东",
    "month": "2026-09",
    "metric": "销售额",
    "output_format": "表格",
}
REQUEST = Request(text="统计华东区9月的销售额，做成表格", scenario="s1", truth=PARAMS)

RAISING_SCRIPT = S1_SKILL_SCRIPT.replace('params["metric"]', 'params["indicator"]')
LOOPING_SCRIPT = S1_SKILL_SCRIPT.replace(
    "def ADJUST(value):\n    return value", "def ADJUST(value):\n    while True:\n        pass"
)


def git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )
    return completed.stdout.strip()


def commit_count(root: Path) -> int:
    return int(git(root, "rev-list", "--all", "--count"))


def forge_steps(harness: AgentHarness, attempt: int) -> list[str]:
    return [
        event.data["stage"]
        for event in harness.events
        if event.type == "forge_step" and event.data["attempt"] == attempt
    ]


def test_correct_skill_is_admitted_as_v1_active_with_one_commit(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    assert result.check is not None and result.check.passed
    assert result.forge is not None
    assert result.forge.outcome == "admitted"
    library = harness.library
    assert library.skill_names() == [S1_SKILL_NAME]
    skill = library.get(S1_SKILL_NAME)
    assert (skill.version, skill.status) == (1, "active")
    assert skill.when_to_use == s1_skill(PARAMS)["when_to_use"]
    assert skill.preconditions == tuple(s1_skill(PARAMS)["preconditions"])
    assert skill.script == S1_SKILL_SCRIPT
    assert skill.source_traces == (result.trace.trace_id,)
    [case] = skill.cases
    assert (case.params, case.truth, case.scenario) == (PARAMS, PARAMS, "s1")
    assert case.source_trace == result.trace.trace_id
    assert library.versions(S1_SKILL_NAME) == [1]
    assert library.read_version(S1_SKILL_NAME, 1) == skill
    assert [item.name for item in library.active_skills()] == [S1_SKILL_NAME]

    root = library.root
    assert (
        git(root, "log", "--format=%s")
        == f"admit {S1_SKILL_NAME} v1 (from {result.trace.trace_id})"
    )
    assert git(root, "status", "--porcelain") == ""
    assert result.forge.commit is not None
    assert result.forge.commit.sha == git(root, "rev-parse", "HEAD")
    committed = set(git(root, "show", "--name-only", "--format=", "HEAD").splitlines())
    assert {
        f"{S1_SKILL_NAME}/{name}"
        for name in (
            "SKILL.md",
            "params.schema.json",
            "run.py",
            "tests/cases.jsonl",
            "meta.json",
            "CHANGELOG.md",
            "versions/v1/SKILL.md",
            "versions/v1/run.py",
        )
    } <= committed


def test_skill_files_follow_design_layout(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    skill_dir = harness.library.root / S1_SKILL_NAME
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith(f'---\nname: "{S1_SKILL_NAME}"\nversion: 1\n')
    assert '  - "Does the request involve exactly one department?"\n' in skill_md
    assert 'status: "active"\n' in skill_md
    assert "## 做什么" in skill_md and "## 已知坑" in skill_md
    schema = json.loads((skill_dir / "params.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["dept"]["x-fill-by"] == "jev_choice"
    assert (skill_dir / "run.py").read_text(encoding="utf-8") == S1_SKILL_SCRIPT
    [case_line] = (skill_dir / "tests" / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    case = json.loads(case_line)
    assert case["params"] == PARAMS
    assert [artifact["kind"] for artifact in case["expected"]["artifacts"]] == ["table"]
    assert "path" not in case["expected"]["artifacts"][0]
    meta = json.loads((skill_dir / "meta.json").read_text(encoding="utf-8"))
    assert (meta["status"], meta["current_version"]) == ("active", 1)
    changelog = (skill_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## v1" in changelog and result.trace.trace_id in changelog


def test_forge_uses_forge_model_and_its_cost_is_kept_apart(
    harness_factory: HarnessFactory,
) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    forge_request = harness.llm.requests[S1_COLD_START_STEPS]
    assert forge_request.model.name == "deepseek-v4-pro"
    assert forge_request.model.thinking is True
    assert forge_request.tools == []
    prompt = forge_request.messages[-1].content or ""
    assert REQUEST.text in prompt
    assert "metric_definitions" in prompt  # 轨迹里工具输出的原文交给了工坊
    assert "when_to_use" in (forge_request.messages[0].content or "")

    assert result.cost.llm_calls == S1_COLD_START_STEPS
    assert result.forge is not None
    assert result.forge.cost.llm_calls == 1
    assert result.forge.cost.llm_tokens == FORGE_USAGE
    assert result.forge.cost.tool_calls == 2  # 重放：查数 + 导出


def test_forge_events_follow_the_request(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_reply(s1_skill(PARAMS))])

    result = harness.agent.handle(REQUEST)

    types = harness.event_types()
    assert types.index("metrics_updated") < types.index("forge_started")
    assert (
        types.index("forge_started") < types.index("skill_admitted") < types.index("forge_finished")
    )
    assert types[-1] == "forge_finished"
    assert "skill_rejected" not in types
    assert forge_steps(harness, 1) == ["generate", "validate", "ast_check", "replay"]
    assert all(e.data["ok"] for e in harness.events if e.type == "forge_step")
    admitted = next(e for e in harness.events if e.type == "skill_admitted")
    assert (admitted.data["name"], admitted.data["version"]) == (S1_SKILL_NAME, 1)
    finished = harness.events[-1]
    assert finished.data["outcome"] == "admitted"
    assert finished.data["cost"]["llm_calls"] == 1
    assert {event.data["request_id"] for event in harness.events} == {result.request_id}


def test_handle_returns_only_after_forge_finished(harness_factory: HarnessFactory) -> None:
    seen_during_forge: list[bool] = []

    def forge_step(messages: Any) -> Any:
        seen_during_forge.append(harness.library.is_empty())
        return forge_reply(s1_skill(PARAMS))

    harness = harness_factory(s1_cold_start_script(PARAMS) + [forge_step])

    result = harness.agent.handle(REQUEST)

    assert seen_during_forge == [True]
    assert harness.llm.remaining == 0
    assert result.forge is not None and result.forge.outcome == "admitted"
    assert harness.event_types()[-1] == "forge_finished"
    assert harness.library.skill_names() == [S1_SKILL_NAME]


def test_unverifiable_skill_is_rejected_after_two_retries(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(PARAMS)
        + [
            forge_reply(s1_skill(PARAMS, script=miscalculating_script(1.1))),
            forge_reply(s1_skill(PARAMS, script=RAISING_SCRIPT)),
            forge_reply(s1_skill(PARAMS, script=LOOPING_SCRIPT)),
        ],
        config=AgentConfig(script_timeout_seconds=0.5),
    )

    result = harness.agent.handle(REQUEST)

    assert result.check is not None and result.check.passed
    assert result.forge is not None
    assert result.forge.outcome == "rejected"
    assert result.forge.skill is None
    assert [len(attempt.errors) > 0 for attempt in result.forge.attempts] == [True] * 3
    assert "检查器" in result.forge.attempts[0].errors[0]
    assert "KeyError" in result.forge.attempts[1].errors[0]
    assert "timeout" in result.forge.attempts[2].errors[0]
    assert harness.llm.remaining == 0

    assert harness.library.is_empty()
    assert [path.name for path in harness.library.root.iterdir()] == [".git"]
    assert commit_count(harness.library.root) == 0

    types = harness.event_types()
    assert types.count("skill_rejected") == 1
    assert "skill_admitted" not in types
    assert types[-2:] == ["skill_rejected", "forge_finished"]
    rejected = next(e for e in harness.events if e.type == "skill_rejected")
    assert rejected.data["attempts"] == 3
    assert harness.events[-1].data["outcome"] == "rejected"
    assert [forge_steps(harness, n)[-1] for n in (1, 2, 3)] == ["replay"] * 3


def test_retry_carries_the_previous_errors(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(PARAMS)
        + [
            forge_reply(s1_skill(PARAMS, when_to_use="用户要统计单个部门某个月的指标。")),
            forge_reply(s1_skill(PARAMS, script="import os\n\n" + S1_SKILL_SCRIPT)),
            forge_reply(s1_skill(PARAMS)),
        ]
    )

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None
    assert result.forge.outcome == "admitted"
    assert [attempt.passed for attempt in result.forge.attempts] == [False, False, True]
    assert forge_steps(harness, 1) == ["generate", "validate"]
    assert forge_steps(harness, 2) == ["generate", "validate", "ast_check"]

    second, third = harness.llm.requests[S1_COLD_START_STEPS + 1 :]
    assert second.messages[-2].role == "assistant"
    assert "用户要统计" in (second.messages[-2].content or "")
    assert "when_to_use 必须用英文" in (second.messages[-1].content or "")
    assert "import os" in (third.messages[-1].content or "")
    assert harness.library.get(S1_SKILL_NAME).version == 1
    assert commit_count(harness.library.root) == 1


def test_unparseable_reply_counts_as_a_failed_attempt(harness_factory: HarnessFactory) -> None:
    harness = harness_factory(
        s1_cold_start_script(PARAMS)
        + [forge_reply("好的，技能如下：def run(params, sdk): ...")] * 3
    )

    result = harness.agent.handle(REQUEST)

    assert result.forge is not None and result.forge.outcome == "rejected"
    assert "JSON" in result.forge.attempts[0].errors[0]
    assert harness.library.is_empty()


def test_failed_or_unchecked_requests_are_not_distilled(harness_factory: HarnessFactory) -> None:
    harness = harness_factory([*s1_cold_start_script(PARAMS, value_override=1.0), answer("你好")])

    failed = harness.agent.handle(REQUEST)
    unchecked = harness.agent.handle(Request(text="你好"))

    assert failed.check is not None and not failed.check.passed
    assert failed.forge is None and unchecked.forge is None
    assert not any(event.type.startswith(("forge_", "skill_")) for event in harness.events)
    assert harness.llm.remaining == 0
    assert harness.library.is_empty()


def test_name_collision_gets_a_suffix(harness_factory: HarnessFactory) -> None:
    second = {**PARAMS, "dept": "华南", "metric": "订单数", "output_format": "图表"}
    harness = harness_factory(
        s1_cold_start_script(PARAMS)
        + [forge_reply(s1_skill(PARAMS))]
        + s1_cold_start_script(second)
        + [forge_reply(s1_skill(second))],
        decisions=[{"D5": noul(0.9)}, no_match()],
    )

    harness.agent.handle(REQUEST)
    result = harness.agent.handle(
        Request(text="请把华南部门9月的订单数整理成图表", scenario="s1", truth=second)
    )

    assert result.forge is not None and result.forge.skill is not None
    assert result.forge.skill.name == f"{S1_SKILL_NAME}_2"
    assert harness.library.skill_names() == [S1_SKILL_NAME, f"{S1_SKILL_NAME}_2"]
    assert commit_count(harness.library.root) == 2


# ---------------------------------------------------------------- 草稿校验的健壮性


def test_malformed_schema_in_a_draft_is_an_error_not_a_crash() -> None:
    """模型把 JSON Schema 的 type / x-fill-by 写成列表（合法 JSON）：判为草稿错误，不能抛异常。"""
    content = json.dumps(
        {
            "name": "monthly_dept_sales_table",
            "description": "Monthly metric for one department",
            "when_to_use": "Monthly metric for one department",
            "not_for": "Comparisons across departments",
            "preconditions": ["Is the sales table present?"],
            "params_schema": {
                "type": "object",
                "properties": {
                    "dept": {
                        "type": ["string", "null"],
                        "x-fill-by": ["jev_choice"],
                        "enum": ["华东"],
                    },
                },
                "required": ["dept"],
            },
            "script": "print('hi')",
            "case_params": {"dept": "华东"},
        }
    )

    draft, errors = parse_draft(content)

    assert draft is None
    assert any("type" in error for error in errors)
    assert any("x-fill-by" in error for error in errors)
