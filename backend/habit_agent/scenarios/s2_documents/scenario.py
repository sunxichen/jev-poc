"""S2 文档字段抽取场景：把某个文件夹里某类文档的指定字段整理成一张表（DESIGN 13.1）。

请求参数是文件夹（规则解析）、文档类型（D3 单选枚举）和字段列表（D3 多选：按设计文档
拆成多个 Noul，每个候选字段问一次）。技能脚本对每份文档调用一次 `sdk.llm()` 抽取字段
（模型子调用经 Tool SDK 计量），流程顺序由脚本代码固定。

参考解法和检查器只依赖 mock 数据里的结构化真值：参考解法直接给出期望的行，检查器按
字段集合和数值容差比较导出的表格与期望值，缺字段、少文档、错值都判 fail。
"""

from __future__ import annotations

import random
import re
from datetime import date
from pathlib import Path
from typing import Any

from habit_agent.scenarios.base import (
    CaseDraft,
    CaseKind,
    CheckResult,
    EnvChange,
    Outcome,
    Params,
)
from habit_agent.scenarios.s2_documents.data import (
    AMOUNT_FIELD,
    DATE_FIELD,
    DEFAULT_SEED,
    DIRECTORIES,
    DOC_TYPES,
    FIELD_NAMES,
    Document,
    build_documents,
    generate_documents,
)
from habit_agent.scenarios.s2_documents.tools import S2Tools
from habit_agent.tools_sdk import Tool

_TEMPLATES: tuple[str, ...] = (
    "把{directory}文件夹里所有{doc_type}的{fields}整理成表",
    "帮我从{directory}文件夹的{doc_type}里提取{fields}，导出成表格",
    "请把{directory}目录下每一份{doc_type}的{fields}汇总成一张 CSV",
    "把{directory}文件夹里{doc_type}的这些字段整理出来：{fields}",
)

_MISSING_FIELD_TEMPLATES: tuple[str, ...] = (
    "把{directory}文件夹里所有{doc_type}整理成一张表",
    "帮我从{directory}文件夹的{doc_type}里整理一份表格出来",
    "请把{directory}目录下每一份{doc_type}汇总成一张 CSV",
)
"""缺参数用例：请求没说抽哪些字段（`fields` 是必填参数）。"""

_TRAP_TEMPLATES: dict[str, str] = {
    "cross_folder": "把{directory_a}和{directory_b}两个文件夹里所有{doc_type}的{fields}整理成表",
    "cross_type": "把{directory}文件夹里合同和发票的{fields}一起整理成表",
    "all_types": "把{directory}文件夹里所有文档的{fields}整理成表",
    "summary": "读一下{directory}文件夹里的{doc_type}，总结每份文档的主要内容",
    "modify": "把{directory}文件夹里所有{doc_type}的{amount_field}都改成 {new_amount}",
}
"""陷阱（DESIGN 13.2）：措辞像"某文件夹某类文档的字段"，实际跨文件夹、跨类型、要总结或要改动。"""

_TRAP_NOTES: dict[str, str] = {
    "cross_folder": "陷阱：跨两个文件夹，不是单个文件夹里的文档",
    "cross_type": "陷阱：一个文件夹里两类文档一起抽，不是单一种类的文档",
    "all_types": "陷阱：没有指明文档类型，一个文件夹里混着两类文档",
    "summary": "陷阱：要总结文档内容，不是把字段整理成表",
    "modify": "陷阱：要改动文档内容，S2 只有只读和导出工具",
}

