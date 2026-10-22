"""已注册的场景：场景 id → 在指定目录下初始化一份全新 mock 数据的工厂。

评测运行为每一组、每一遍各自建一份场景数据；评测集生成器读取这里注册的全部场景。
新场景就绪后在这里加一行，评测就会自动纳入它。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from habit_agent.scenarios.base import Scenario
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.scenarios.s3_tickets import S3Scenario

ScenarioFactory = Callable[[Path], Scenario]

REGISTERED: Mapping[str, ScenarioFactory] = {
    "s1": S1Scenario.create,
    "s2": S2Scenario.create,
    "s3": S3Scenario.create,
}
