"""降级决策后端（`LLMJudgeBackend`）：大模型给出的概率分布的解析与容错。

大模型边界用 `ScriptedLLM` 替身，其余（问题的三种原语、归一化、错误处理）都是真实实现。
"""

from __future__ import annotations

import json

import pytest

from habit_agent.decision import DecisionError, LLMJudgeBackend, Question
from habit_agent.llm import ChatMessage, LLMError, ModelConfig
from tests.support.fake_llm import ScriptedLLM, answer

MODEL = ModelConfig(name="deepseek-flash")
NOUL = Question(id="D5", point="D5", primitive="noul", text="Is it worth it?")
CHOICE = Question(
    id="D1",
    point="D1",
    primitive="choice",
    text="Which skill?",
    options={"report": "Makes a report.", "none-of-the-above": "Nothing fits."},
)
SCORE = Question(
    id="D7", point="D7", primitive="score", text="How good?", levels=("bad", "ok", "good")
)
STATE = {"request": "统计华东区9月的销售额，做成表格"}


def judge(content: str) -> tuple[LLMJudgeBackend, ScriptedLLM]:
    llm = ScriptedLLM([answer(content)])
    return LLMJudgeBackend(llm, MODEL), llm


def test_answers_all_three_primitives_and_normalises_the_distributions() -> None:
    backend, llm = judge(
        json.dumps(
            {
                "D5": {"yes": 0.87},
                "D1": {"report": 2, "none-of-the-above": 1},
                "D7": {"0": 0.25, "1": 0.5, "2": 0.25},
            }
        )
    )

    reply = backend.answer(STATE, [NOUL, CHOICE, SCORE])

    assert reply.model == "deepseek-flash"
    assert reply.input_tokens == 1000
    assert reply.answers["D5"].probs == {"yes": 0.87}
    assert reply.answers["D5"].picked == "yes"
    # 2 : 1 归一化成 0.667 : 0.333
    assert reply.answers["D1"].probs["report"] == pytest.approx(2 / 3)
    assert reply.answers["D1"].probs["none-of-the-above"] == pytest.approx(1 / 3)
    assert reply.answers["D1"].picked == "report"
    # 期望分数 = 0*0.25 + 1*0.5 + 2*0.25
    assert reply.answers["D7"].probs == {"0": 0.25, "1": 0.5, "2": 0.25}
    assert reply.answers["D7"].score == 1.0
    assert reply.answers["D7"].picked is None
    assert backend.name == "llm_judge"
    assert backend.model_version == "deepseek-flash"
    # 问题文本、选项和状态原样交给模型（降级后端不自己组装状态）
    [request] = llm.requests
    prompt = json.loads(request.messages[1].content or "{}")
    assert prompt["state"] == STATE
    assert [item["id"] for item in prompt["questions"]] == ["D5", "D1", "D7"]
    assert prompt["questions"][1]["options"] == CHOICE.options
    assert prompt["questions"][2]["levels"] == ["bad", "ok", "good"]


def test_a_fenced_json_object_is_accepted() -> None:
    backend, _ = judge('```json\n{"D5": {"yes": 0.4}}\n```')

    reply = backend.answer(STATE, [NOUL])

    assert reply.answers["D5"].probs == {"yes": 0.4}
    assert reply.answers["D5"].picked == "no"  # 0.5 为界


def test_probabilities_are_clamped_to_the_unit_interval() -> None:
    backend, _ = judge(json.dumps({"D5": {"yes": 1.4}}))

    assert backend.answer(STATE, [NOUL]).answers["D5"].probs == {"yes": 1.0}


def test_broken_output_is_a_decision_error() -> None:
    backend, _ = judge("我觉得这次值得归纳。")

    with pytest.raises(DecisionError, match="不是 JSON 对象"):
        backend.answer(STATE, [NOUL])


def test_a_missing_or_impossible_answer_is_a_decision_error() -> None:
    with pytest.raises(DecisionError, match="没有回答问题 D5"):
        judge(json.dumps({"D1": {"report": 1}}))[0].answer(STATE, [NOUL])
    with pytest.raises(DecisionError, match="不是数字"):
        judge(json.dumps({"D5": {"yes": "很可能是"}}))[0].answer(STATE, [NOUL])
    with pytest.raises(DecisionError, match="概率全为 0"):
        judge(json.dumps({"D1": {"report": 0, "none-of-the-above": 0}}))[0].answer(STATE, [CHOICE])
    # 没有给出的选项按 0 处理，剩下的按比例摊平
    reply = judge(json.dumps({"D1": {"report": 3}}))[0].answer(STATE, [CHOICE])
    assert reply.answers["D1"].probs == {"report": 1.0, "none-of-the-above": 0.0}


def test_llm_failure_becomes_a_decision_error() -> None:
    def boom(messages: list[ChatMessage]) -> None:
        raise LLMError("连接超时")

    backend = LLMJudgeBackend(ScriptedLLM([boom]), MODEL)  # type: ignore[list-item]

    with pytest.raises(DecisionError, match="降级决策后端调用失败"):
        backend.answer(STATE, [NOUL])
