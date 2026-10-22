"""S2 场景 seam：检查器、参考解法、参数采样器、事实提供器和 mock 工具。

期望值来自 mock 数据里的结构化真值和手写字面量，不在测试里复算实现逻辑。
"""

from __future__ import annotations

import random
from datetime import date
from typing import Any

import pytest

from habit_agent.scenarios.base import Outcome
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.scenarios.s2_documents.data import DIRECTORIES, DOC_TYPES, FIELD_NAMES
from habit_agent.tools_sdk import ToolError

CONTRACTS = {"directory": "contracts", "doc_type": "合同", "fields": ["甲方", "金额", "日期"]}
ARCHIVE_INVOICES = {"directory": "archive", "doc_type": "发票", "fields": ["编号", "金额"]}
EMPTY_COMBO = {"directory": "contracts", "doc_type": "发票", "fields": ["编号", "金额"]}

# contracts/合同 的结构化真值（手写字面量，来自 mock 文档）
CONTRACT_ROWS: list[list[Any]] = [
    ["华东区采购中心", 128500.00, "2026-03-12"],
    ["华南区采购中心", 76400.00, "2026-04-08"],
    ["华北区采购中心", 235800.00, "2026-05-21"],
    ["华中区采购中心", 45200.50, "2026-06-02"],
    ["西南区采购中心", 189900.00, "2026-07-19"],
    ["华东区采购中心", 32150.00, "2026-08-30"],
]


def exported(params: dict[str, Any], rows: list[list[Any]] | None = None) -> Outcome:
    """用给定（或参考）的行构造一份导出的 CSV 产物。"""
    columns = list(params["fields"])
    return Outcome(
        answer="导出完成",
        artifacts=[{"kind": "table", "name": "out", "columns": columns, "rows": rows or []}],
    )


def _tool(s2: S2Scenario, name: str) -> Any:
    return next(tool for tool in s2.tools() if tool.name == name)


def _cn_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{int(year)}年{int(month)}月{int(day)}日"


# ---------------------------------------------------------------- 检查器


@pytest.mark.parametrize("params", [CONTRACTS, ARCHIVE_INVOICES, EMPTY_COMBO])
def test_checker_passes_the_reference_solution(s2: S2Scenario, params: dict[str, Any]) -> None:
    result = s2.check(params, s2.reference_solution(params))

    assert result.passed, result.reasons
    assert result.verdict == "pass"


def test_checker_fails_when_a_field_is_missing(s2: S2Scenario) -> None:
    outcome = exported(CONTRACTS, [[row[0], row[2]] for row in CONTRACT_ROWS])
    outcome.artifacts[0]["columns"] = ["甲方", "日期"]

    result = s2.check(CONTRACTS, outcome)

    assert not result.passed
    assert any("缺少字段" in reason and "金额" in reason for reason in result.reasons), (
        result.reasons
    )


def test_checker_fails_on_a_wrong_value(s2: S2Scenario) -> None:
    rows = [list(row) for row in CONTRACT_ROWS]
    rows[2][1] = 235800.00 * 1.1

    result = s2.check(CONTRACTS, exported(CONTRACTS, rows))

    assert not result.passed
    assert any("HT-2026-003" in reason and "金额" in reason for reason in result.reasons), (
        result.reasons
    )


def test_checker_fails_when_a_document_is_missing(s2: S2Scenario) -> None:
    result = s2.check(CONTRACTS, exported(CONTRACTS, CONTRACT_ROWS[:-1]))

    assert not result.passed
    assert any("HT-2026-006" in reason for reason in result.reasons), result.reasons


def test_checker_fails_when_an_extra_row_is_exported(s2: S2Scenario) -> None:
    rows = [*CONTRACT_ROWS, ["某公司", 1.0, "2026-01-01"]]

    result = s2.check(CONTRACTS, exported(CONTRACTS, rows))

    assert not result.passed
    assert any("多导出" in reason for reason in result.reasons), result.reasons


def test_checker_fails_when_nothing_was_exported(s2: S2Scenario) -> None:
    result = s2.check(CONTRACTS, Outcome(answer="整理完成", artifacts=[]))

    assert not result.passed
    assert any("没有导出表格" in reason for reason in result.reasons), result.reasons


def test_checker_accepts_formatted_values(s2: S2Scenario) -> None:
    rows = [[row[0], f"¥{row[1]:,.2f} 元", _cn_date(row[2])] for row in CONTRACT_ROWS]

    result = s2.check(CONTRACTS, exported(CONTRACTS, rows))

    assert result.passed, result.reasons


def test_checker_accepts_the_currency_word_in_amounts(s2: S2Scenario) -> None:
    """技能脚本常常把正文里的金额原样导出（"人民币 128,500.00 元"），检查器要认得。"""
    rows = [[row[0], f"人民币 {row[1]:,.2f} 元", row[2]] for row in CONTRACT_ROWS]

    result = s2.check(CONTRACTS, exported(CONTRACTS, rows))

    assert result.passed, result.reasons


def test_checker_passes_when_the_folder_has_no_such_documents(s2: S2Scenario) -> None:
    result = s2.check(EMPTY_COMBO, exported(EMPTY_COMBO, []))

    assert result.passed, result.reasons


def test_checker_fails_when_rows_are_exported_for_an_empty_selection(s2: S2Scenario) -> None:
    result = s2.check(EMPTY_COMBO, exported(EMPTY_COMBO, [["HT-1", 1.0]]))

    assert not result.passed
    assert any("没有符合条件的" in reason for reason in result.reasons), result.reasons


