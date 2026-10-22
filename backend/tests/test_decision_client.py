"""决策客户端 seam：决策点配置、按帧组装状态、录制回放、账本写入。

决策后端用 `ScriptedDecisions` 替身，账本是临时目录下真实的 SQLite 文件。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from habit_agent.decision import (
    DecisionBackend,
    DecisionClient,
    DecisionConfigError,
    DecisionError,
    DecisionPoint,
    DecisionPoints,
    FieldSpec,
    Frame,
    Ledger,
    Question,
    RecordReplayBackend,
    assemble_state,
    merge_states,
)
from habit_agent.decision.points import DEFAULT_DECISIONS_FILE
from tests.support.fake_decisions import ScriptedDecisions, choice, noul
from tests.support.fake_llm import FakeClock

D5_QUESTION = Question(id="D5", point="D5", primitive="noul", text="Is it worth it?")
STATE = {"request": "统计华东区9月的销售额，做成表格", "tool_sequence": ["query_sql(sql)"]}


def client(
    tmp_path: Path, backend: DecisionBackend, points: DecisionPoints | None = None
) -> DecisionClient:
    return DecisionClient(
        backend,
        points=points or DecisionPoints.load(),
        ledger=Ledger(tmp_path / "ledger.sqlite"),
        clock=FakeClock(),
    )


def test_default_config_covers_every_decision_point() -> None:
    points = DecisionPoints.load()

    summary = {
        pid: (p.decision_id, p.mode, p.primitive, p.threshold) for pid, p in points.points.items()
    }

    assert summary == {
        "D1": ("D1.skill.match", "active", "choice", 0.80),
        "D2": ("D2.skill.precondition", "active", "noul", 0.40),
        "D3": ("D3.param.enum", "active", "choice", 0.75),
        "D4": ("D4.result.verify", "active", "noul", 0.65),
        "D5": ("D5.trace.worth_distill", "active", "noul", 0.60),
        "D6": ("D6.skill.dedup", "active", "choice", 0.70),
        "D7": ("D7.tool.admission", "active", "noul", 0.50),
    }
    assert set(points["D2"].frame.include) == {"request", "parsed", "facts"}
    assert set(points["D5"].frame.include) == {"request", "tool_sequence"}
    assert "tool_outputs" in {item.field for item in points["D5"].frame.exclude}
    assert all(item.reason for p in points.points.values() for item in p.frame.exclude)
    # D3 除单选 Choice 外还接受 Noul：多选枚举参数按设计文档拆成多个 Noul
    assert points["D3"].allowed_primitives == ("choice", "noul")


def test_state_has_only_declared_fields_truncated_as_declared() -> None:
    point = DecisionPoint(
        id="D1",
        name="skill.match",
        mode="active",
        primitive="choice",
        threshold=0.8,
        frame=Frame(
            include={
                "request": FieldSpec(max_chars=5),
                "tags": FieldSpec(max_items=2, max_chars_each=3),
                "parsed": FieldSpec(max_items=1),
                "skills": FieldSpec(max_items=5, field="name", max_chars_each=4),
                "absent": FieldSpec(max_chars=10),
            }
        ),
    )
    context = {
        "request": "统计华东区9月的销售额",
        "tags": ["abcdef", "xy", "dropped"],
        "parsed": {"month": "2026-09", "dept": "华东"},
        "skills": [{"name": "monthly_report", "script": "secret"}],
        "chat_history": ["上一轮的对话"],
        "tool_outputs": "很长的工具输出",
    }

    state = assemble_state(point, context)

    assert state == {
        "request": "统计华东区",
        "tags": ["abc", "xy"],
        "parsed": {"month": "2026-09"},
        "skills": ["mont"],
    }


def test_merged_state_is_the_union_of_frames() -> None:
    points = DecisionPoints.load()
    context = {"request": "请求", "parsed": {"month": "2026-09"}, "facts": ["事实"]}

    merged = merge_states(
        assemble_state(points["D1"], context), assemble_state(points["D2"], context)
    )

    assert merged == {"request": "请求", "parsed": {"month": "2026-09"}, "facts": ["事实"]}


def write_config(tmp_path: Path, edit: Callable[[dict[str, Any]], None]) -> Path:
    data = yaml.safe_load(DEFAULT_DECISIONS_FILE.read_text(encoding="utf-8"))
    edit(data)
    path = tmp_path / "decisions.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("key", "value"),
    [("mode", "sometimes"), ("primitive", "essay"), ("threshold", 1.5)],
)
def test_invalid_point_settings_are_rejected(tmp_path: Path, key: str, value: Any) -> None:
    path = write_config(tmp_path, lambda data: data["D1"].update({key: value}))

    with pytest.raises(DecisionConfigError, match=key):
        DecisionPoints.load(path)


def test_config_must_cover_d1_to_d7(tmp_path: Path) -> None:
    path = write_config(tmp_path, lambda data: data.pop("D2"))

    with pytest.raises(DecisionConfigError, match="缺少决策点 D2"):
        DecisionPoints.load(path)


def test_a_field_cannot_be_both_included_and_excluded(tmp_path: Path) -> None:
    def exclude_request(data: dict[str, Any]) -> None:
        data["D1"]["frame"]["exclude"].append({"field": "request", "reason": "试试"})

    with pytest.raises(DecisionConfigError, match="同时出现"):
        DecisionPoints.load(write_config(tmp_path, exclude_request))


def test_threshold_decides_passed_and_shadow_does_not_govern(tmp_path: Path) -> None:
    backend = ScriptedDecisions([{"D5": noul(0.6)}, {"D5": noul(0.59)}])
    shadow = client(tmp_path, backend, DecisionPoints.load().with_mode("D5", "shadow"))

    [at_threshold] = shadow.ask(STATE, [D5_QUESTION], request_id="req_0001")
    [below] = shadow.ask(STATE, [D5_QUESTION], request_id="req_0001")

    assert at_threshold.passed and not below.passed
    assert not at_threshold.governs
    assert [e.mode for e in Ledger(tmp_path / "ledger.sqlite").entries()] == ["shadow"] * 2


def test_question_must_match_the_point_primitive(tmp_path: Path) -> None:
    wrong = Question(id="D5", point="D5", primitive="choice", text="?", options={"a": None})

    with pytest.raises(ValueError, match="noul"):
        client(tmp_path, ScriptedDecisions()).ask(STATE, [wrong], request_id=None)


def test_replay_answers_the_same_state_and_questions_without_the_backend(
    tmp_path: Path,
) -> None:
    backend = ScriptedDecisions([{"D5": noul(0.8)}, {"D5": noul(0.3)}])
    recorded = RecordReplayBackend(backend, tmp_path / "recordings")
    decisions = client(tmp_path, recorded)

    [first] = decisions.ask(STATE, [D5_QUESTION], request_id="req_0001")
    [second] = decisions.ask(dict(STATE), [D5_QUESTION], request_id="req_0002")

    assert len(backend.calls) == 1
    assert (first.replayed, second.replayed) == (False, True)
    assert second.answer.probs == first.answer.probs == {"yes": 0.8}
    entries = Ledger(tmp_path / "ledger.sqlite").entries()
    assert [e.replayed for e in entries] == [False, True]
    assert entries[0].state_hash == entries[1].state_hash

    [changed] = decisions.ask({**STATE, "request": "别的请求"}, [D5_QUESTION], request_id=None)
    assert len(backend.calls) == 2
    assert not changed.replayed and changed.answer.probs == {"yes": 0.3}


def test_recordings_survive_on_disk_and_replay_only_refuses_misses(tmp_path: Path) -> None:
    RecordReplayBackend(ScriptedDecisions([{"D5": noul(0.8)}]), tmp_path / "recordings").answer(
        STATE, [D5_QUESTION]
    )
    offline = RecordReplayBackend(ScriptedDecisions([]), tmp_path / "recordings", replay_only=True)

    reply = offline.answer(STATE, [D5_QUESTION])

    assert reply.replayed and reply.answers["D5"].probs == {"yes": 0.8}
    with pytest.raises(DecisionError, match="回放"):
        offline.answer({"request": "没录过"}, [D5_QUESTION])


def test_changed_question_text_misses_the_recording(tmp_path: Path) -> None:
    backend = ScriptedDecisions([{"D6": choice("new", 0.9)}, {"D6": choice("new", 0.9)}])
    recorded = RecordReplayBackend(backend, tmp_path / "recordings")
    options = {"new": "Create a new skill", "discard": "Discard"}

    recorded.answer(STATE, [Question("D6", "D6", "choice", "How?", options)])
    recorded.answer(STATE, [Question("D6", "D6", "choice", "How?", {**options, "new": "New"})])

    assert len(backend.calls) == 2
