"""场景插件接口。

每个场景提供请求模板、参数采样器、参考解法、检查器和 mock 工具；事实提供器、
环境变化操作由后续 ticket 加入同一接口。场景实例持有自己的 mock 数据。
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from habit_agent.tools_sdk import Tool

Params = Mapping[str, Any]
Verdict = Literal["pass", "fail"]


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