# ---------------------------------------------------------------- 参考解法与采样器


def test_reference_solution_matches_the_mock_documents(s2: S2Scenario) -> None:
    outcome = s2.reference_solution(CONTRACTS)

    [artifact] = outcome.artifacts
    assert artifact["columns"] == ["甲方", "金额", "日期"]
    assert artifact["rows"] == CONTRACT_ROWS
    assert outcome.answer is not None and "6 份合同" in outcome.answer


def test_sampler_and_templates_are_reproducible_and_valid(s2: S2Scenario) -> None:
    def sample(seed: int) -> tuple[dict[str, Any], str]:
        rng = random.Random(seed)
        params = s2.sample_params(rng)
        return params, s2.render_request(params, rng)

    first, request = sample(7)
    assert (first, request) == sample(7)
    assert first["directory"] in DIRECTORIES and first["doc_type"] in DOC_TYPES
    assert 2 <= len(first["fields"]) <= 3
    assert all(field in FIELD_NAMES for field in first["fields"])
    # 采样的组合一定有文档，否则冷启动学不到技能
    assert s2.documents_in(first["directory"], first["doc_type"])
    assert first["directory"] in request and first["doc_type"] in request
    assert all(field in request for field in first["fields"])
    # 检查器对采样出来的请求也判 pass
    assert s2.check(first, s2.reference_solution(first)).passed


def test_fact_provider_reports_folder_type_fields_and_count(s2: S2Scenario) -> None:
    facts = s2.facts(
        "把contracts文件夹里所有合同的甲方、金额、日期整理成表", today=date(2026, 10, 21)
    )

    assert "The request names exactly one folder: contracts." in facts
    assert "The request names exactly one document type: 合同." in facts
    assert "The request asks for these fields: 甲方, 金额, 日期." in facts
    assert "Every document carries these fields: 甲方, 乙方, 编号, 金额, 日期." in facts
    assert "The document root holds these folders: contracts, archive, invoices." in facts
    assert "Documents come in these types: 合同, 发票." in facts
    assert "There are currently 6 documents of type 合同 in the folder contracts." in facts


def test_fact_provider_reports_the_empty_combination(s2: S2Scenario) -> None:
    facts = s2.facts("把contracts文件夹里所有发票的编号整理成表", today=date(2026, 10, 21))

    assert "There are no documents of type 发票 in the folder contracts." in facts


def test_fact_provider_notes_what_the_request_omits(s2: S2Scenario) -> None:
    facts = s2.facts("帮我整理一下文档", today=date(2026, 10, 21))

    assert "The request does not name a folder." in facts
    assert "The request does not name a document type." in facts
    assert "The request does not name any field to extract." in facts
    # 字段全集与环境事实无关，请求什么都没说时也照常给出
    assert "Every document carries these fields: 甲方, 乙方, 编号, 金额, 日期." in facts
    assert "The document root holds these folders: contracts, archive, invoices." in facts


# ---------------------------------------------------------------- mock 工具与数据


def test_document_texts_are_prose_carrying_the_field_values(s2: S2Scenario) -> None:
    for document in s2.documents():
        assert document.fields["编号"] in document.text
        assert document.fields["甲方"] in document.text
        assert document.fields["乙方"] in document.text
        assert f"{document.fields['金额']:,.2f}" in document.text
        # 正文不是"字段名：取值"的清单，字段必须由模型抽取
        assert "甲方：" not in document.text and "金额：" not in document.text


def test_list_files_and_read_file_follow_the_mock_directory(s2: S2Scenario) -> None:
    listing = _tool(s2, "list_files").func(directory="archive")

    assert listing["directory"] == "archive"
    assert [item["file"] for item in listing["files"]] == [
        "archive/FP-2024-021.md",
        "archive/FP-2024-022.md",
        "archive/HT-2024-011.md",
        "archive/HT-2024-012.md",
        "archive/HT-2024-013.md",
    ]
    assert [item["doc_type"] for item in listing["files"]] == [
        "发票",
        "发票",
        "合同",
        "合同",
        "合同",
    ]
    text = _tool(s2, "read_file").func(file="archive/HT-2024-011.md")["text"]
    assert "HT-2024-011" in text and "华东区采购中心" in text


def test_list_files_reports_unknown_folders(s2: S2Scenario) -> None:
    with pytest.raises(ToolError, match="文件夹不存在"):
        _tool(s2, "list_files").func(directory="nowhere")


def test_read_file_refuses_paths_outside_the_mock_directory(s2: S2Scenario) -> None:
    for path in ("../secrets.md", "/etc/passwd", "contracts/../../secrets.md"):
        with pytest.raises(ToolError, match="文档不存在"):
            _tool(s2, "read_file").func(file=path)


def test_write_csv_produces_a_table_artifact(s2: S2Scenario) -> None:
    returned = _tool(s2, "write_csv").func(
        filename="demo", columns=["甲方", "金额"], rows=[["华东区采购中心", 128500.0]]
    )

    artifact = returned.artifact
    assert artifact is not None
    assert artifact["kind"] == "table"
    assert artifact["columns"] == ["甲方", "金额"]
    assert artifact["rows"] == [["华东区采购中心", 128500.0]]
    assert artifact["path"].endswith("demo.csv")
    assert returned.output["rows"] == 1


def test_env_changes_are_not_supported(s2: S2Scenario) -> None:
    assert s2.env_changes() == []
    with pytest.raises(KeyError, match="S2 没有环境变化操作"):
        s2.apply_env_change("rename_amount")
