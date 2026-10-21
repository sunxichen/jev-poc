"""场景插件接口。

每个场景提供请求模板、参数采样器、参考解法、检查器、mock 工具、事实提供器和
环境变化操作。场景实例持有自己的 mock 数据。
"""

from __future__ import annotations

import contextlib
import random
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol, runtime_checkable

from habit_agent.tools_sdk import Tool

Params = Mapping[str, Any]
Verdict = Literal["pass", "fail"]

CaseKind = Literal["normal", "trap", "missing_param", "precondition_unmet"]
"""评测集里一条请求的用例类型（CONTEXT：用例类型）。环境变化不是请求，单独成行。"""

CASE_KINDS: tuple[CaseKind, ...] = ("normal", "trap", "missing_param", "precondition_unmet")


@dataclass
class Outcome:
    """一条请求的最终结果：给用户的回答和工具交出的产物。检查器只看这里。"""

    answer: str | None
    artifacts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"answer": self.answer, "artifacts": self.artifacts}


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> Verdict:
        return "pass" if self.passed else "fail"


@dataclass(frozen=True)
class EnvChange:
    """场景的一个环境变化操作（比如字段改名），用来演示和评测技能的修复。"""

    id: str
    title: str
    """中文，界面上显示的按钮文字。"""
    description: str
    applied: bool


class Scenario(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def title(self) -> str: ...

    def tools(self) -> list[Tool]: ...

    def sample_params(self, rng: random.Random) -> dict[str, Any]: ...

    def render_request(self, params: Params, rng: random.Random) -> str: ...

    def reference_solution(self, params: Params) -> Outcome: ...

    def check(self, params: Params, outcome: Outcome) -> CheckResult: ...

    def facts(self, request_text: str, today: date) -> list[str]:
        """事实提供器（ADR-0006）：只读，为一条请求产出环境事实（英文自然语言）。

        日期和数字的比较在这里由代码完成，结论交给 D2，Jev 不自己比较。
        """
        ...

    def env_changes(self) -> list[EnvChange]:
        """这个场景支持的环境变化操作，以及它们是否已经执行。"""
        ...

    def apply_env_change(self, change_id: str) -> EnvChange:
        """执行一个环境变化操作。已经执行过时不再改动；未知的 id 抛 KeyError。

        参考解法和检查器在变化后的环境里照常工作（期望值按新环境计算）。
        """
        ...


@runtime_checkable
class SupportsCheckpoint(Protocol):
    """有可变外部状态的场景（如 S3）实现它：重放验证在初始数据的快照上进行。

    checkpoint() 进入时把状态恢复到初始快照，退出时恢复原状。这样重放有副作用的
    技能脚本不会在真实环境里重复派单或重复通知。慢通道与快通道不使用它。
    """

    def checkpoint(self) -> AbstractContextManager[None]: ...


def scenario_checkpoint(scenario: Scenario) -> AbstractContextManager[None]:
    """场景支持 checkpoint 就用它隔离，否则是空操作（S1 的查询与导出无需隔离）。"""
    if isinstance(scenario, SupportsCheckpoint):
        return scenario.checkpoint()
    return contextlib.nullcontext()


@dataclass(frozen=True)
class CaseDraft:
    """场景为评测集起草的一条请求（改写措辞之前）。

    `truth` 是真实参数：模拟用户按它回答反问；`checkable` 为真时检查器按它判卷。陷阱、
    前置不满足这类"正确做法是不照常执行"的用例，场景检查器给不出期望结果时设为 False，
    评测只按路径统计它们。`required` / `forbidden` 约束改写：改写后的请求必须原样包含
    `required` 里的每个词、不能出现 `forbidden` 里的任何词（例如缺参数用例不能补出部门）。
    """

    kind: CaseKind
    request: str
    truth: dict[str, Any]
    checkable: bool = True
    required: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    """缺参数用例故意略去的参数名。"""
    note: str = ""
    """中文，说明这条用例特殊在哪里（给改写模型和报告看）。"""


@runtime_checkable
class EvalCaseSource(Protocol):
    """可选：场景能起草四种用例类型的请求。

    没有实现它的场景只能贡献普通变体（用 `sample_params` + `render_request`），它在
    陷阱、缺参数、前置不满足上的份额由其他场景承担。
    """

    def draft_case(self, kind: CaseKind, rng: random.Random) -> CaseDraft: ...


@runtime_checkable
class SupportsDedupKey(Protocol):
    """可选：场景声明哪些真实参数组合在同一份评测集里不能重复出现。

    返回 None 表示这条用例不参与去重。例如 S3 的检查器把同一目标组的第二次通知判为重复
    通知，所以同一（系统, 状态, 类别）组合只能出现一次。
    """

    def dedup_key(self, truth: Params) -> str | None: ...


class ScenarioSet:
    """一次运行中注册的全部场景。慢通道拿到所有场景的工具，检查器按场景 id 选取。"""

    def __init__(self, scenarios: Iterable[Scenario]):
        self._scenarios: dict[str, Scenario] = {}
        for scenario in scenarios:
            if scenario.id in self._scenarios:
                raise ValueError(f"场景 id 重复：{scenario.id}")
            self._scenarios[scenario.id] = scenario

    def __iter__(self) -> Iterator[Scenario]:
        return iter(self._scenarios.values())

    def get(self, scenario_id: str) -> Scenario:
        try:
            return self._scenarios[scenario_id]
        except KeyError:
            raise KeyError(f"未注册的场景：{scenario_id}") from None

    def tools(self) -> list[Tool]:
        return [tool for scenario in self for tool in scenario.tools()]

    def facts(self, request_text: str, today: date) -> list[str]:
        """每条请求运行一次全部场景的事实提供器，结果供所有技能的 D2 共用。"""
        return [fact for scenario in self for fact in scenario.facts(request_text, today)]
