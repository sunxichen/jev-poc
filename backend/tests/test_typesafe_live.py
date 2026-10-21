"""TypeSafe 线上冒烟测试：需要 .env 中的 key，默认不运行（`pytest -m live`）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from habit_agent.decision import DecisionClient, DecisionPoints, Ledger
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.settings import Settings
from tests.support.record_typesafe import STATE, questions

pytestmark = pytest.mark.live


@pytest.fixture
def backend() -> TypeSafeBackend:
    settings = Settings()
    if not settings.typesafe_api_key:
        pytest.skip("未配置 TYPESAFE_API_KEY（值不打印）")
    return TypeSafeBackend.from_settings(settings)


def test_pinned_model_answers_every_primitive(backend: TypeSafeBackend, tmp_path: Path) -> None:
    decisions = DecisionClient(
        backend, points=DecisionPoints.load(), ledger=Ledger(tmp_path / "ledger.sqlite")
    )
    d5_question, d6_question, _ = questions()
    try:
        d5, d6 = decisions.ask(STATE, [d5_question, d6_question], request_id="live")
        reply = backend.answer(STATE, questions())
    finally:
        backend.close()

    assert d5.model_version == "jev-1.14.0"
    assert 0 <= d5.answer.probs["yes"] <= 1
    assert d6.answer.picked in (d6_question.options or {})
    assert sum(d6.answer.probs.values()) == pytest.approx(1, abs=0.02)
    assert d5.answer.latency_ms > 0
    entries = Ledger(tmp_path / "ledger.sqlite").entries()
    assert [e.decision_id for e in entries] == ["D5.trace.worth_distill", "D6.skill.dedup"]
    assert entries[0].backend == "typesafe" and (entries[0].input_tokens or 0) > 0
    effort = reply.answers["effort"]
    assert effort.score is not None and 0 <= effort.score <= 2
