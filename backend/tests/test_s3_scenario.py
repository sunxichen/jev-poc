"""场景 seam（S3 工单处理）：参考解法、检查器（重复通知、派错工单）、事实提供器、
参数采样器，以及有副作用工具的暂存预览。"""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from habit_agent.scenarios import Outcome
from habit_agent.scenarios.s3_tickets import GROUPS, S3Scenario, Ticket
from habit_agent.tools_sdk import ToolError

TINY_TICKETS = [
    Ticket("T1", "客服系统", "退款问题：A", "退款", "待处理", None, "说明 A", "2026-09-01 10:00"),
    Ticket("T2", "客服系统", "退款问题：B", "退款", "待处理", None, "说明 B", "2026-09-02 10:00"),
    Ticket(
        "T3", "客服系统", "退款问题：C", "退款", "处理中", "一线组", "说明 C", "2026-09-03 10:00"
    ),
    Ticket("T4", "客服系统", "物流问题", "物流", "待处理", None, "说明 D", "2026-09-04 10:00"),
    Ticket("T5", "订单系统", "退款问题", "退款", "待处理", None, "说明 E", "2026-09-05 10:00"),
]
PARAMS: dict[str, Any] = {
    "system": "客服系统",
    "status": "待处理",
    "category": "退款",
    "target_group": "二线组",
}
LEADER_EMAIL = "qian.qiang@example.com"  # 二线组组长钱强
TODAY = date(2026, 10, 21)


@pytest.fixture
def tiny_s3(tmp_path: Path) -> S3Scenario:
    return S3Scenario.create(tmp_path / "s3", tickets=TINY_TICKETS)


def _tool(s3: S3Scenario, name: str) -> Any:
    return next(tool for tool in s3.tools() if tool.name == name).func


def _apply_reference(s3: S3Scenario, params: dict[str, Any]) -> None:
    """用真实工具执行参考解法的行动计划。"""
    plan = s3.reference_plan(params)
    update = _tool(s3, "update_ticket")
    for ticket_id in plan.ticket_ids:
        update(ticket_id=ticket_id, assignee_group=params["target_group"], status="处理中")
    _tool(s3, "send_notice")(
        recipient=plan.leader_email,
        subject=f"{params['category']}类工单分派通知",
        body=f"已将 {len(plan.ticket_ids)} 张工单分派给{params['target_group']}。",
    )


# ---------------------------------------------------------------- 参考解法与检查器


def test_reference_plan_uses_the_initial_snapshot(tiny_s3: S3Scenario) -> None:
    plan = tiny_s3.reference_plan(PARAMS)
    assert plan.ticket_ids == ["T1", "T2"]  # T3 是处理中，T5 在订单系统
    assert (plan.leader, plan.leader_email) == ("钱强", LEADER_EMAIL)

    solution = tiny_s3.reference_solution(PARAMS)
    assert "2 张" in (solution.answer or "") and "二线组" in (solution.answer or "")

    # 执行之后判卷依据不变
    _apply_reference(tiny_s3, PARAMS)
    assert tiny_s3.reference_plan(PARAMS).ticket_ids == ["T1", "T2"]


def test_checker_passes_after_reference_actions(tiny_s3: S3Scenario) -> None:
    _apply_reference(tiny_s3, PARAMS)

    result = tiny_s3.check(PARAMS, tiny_s3.reference_solution(PARAMS))

    assert result.passed, result.reasons
    ticket = {t["ticket_id"]: t for t in tiny_s3.tickets()}
    assert ticket["T1"]["assignee_group"] == "二线组" and ticket["T1"]["status"] == "处理中"
    assert ticket["T4"]["assignee_group"] is None  # 范围外的工单没动


def test_checker_accepts_assignment_without_a_status_change(tiny_s3: S3Scenario) -> None:
    """请求只说"分派"：改处理组即可，状态保持不变同样判 pass。"""
    update = _tool(tiny_s3, "update_ticket")
    update(ticket_id="T1", assignee_group="二线组")
    update(ticket_id="T2", assignee_group="二线组")
    _tool(tiny_s3, "send_notice")(
        recipient=LEADER_EMAIL, subject="退款类工单分派通知", body="已分派"
    )

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert result.passed, result.reasons


def test_checker_fails_when_a_ticket_is_not_assigned(tiny_s3: S3Scenario) -> None:
    _tool(tiny_s3, "update_ticket")(ticket_id="T1", assignee_group="二线组", status="处理中")
    _tool(tiny_s3, "send_notice")(
        recipient=LEADER_EMAIL, subject="退款类工单分派通知", body="已分派"
    )

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("T2" in reason and "二线组" in reason for reason in result.reasons)


