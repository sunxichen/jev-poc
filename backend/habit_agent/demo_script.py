"""剧本（CONTEXT：剧本、回合）：预先写好的演示步骤，由演示服务按顺序给出"下一步"。

剧本以 YAML 维护（默认是包内的 `demo_script.yaml`，可用 `Settings.demo_script_file` 换成
别的文件）。每个回合有若干步，每一步是三种之一：预填请求（request）、反问的预填回答
（answer）、环境操作（env）。这里只负责读取和校验；执行在 `demo_service.py`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_SCRIPT_FILE = Path(__file__).with_name("demo_script.yaml")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RequestStep(_Model):
    kind: Literal["request"]
    text: str = Field(min_length=1)
    scenario: str | None = None
    truth: dict[str, Any] | None = None
    """真实参数，只给检查器判卷用；决策后端和大模型看不到。"""
    note: str | None = None

    @model_validator(mode="after")
    def _truth_needs_scenario(self) -> RequestStep:
        if self.truth is not None and self.scenario is None:
            raise ValueError("给了 truth 就必须给出 scenario")
        return self


class AnswerStep(_Model):
    kind: Literal["answer"]
    text: str = Field(min_length=1)
    note: str | None = None


class EnvStep(_Model):
    kind: Literal["env"]
    scenario: str
    change: str
    """场景环境变化操作的 id，例如 S1 的 rename_amount。"""
    note: str | None = None


Step = Annotated[RequestStep | AnswerStep | EnvStep, Field(discriminator="kind")]


class Round(_Model):
    id: int
    title: str
    goal: str
    """这一回合观众应该看到什么（DESIGN 15 的右列）。"""
    steps: tuple[Step, ...] = Field(min_length=1)


class DemoScript(_Model):
    title: str
    rounds: tuple[Round, ...] = Field(min_length=1)

    def steps(self) -> list[tuple[Round, Step]]:
        """按执行顺序展开的全部步骤，每步带着它所属的回合。"""
        return [(round_, step) for round_ in self.rounds for step in round_.steps]


def load_demo_script(path: Path | None = None) -> DemoScript:
    data = yaml.safe_load((path or DEFAULT_SCRIPT_FILE).read_text(encoding="utf-8"))
    return DemoScript.model_validate(data)
