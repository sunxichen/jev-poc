"""S2 文档字段抽取场景：mock 合同 / 发票目录、mock 工具、参考解法、检查器与事实提供器。"""

from habit_agent.scenarios.s2_documents.data import (
    AMOUNT_FIELD,
    DATE_FIELD,
    DIRECTORIES,
    DOC_TYPES,
    FIELD_NAMES,
    Document,
)
from habit_agent.scenarios.s2_documents.scenario import S2Scenario

__all__ = [
    "AMOUNT_FIELD",
    "DATE_FIELD",
    "DIRECTORIES",
    "DOC_TYPES",
    "FIELD_NAMES",
    "Document",
    "S2Scenario",
]