def test_checker_fails_when_tickets_go_to_the_wrong_group(tiny_s3: S3Scenario) -> None:
    update = _tool(tiny_s3, "update_ticket")
    update(ticket_id="T1", assignee_group="售后组", status="处理中")
    update(ticket_id="T2", assignee_group="售后组", status="处理中")
    _tool(tiny_s3, "send_notice")(
        recipient=LEADER_EMAIL, subject="退款类工单分派通知", body="已分派"
    )

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("派错" not in reason and "售后组" in reason for reason in result.reasons)


def test_checker_fails_when_an_out_of_scope_ticket_is_assigned(tiny_s3: S3Scenario) -> None:
    _apply_reference(tiny_s3, PARAMS)
    _tool(tiny_s3, "update_ticket")(ticket_id="T4", assignee_group="二线组", status="处理中")

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("T4" in reason and "不在本次处理范围" in reason for reason in result.reasons)


def test_checker_fails_on_duplicate_notices(tiny_s3: S3Scenario) -> None:
    _apply_reference(tiny_s3, PARAMS)
    _tool(tiny_s3, "send_notice")(
        recipient=LEADER_EMAIL, subject="退款类工单分派通知", body="再发一次"
    )

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("重复通知" in reason and "2 次" in reason for reason in result.reasons)


def test_checker_fails_when_the_leader_is_not_notified(tiny_s3: S3Scenario) -> None:
    update = _tool(tiny_s3, "update_ticket")
    update(ticket_id="T1", assignee_group="二线组", status="处理中")
    update(ticket_id="T2", assignee_group="二线组", status="处理中")

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("没有通知" in reason for reason in result.reasons)


def test_checker_fails_when_notice_goes_to_a_non_leader_address(tiny_s3: S3Scenario) -> None:
    _apply_reference(tiny_s3, PARAMS)
    _tool(tiny_s3, "send_notice")(
        recipient="customer@example.com", subject="同步", body="工单已分派"
    )

    result = tiny_s3.check(PARAMS, Outcome(answer="x"))

    assert not result.passed
    assert any("发错了对象" in reason for reason in result.reasons)


def test_earlier_requests_do_not_break_later_checks(tiny_s3: S3Scenario) -> None:
    """同一个环境里先后处理两个目标组：第一次的合法结果不影响第二次判卷。"""
    _apply_reference(tiny_s3, PARAMS)
    assert tiny_s3.check(PARAMS, Outcome(answer=None)).passed

    second = {
        "system": "客服系统",
        "status": "待处理",
        "category": "物流",
        "target_group": "售后组",
    }
    _apply_reference(tiny_s3, second)
    assert tiny_s3.check(second, Outcome(answer=None)).passed
    assert tiny_s3.check(PARAMS, Outcome(answer=None)).passed  # 第一次的判卷仍然成立


# ---------------------------------------------------------------- 事实提供器


def test_fact_provider_reports_mentions_and_matching_count(tiny_s3: S3Scenario) -> None:
    text = "把客服系统里待处理的退款类工单分派给二线组，并通知组长"

    assert tiny_s3.facts(text, TODAY) == [
        "The request names exactly one system: 客服系统.",
        "The request names exactly one ticket status: 待处理.",
        "The request names exactly one ticket category: 退款.",
        "The request names exactly one target group: 二线组.",
        "There are currently 2 tickets with system 客服系统, status 待处理 and category 退款.",
    ]

    _apply_reference(tiny_s3, PARAMS)
    assert tiny_s3.facts(text, TODAY)[-1] == (
        "There are currently 0 tickets with system 客服系统, status 待处理 and category 退款."
    )


def test_fact_provider_handles_missing_and_multiple_mentions(tiny_s3: S3Scenario) -> None:
    assert tiny_s3.facts("请尽快处理工单", TODAY) == [
        "The request does not name a system.",
        "The request does not name a ticket status.",
        "The request does not name a ticket category.",
        "The request does not name a target group.",
    ]
    facts = tiny_s3.facts("对比客服系统和订单系统的退款工单", TODAY)
    assert facts[0] == "The request mentions 2 systems: 客服系统, 订单系统."
    # 状态和目标组都没提到，无法给出计数
    assert not any(fact.startswith("There are currently") for fact in facts)


# ---------------------------------------------------------------- 采样器与模板


