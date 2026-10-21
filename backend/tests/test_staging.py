"""Tool SDK 宿主暂存模式与执行器 seam（ADR-0004）。

暂存模式下：只读工具照常执行；有副作用的工具只进暂存清单并返回成功回执，"写后读"
看不到写入效果；`commit` 按清单真正执行，`discard` 丢弃且外部状态不变。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from habit_agent.executor import SkillExecutor
from habit_agent.metering import Meter
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.tools_sdk import Tool, ToolHost

PARAMS = {"system": "客服系统", "status": "待处理", "category": "退款", "target_group": "二线组"}

WRITE_THEN_READ_SCRIPT = """
def run(params, sdk):
    before = sdk.call("list_tickets", system="客服系统", status="待处理", category="退款")
    first = before[0]["ticket_id"]
    receipt = sdk.call("update_ticket", ticket_id=first,
                       assignee_group=params["target_group"], status="处理中")
    notice = sdk.call("send_notice", recipient="qian.qiang@example.com",
                      subject="退款类工单分派通知", body="已分派 1 张")
    after = sdk.call("list_tickets", system="客服系统", status="待处理", category="退款")
    return {
        "summary": "Staged one update and one notice.",
        "before": [t["ticket_id"] for t in before],
        "after": [t["ticket_id"] for t in after],
        "receipt": receipt,
        "notice": notice,
    }
"""


@pytest.fixture
def s3(tmp_path: Path) -> S3Scenario:
    return S3Scenario.create(tmp_path / "s3")


def staging_host(s3: S3Scenario) -> ToolHost:
    return ToolHost(s3.tools(), meter=Meter(), staging=True)


def test_staged_write_is_invisible_to_later_reads(s3: S3Scenario) -> None:
    """执行器 seam：暂存模式下，写之后的读看不到写的效果（约束由此固定）。"""
    host = staging_host(s3)
    expected = s3.reference_plan(PARAMS).ticket_ids

    result = SkillExecutor().run(WRITE_THEN_READ_SCRIPT, PARAMS, host)

    assert result.ok, result.error
    assert result.output is not None
    assert result.output["before"] == expected
    # 暂存的 update 对之后的 list_tickets 不可见：读到的还是写入前的集合
    assert result.output["after"] == expected
    # 暂存时向脚本返回成功回执
    assert result.output["receipt"]["staged"] is True
    assert result.output["receipt"]["assignee_group"] == "二线组"
    assert result.output["notice"]["sent"] is True
    # 外部状态确实没有被改动
    assert all(t["assignee_group"] != "二线组" for t in s3.tickets())
    assert s3.notices() == []
    assert [effect.tool for effect in host.staged_effects] == ["update_ticket", "send_notice"]


def test_commit_applies_the_staged_effects_in_order(s3: S3Scenario) -> None:
    host = staging_host(s3)
    SkillExecutor().run(WRITE_THEN_READ_SCRIPT, PARAMS, host)
    staged = host.staged_effects

    results = host.commit()

    assert [r.ok for r in results] == [True, True]
    assert host.staged_effects == []
    ticket_id = staged[0].args["ticket_id"]
    ticket = next(t for t in s3.tickets() if t["ticket_id"] == ticket_id)
    assert ticket["assignee_group"] == "二线组" and ticket["status"] == "处理中"
    assert [n["recipient"] for n in s3.notices()] == ["qian.qiang@example.com"]


def test_commit_twice_does_not_repeat(s3: S3Scenario) -> None:
    host = staging_host(s3)
    SkillExecutor().run(WRITE_THEN_READ_SCRIPT, PARAMS, host)
    host.commit()

    assert host.commit() == []
    assert len(s3.notices()) == 1


def test_discard_drops_the_staged_effects(s3: S3Scenario) -> None:
    host = staging_host(s3)
    SkillExecutor().run(WRITE_THEN_READ_SCRIPT, PARAMS, host)

    dropped = host.discard()

    assert [effect.tool for effect in dropped] == ["update_ticket", "send_notice"]
    assert host.staged_effects == []
    assert all(t["assignee_group"] != "二线组" for t in s3.tickets())
    assert s3.notices() == []


def test_invalid_side_effect_call_is_not_staged(s3: S3Scenario) -> None:
    host = staging_host(s3)

    bad = host.call("update_ticket", {"ticket_id": "T9999", "status": "处理中"})
    good = host.call("update_ticket", {"ticket_id": "T1001", "status": "处理中"})

    assert bad.ok is False and "工单不存在" in (bad.error or "")
    assert good.ok is True
    assert [effect.args["ticket_id"] for effect in host.staged_effects] == ["T1001"]


def test_read_only_tools_execute_normally_in_staging_mode(s3: S3Scenario) -> None:
    host = staging_host(s3)

    tickets = host.call("list_tickets", {"category": "退款"})

    assert tickets.ok and len(tickets.output) > 0
    assert host.staged_effects == []


def test_direct_mode_executes_side_effects_immediately(s3: S3Scenario) -> None:
    """直接执行模式（慢通道、重放验证）不暂存：调用即生效。"""
    host = ToolHost(s3.tools(), meter=Meter())

    result = host.call("update_ticket", {"ticket_id": "T1001", "assignee_group": "二线组"})

    assert result.ok and result.output["assignee_group"] == "二线组"
    assert "staged" not in result.output
    assert host.staged_effects == []
    ticket = next(t for t in s3.tickets() if t["ticket_id"] == "T1001")
    assert ticket["assignee_group"] == "二线组"


def test_side_effect_tool_requires_a_preview() -> None:
    with pytest.raises(ValueError, match="preview"):
        Tool(
            name="bad",
            description="有副作用但没有预览",
            parameters={"type": "object", "properties": {}},
            func=lambda: None,
            side_effect=True,
        )
