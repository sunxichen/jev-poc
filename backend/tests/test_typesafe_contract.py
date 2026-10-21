"""TypeSafe 适配器契约测试：用录制的真实响应回放，不联网。

录制文件由 `python -m tests.support.record_typesafe` 生成。回放时检查两件事：我们发出的
请求体与当时 TypeSafe 接受的请求体完全一致；响应被解析成预期的统一答案。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from habit_agent.decision import DecisionError
from habit_agent.decision.typesafe import JEV_MODEL, TypeSafeBackend
from tests.support.record_typesafe import STATE, questions

FIXTURE = Path(__file__).parent / "fixtures" / "typesafe" / "system_one.json"


def replay(exchange: dict[str, Any], sent: list[httpx2.Request]) -> httpx2.MockTransport:
    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(exchange["status"], json=exchange["response"])

    return httpx2.MockTransport(handle)


def test_system_one_round_trip_matches_recorded_contract() -> None:
    [exchange] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sent: list[httpx2.Request] = []
    backend = TypeSafeBackend(api_key="test-key", transport=replay(exchange, sent))

    reply = backend.answer(STATE, questions())

    [request] = sent
    assert str(request.url) == "https://api.typesafe.ai/v1/systemone"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content) == exchange["request"]
    assert exchange["request"]["model"] == JEV_MODEL == "jev-1.14.0"

    assert reply.model == "jev-1.14.0"
    assert reply.input_tokens == 574
    assert set(reply.answers) == {"D5", "D6", "effort"}
    d5, d6, effort = reply.answers["D5"], reply.answers["D6"], reply.answers["effort"]
    assert (d5.probs, d5.picked, d5.score) == ({"yes": 0.87}, "yes", None)
    assert d6.probs == {"new": 0.12, "merge:monthly_dept_metric_report": 0.65, "discard": 0.23}
    assert d6.picked == "merge:monthly_dept_metric_report"
    assert d6.raw["confidence"] == 0.48
    assert effort.score == 1.21
    assert effort.probs == {"0": 0.0, "1": 0.79, "2": 0.21}
    assert reply.raw == exchange["response"]


def test_http_error_raises_decision_error_without_the_key() -> None:
    def reject(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"error": {"message": "Invalid API key"}})

    backend = TypeSafeBackend(api_key="test-key", transport=httpx2.MockTransport(reject))

    with pytest.raises(DecisionError, match="401") as caught:
        backend.answer(STATE, questions())
    assert "test-key" not in str(caught.value)


def test_missing_key_is_rejected_before_any_call() -> None:
    with pytest.raises(DecisionError, match="TYPESAFE_API_KEY"):
        TypeSafeBackend(api_key="")