def test_sampler_and_templates_are_reproducible_and_valid(s3: S3Scenario) -> None:
    def sample(seed: int) -> tuple[dict[str, str], str]:
        rng = random.Random(seed)
        params = s3.sample_params(rng)
        return params, s3.render_request(params, rng)

    assert sample(7) == sample(7)
    for seed in range(30):
        params, text = sample(seed)
        assert params["system"] in ("客服系统", "订单系统")
        assert params["status"] in ("待处理", "处理中")
        assert params["category"] in ("退款", "物流", "咨询", "投诉")
        assert params["target_group"] in [name for name, _, _ in GROUPS]
        for value in params.values():
            assert value in text
        # 每个采样到的组合在初始数据里都至少有一张工单
        assert s3.reference_plan(params).ticket_ids


@pytest.fixture
def s3(tmp_path: Path) -> S3Scenario:
    return S3Scenario.create(tmp_path / "s3")


# ---------------------------------------------------------------- 有副作用的工具


def test_update_and_notice_preview_validate_without_side_effects(tiny_s3: S3Scenario) -> None:
    update = next(t for t in tiny_s3.tools() if t.name == "update_ticket")
    notice = next(t for t in tiny_s3.tools() if t.name == "send_notice")
    assert update.side_effect and notice.side_effect

    previewed = update.preview(ticket_id="T1", assignee_group="二线组", status="处理中")
    assert "T1" in previewed.summary and "二线组" in previewed.summary
    assert previewed.output["staged"] is True and previewed.output["assignee_group"] == "二线组"
    assert tiny_s3.tickets()[0]["assignee_group"] is None  # 预览不改动状态

    previewed_notice = notice.preview(recipient=LEADER_EMAIL, subject="s", body="b")
    assert LEADER_EMAIL in previewed_notice.summary
    assert tiny_s3.notices() == []

    with pytest.raises(ToolError, match="工单不存在"):
        update.preview(ticket_id="T999", status="处理中")
    with pytest.raises(ToolError, match="处理组不存在"):
        update.preview(ticket_id="T1", assignee_group="不存在的组")
    with pytest.raises(ToolError, match="状态无效"):
        update.preview(ticket_id="T1", status="随便")
    with pytest.raises(ToolError, match="至少一个"):
        update.preview(ticket_id="T1")
    with pytest.raises(ToolError, match="邮箱"):
        notice.preview(recipient="钱强", subject="s", body="b")


def test_update_ticket_validates_before_writing(tiny_s3: S3Scenario) -> None:
    update = _tool(tiny_s3, "update_ticket")
    with pytest.raises(ToolError, match="工单不存在"):
        update(ticket_id="T999", status="处理中")
    assert all(t["status"] != "处理中" or t["ticket_id"] == "T3" for t in tiny_s3.tickets())


# ---------------------------------------------------------------- checkpoint


def test_checkpoint_restores_the_initial_state_inside_and_the_live_state_after(
    tiny_s3: S3Scenario,
) -> None:
    _apply_reference(tiny_s3, PARAMS)  # 真实状态：T1、T2 已分派，1 条通知
    live_tickets = tiny_s3.tickets()
    live_notices = tiny_s3.notices()

    with tiny_s3.checkpoint():
        assignees = [t["assignee_group"] for t in tiny_s3.tickets()]
        assert assignees == [None, None, "一线组", None, None]
        assert tiny_s3.notices() == []
        _apply_reference(tiny_s3, PARAMS)  # 重放：在初始数据上再执行一次
        assert tiny_s3.check(PARAMS, Outcome(answer=None)).passed

    assert tiny_s3.tickets() == live_tickets
    assert tiny_s3.notices() == live_notices


def test_open_or_create_preserves_state_across_instances(tiny_s3: S3Scenario) -> None:
    """CLI 每次启动都重建场景：S3 用 open_or_create，之前的改动和通知要保留。"""
    _apply_reference(tiny_s3, PARAMS)

    reopened = S3Scenario.open_or_create(tiny_s3._workdir)

    by_id = {t["ticket_id"]: t for t in reopened.tickets()}
    assert by_id["T1"]["assignee_group"] == "二线组"  # 改动保留
    assert len(reopened.notices()) == 1  # 通知记录保留
    # 判卷快照以当前数据为准：已分派的工单不算"范围外被派错"
    assert reopened.reference_plan(PARAMS).ticket_ids == []

    rebuilt = S3Scenario.create(tiny_s3._workdir, tickets=TINY_TICKETS)
    assert rebuilt.tickets()[0]["assignee_group"] is None  # create 仍然重建


def test_env_changes_are_empty_and_unknown_ids_are_refused(tiny_s3: S3Scenario) -> None:
    assert tiny_s3.env_changes() == []
    with pytest.raises(KeyError):
        tiny_s3.apply_env_change("rename_anything")