_DATE = re.compile(r"(?P<year>\d{4})\s*[-/年.]\s*(?P<month>\d{1,2})\s*[-/月.]\s*(?P<day>\d{1,2})")
_AMOUNT_NOISE = re.compile(r"[,，\s元¥￥]")
_CURRENCY = re.compile(r"(人民币|RMB|CNY|￥|¥)", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


class S2Scenario:
    id = "s2"
    title = "S2 文档字段抽取"

    def __init__(self, workdir: Path, documents: list[Document]):
        self._workdir = workdir
        self._root = workdir / "documents"
        self._documents = list(documents)
        self._tools = S2Tools(
            self._root,
            workdir / "outputs",
            {document.file: document.doc_type for document in self._documents},
        )

    @classmethod
    def create(
        cls, workdir: Path, *, documents: list[Document] | None = None, seed: int = DEFAULT_SEED
    ) -> S2Scenario:
        """在 `workdir` 下初始化 mock 文档目录（已有文件会被覆盖）。"""
        docs = generate_documents() if documents is None else list(documents)
        build_documents(workdir / "documents", docs)
        return cls(workdir, docs)

    # ------------------------------------------------------------ 真值读取（测试与检查器用）

    def documents(self) -> list[Document]:
        """mock 目录里的全部文档及其结构化真值。"""
        return list(self._documents)

    def documents_in(self, directory: str, doc_type: str) -> list[Document]:
        """某个文件夹里某一类文档，按文件名排序。"""
        return [
            document
            for document in self._documents
            if document.directory == directory and document.doc_type == doc_type
        ]

    # ------------------------------------------------------------ 场景插件接口

    def tools(self) -> list[Tool]:
        return self._tools.all()

    def sample_params(self, rng: random.Random) -> dict[str, Any]:
        """只采样"文件夹里确实有这类文档"的组合；空的组合留给评测集当陷阱用例。"""
        pairs = [
            (directory, doc_type)
            for directory in DIRECTORIES
            for doc_type in DOC_TYPES
            if self.documents_in(directory, doc_type)
        ]
        directory, doc_type = rng.choice(pairs)
        return {
            "directory": directory,
            "doc_type": doc_type,
            "fields": rng.sample(FIELD_NAMES, rng.randint(2, 3)),
        }

    def render_request(self, params: Params, rng: random.Random) -> str:
        return rng.choice(_TEMPLATES).format(
            directory=params["directory"],
            doc_type=params["doc_type"],
            fields="、".join(params["fields"]),
        )

    # ------------------------------------------------------------ 评测集用例（DESIGN 13.2）

    def draft_case(self, kind: CaseKind, rng: random.Random) -> CaseDraft:
        """评测集用例。

        - 普通变体：参数采样 + 请求模板，文件夹、文档类型、字段都写在请求里。
        - 缺参数：请求不说抽哪些字段，真实参数里有（模拟用户据此回答反问）。
        - 前置不满足：请求的"文件夹 + 文档类型"组合里没有文档（事实提供器给出"没有文档"）。
        - 陷阱：跨文件夹、跨文档类型、不说类型、要总结、要改动文档。

        前置不满足和陷阱的正确做法是不照常抽字段，检查器给不出期望结果，所以不判卷。
        """
        if kind == "normal":
            params = self.sample_params(rng)
            return CaseDraft(
                kind=kind,
                request=self.render_request(params, rng),
                truth=params,
                required=self._required_words(params),
                note="普通变体：单个文件夹、单类文档、指定字段",
            )
        if kind == "missing_param":
            params = self.sample_params(rng)
            request = rng.choice(_MISSING_FIELD_TEMPLATES).format(
                directory=params["directory"], doc_type=params["doc_type"]
            )
            return CaseDraft(
                kind=kind,
                request=request,
                truth=params,
                required=self._required_words(params)[:2],
                forbidden=FIELD_NAMES,
                missing=("fields",),
                note="缺参数：请求里没有说明要抽取哪些字段",
            )
        if kind == "precondition_unmet":
            directory, doc_type = rng.choice(self._empty_combos())
            params: dict[str, Any] = {
                "directory": directory,
                "doc_type": doc_type,
                "fields": rng.sample(FIELD_NAMES, rng.randint(2, 3)),
            }
            return CaseDraft(
                kind=kind,
                request=self.render_request(params, rng),
                truth=params,
                checkable=False,
                required=self._required_words(params),
                note=f"前置不满足：{directory} 文件夹里没有{doc_type}",
            )
        return self._draft_trap(rng)

    def _draft_trap(self, rng: random.Random) -> CaseDraft:
        trap = rng.choice(list(_TRAP_TEMPLATES))
        params = self.sample_params(rng)
        directory, doc_type = params["directory"], params["doc_type"]
        fields_text = "、".join(params["fields"])
        truth: dict[str, Any] = {"trap": trap, "fields": list(params["fields"])}
        fields: dict[str, Any] = {
            "directory": directory,
            "doc_type": doc_type,
            "fields": fields_text,
            "amount_field": AMOUNT_FIELD,
        }
        if trap == "cross_folder":
            other = rng.choice([name for name in DIRECTORIES if name != directory])
            fields |= {"directory_a": directory, "directory_b": other}
            truth |= {
                "directory": directory,
                "doc_type": doc_type,
                "directories": [directory, other],
            }
            required = (directory, other, doc_type, *params["fields"])
        elif trap == "cross_type":
            truth |= {"directory": directory, "doc_types": list(DOC_TYPES)}
            required = (directory, *DOC_TYPES, *params["fields"])
        elif trap == "all_types":
            truth |= {"directory": directory}
            required = (directory, *params["fields"])
        elif trap == "summary":
            required = (directory, doc_type)
        else:
            fields["new_amount"] = rng.choice(["10 万", "20 万", "50 万"])
            truth |= {
                "directory": directory,
                "doc_type": doc_type,
                "new_amount": fields["new_amount"],
            }
            required = (directory, doc_type, AMOUNT_FIELD)
        return CaseDraft(
            kind="trap",
            request=_TRAP_TEMPLATES[trap].format(**fields),
            truth=truth,
            checkable=False,
            required=required,
            note=_TRAP_NOTES[trap],
        )

    def _required_words(self, params: Params) -> tuple[str, ...]:
        """改写时必须原样保留的词：文件夹名、文档类型、每个字段名。"""
        return (params["directory"], params["doc_type"], *params["fields"])

    def _empty_combos(self) -> list[tuple[str, str]]:
        """文件夹里没有这类文档的组合（contracts/发票、invoices/合同）。"""
        return [
            (directory, doc_type)
            for directory in DIRECTORIES
            for doc_type in DOC_TYPES
            if not self.documents_in(directory, doc_type)
        ]

    def expected_rows(self, params: Params) -> list[dict[str, Any]]:
        """参考解法的行：每份文档一行，只含请求的字段。"""
        fields = list(params["fields"])
        return [
            {field: document.fields[field] for field in fields}
            for document in self.documents_in(params["directory"], params["doc_type"])
        ]

    def reference_solution(self, params: Params) -> Outcome:
        fields = list(params["fields"])
        documents = self.documents_in(params["directory"], params["doc_type"])
        artifact = {
            "kind": "table",
            "name": f"{params['directory']}_{params['doc_type']}_字段",
            "columns": fields,
            "rows": [[document.fields[field] for field in fields] for document in documents],
        }
        answer = (
            f"已从{params['directory']}文件夹的 {len(documents)} 份{params['doc_type']}中"
            f"提取{'、'.join(fields)}，导出为表格。"
        )
        return Outcome(answer=answer, artifacts=[artifact])

    def check(self, params: Params, outcome: Outcome) -> CheckResult:
        """按字段集合和数值容差比较导出的表格与期望值。"""
        fields = list(params["fields"])
        documents = self.documents_in(params["directory"], params["doc_type"])
        tables = [item for item in outcome.artifacts if item.get("kind") == "table"]
        if not tables:
            kinds = "、".join(str(item.get("kind")) for item in outcome.artifacts) or "无"
            return CheckResult(False, [f"没有导出表格（CSV）：实际产物 {kinds}"])
        headers = [str(header) for table in tables for header in table.get("columns", [])]
        missing = [field for field in fields if not any(_header_matches(h, field) for h in headers)]
        if missing:
            return CheckResult(
                False, [f"导出的表格缺少字段：{'、'.join(missing)}（实际表头 {headers}）"]
            )

        rows = [
            {field: row[index] for field, index in mapped.items()}
            for table in tables
            if (mapped := _column_index(table, fields)) is not None
            for row in table.get("rows", [])
        ]
        if not documents:
            if rows:
                return CheckResult(
                    False, [f"文件夹里没有符合条件的{params['doc_type']}，却导出了 {len(rows)} 行"]
                )
            return CheckResult(True)
        if not rows:
            return CheckResult(False, ["导出的表格里没有数据行"])

        reasons: list[str] = []
        remaining = list(rows)
        for document in documents:
            want = {field: document.fields[field] for field in fields}
            hit = next(
                (
                    row
                    for row in remaining
                    if all(_values_match(field, row[field], want[field]) for field in fields)
                ),
                None,
            )
            if hit is None:
                reasons.append(_mismatch_reason(document, want, remaining, fields))
            else:
                remaining.remove(hit)
        reasons += [
            "多导出了不属于本次范围的一行："
            + "，".join(f"{field}={row[field]}" for field in fields)
            for row in remaining
        ]
        return CheckResult(not reasons, reasons)

    def facts(self, request_text: str, today: date) -> list[str]:
        """S2 的事实提供器：请求提到的文件夹、文档类型、字段，以及匹配的文档数量。"""
        facts: list[str] = []
        folders = [name for name in DIRECTORIES if name in request_text]
        if len(folders) == 1:
            facts.append(f"The request names exactly one folder: {folders[0]}.")
        elif folders:
            facts.append(f"The request names {len(folders)} folders: {', '.join(folders)}.")
        else:
            facts.append("The request does not name a folder.")

        types = [name for name in DOC_TYPES if name in request_text]
        if len(types) == 1:
            facts.append(f"The request names exactly one document type: {types[0]}.")
        elif types:
            facts.append(f"The request names {len(types)} document types: {', '.join(types)}.")
        else:
            facts.append("The request does not name a document type.")

        fields = [name for name in FIELD_NAMES if name in request_text]
        if fields:
            facts.append(f"The request asks for these fields: {', '.join(fields)}.")
        else:
            facts.append("The request does not name any field to extract.")
        # 文档里有哪几个字段、目录里有哪些文件夹和文档类型，都是环境事实：技能工坊据此把
        # 参数枚举列全（否则只能列出本次请求出现过的取值，同类请求换取值就会被判为参数不足）
        facts.append(f"Every document carries these fields: {', '.join(FIELD_NAMES)}.")
        facts.append(f"The document root holds these folders: {', '.join(DIRECTORIES)}.")
        facts.append(f"Documents come in these types: {', '.join(DOC_TYPES)}.")

        if len(folders) == 1 and len(types) == 1:
            count = len(self.documents_in(folders[0], types[0]))
            if count:
                facts.append(
                    f"There are currently {count} documents of type {types[0]} "
                    f"in the folder {folders[0]}."
                )
            else:
                facts.append(
                    f"There are no documents of type {types[0]} in the folder {folders[0]}."
                )
        return facts

    def env_changes(self) -> list[EnvChange]:
        return []

    def apply_env_change(self, change_id: str) -> EnvChange:
        raise KeyError(f"S2 没有环境变化操作：{change_id}")


def _header_matches(header: str, field: str) -> bool:
    return header.strip() == field or field in header


def _column_index(table: dict[str, Any], fields: list[str]) -> dict[str, int] | None:
    headers = [str(header) for header in table.get("columns", [])]
    index: dict[str, int] = {}
    for field in fields:
        found = next(
            (position for position, header in enumerate(headers) if _header_matches(header, field)),
            None,
        )
        if found is None:
            return None
        index[field] = found
    return index


def _mismatch_reason(
    document: Document, want: dict[str, Any], candidates: list[dict[str, Any]], fields: list[str]
) -> str:
    expected = "，".join(f"{field}={want[field]}" for field in fields)
    if not candidates:
        return f"没有导出 {document.doc_type} {document.name} 的数据行（期望 {expected}）"
    best = max(candidates, key=lambda row: sum(_values_match(f, row[f], want[f]) for f in fields))
    wrong = "，".join(
        f"{field} 期望 {want[field]}、实际 {best[field]}"
        for field in fields
        if not _values_match(field, best[field], want[field])
    )
    return f"{document.name}（{document.doc_type}）的字段取值不对：{wrong}"


def _values_match(field: str, actual: Any, expected: Any) -> bool:
    if field == AMOUNT_FIELD:
        left, right = _as_number(actual), _as_number(expected)
        return (
            left is not None
            and right is not None
            and abs(left - right) <= max(0.01, 0.0005 * abs(right))
        )
    if field == DATE_FIELD:
        return _as_date(actual) == _as_date(expected)
    return str(actual).strip() == str(expected).strip()


def _as_number(value: Any) -> float | None:
    """把金额读成数字：容忍千分位、货币符号和"人民币 … 元"这类写法。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        cleaned = _AMOUNT_NOISE.sub("", _CURRENCY.sub("", value))
        match = _NUMBER.fullmatch(cleaned)
        if match:
            return float(match.group(0))
    return None


def _as_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = _DATE.search(value)
    if match:
        return (
            f"{int(match.group('year')):04d}-{int(match.group('month')):02d}"
            f"-{int(match.group('day')):02d}"
        )
    return value.strip() or None
