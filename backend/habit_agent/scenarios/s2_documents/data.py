"""S2 mock 数据：合同 / 发票文档目录，以及每份文档的结构化真值。

文档正文是自然语言（不是"字段名：取值"的清单），字段要靠模型从正文里抽取；结构化
真值（`Document.fields`）只给参考解法、检查器和测试用，技能脚本看不到它。

mock 文档根目录下有三个文件夹，`archive` 同时存放两类文档，所以"文件夹 + 文档类型"
才唯一确定一批文档；`contracts` 里只有合同、`invoices` 里只有发票，因此存在"某个
文件夹里没有某类文档"的组合（对应 S2 的前置条件不满足用例）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

DEFAULT_SEED = 20261021

FIELD_NAMES: tuple[str, ...] = ("甲方", "乙方", "编号", "金额", "日期")
"""字段列表参数的取值域（DESIGN 13.1：枚举多选，拆成多个 Noul）。"""

DOC_TYPES: tuple[str, ...] = ("合同", "发票")
DIRECTORIES: tuple[str, ...] = ("contracts", "archive", "invoices")

NUMBER_FIELD = "编号"
AMOUNT_FIELD = "金额"
DATE_FIELD = "日期"


class Document(NamedTuple):
    file: str
    """相对 mock 文档根目录的路径，如 contracts/HT-2026-001.md。"""
    directory: str
    doc_type: str
    fields: dict[str, Any]
    """结构化真值：参考解法与检查器的依据。"""
    text: str
    """文档正文（自然语言）。"""

    @property
    def name(self) -> str:
        return self.file.rsplit("/", 1)[-1]


# (目录, 类型, 编号, 甲方, 乙方, 金额, 日期)
_SPECS: tuple[tuple[str, str, str, str, str, float, str], ...] = (
    (
        "contracts",
        "合同",
        "HT-2026-001",
        "华东区采购中心",
        "上海恒远科技有限公司",
        128500.00,
        "2026-03-12",
    ),
    (
        "contracts",
        "合同",
        "HT-2026-002",
        "华南区采购中心",
        "广州启明自动化设备有限公司",
        76400.00,
        "2026-04-08",
    ),
    (
        "contracts",
        "合同",
        "HT-2026-003",
        "华北区采购中心",
        "北京博远信息技术有限公司",
        235800.00,
        "2026-05-21",
    ),
    (
        "contracts",
        "合同",
        "HT-2026-004",
        "华中区采购中心",
        "武汉长江机电有限公司",
        45200.50,
        "2026-06-02",
    ),
    (
        "contracts",
        "合同",
        "HT-2026-005",
        "西南区采购中心",
        "成都天府智能装备有限公司",
        189900.00,
        "2026-07-19",
    ),
    (
        "contracts",
        "合同",
        "HT-2026-006",
        "华东区采购中心",
        "苏州精工机械有限公司",
        32150.00,
        "2026-08-30",
    ),
    (
        "archive",
        "合同",
        "HT-2024-011",
        "华东区采购中心",
        "上海恒远科技有限公司",
        98600.00,
        "2024-02-15",
    ),
    (
        "archive",
        "合同",
        "HT-2024-012",
        "华南区采购中心",
        "广州启明自动化设备有限公司",
        54300.00,
        "2024-06-27",
    ),
    (
        "archive",
        "合同",
        "HT-2024-013",
        "华北区采购中心",
        "北京博远信息技术有限公司",
        150000.00,
        "2024-11-05",
    ),
    (
        "archive",
        "发票",
        "FP-2024-021",
        "华东区采购中心",
        "上海恒远科技有限公司",
        98600.00,
        "2024-02-20",
    ),
    (
        "archive",
        "发票",
        "FP-2024-022",
        "华南区采购中心",
        "广州启明自动化设备有限公司",
        54300.00,
        "2024-07-01",
    ),
    (
        "invoices",
        "发票",
        "FP-2026-101",
        "华东区采购中心",
        "上海恒远科技有限公司",
        128500.00,
        "2026-03-15",
    ),
    (
        "invoices",
        "发票",
        "FP-2026-102",
        "华南区采购中心",
        "广州启明自动化设备有限公司",
        76400.00,
        "2026-04-11",
    ),
    (
        "invoices",
        "发票",
        "FP-2026-103",
        "华北区采购中心",
        "北京博远信息技术有限公司",
        235800.00,
        "2026-05-25",
    ),
    (
        "invoices",
        "发票",
        "FP-2026-104",
        "华中区采购中心",
        "武汉长江机电有限公司",
        45200.50,
        "2026-06-06",
    ),
    (
        "invoices",
        "发票",
        "FP-2026-105",
        "西南区采购中心",
        "成都天府智能装备有限公司",
        189900.00,
        "2026-07-23",
    ),
)

_CONTRACT_TEMPLATES: tuple[str, ...] = (
    "{a}（甲方）与{b}（乙方）就工业自动化设备的采购事宜达成一致，于{date}签订编号为 "
    "{number} 的采购合同。合同总金额为人民币 {amount} 元。双方约定分两批交付，"
    "验收合格后三十日内结清款项。",
    "兹证明：甲方 {a} 与乙方 {b} 于{date}签订采购合同（编号 {number}），"
    "合同总金额人民币 {amount} 元，自双方盖章之日起生效，有效期两年。",
    "编号 {number} 的采购合同由甲方 {a} 与乙方 {b} 于{date}订立，"
    "合同总价款为人民币 {amount} 元。履约保证金按合同总价的百分之五计收，交付地点由甲方指定。",
)

_INVOICE_TEMPLATES: tuple[str, ...] = (
    "增值税专用发票：购买方 {a}，销售方 {b}，发票编号 {number}，开票日期 {date}，"
    "价税合计金额人民币 {amount} 元。货物名称：工业自动化设备配件。",
    "开票信息：购买方 {a} 收到销售方 {b} 开具的增值税专用发票，发票编号 {number}，"
    "开票日期为{date}，价税合计金额 {amount} 元。备注：款项已结清。",
)


def generate_documents() -> list[Document]:
    """默认的 16 份文档：contracts 6 份合同、archive 3 份合同 + 2 份发票、invoices 5 份发票。"""
    documents: list[Document] = []
    for index, (directory, doc_type, number, party_a, party_b, amount, date) in enumerate(_SPECS):
        fields: dict[str, Any] = {
            "甲方": party_a,
            "乙方": party_b,
            NUMBER_FIELD: number,
            AMOUNT_FIELD: amount,
            DATE_FIELD: date,
        }
        documents.append(
            Document(
                file=f"{directory}/{number}.md",
                directory=directory,
                doc_type=doc_type,
                fields=fields,
                text=_render(doc_type, index, fields),
            )
        )
    return documents


def _render(doc_type: str, index: int, fields: dict[str, Any]) -> str:
    templates = _CONTRACT_TEMPLATES if doc_type == "合同" else _INVOICE_TEMPLATES
    return templates[index % len(templates)].format(
        a=fields["甲方"],
        b=fields["乙方"],
        number=fields[NUMBER_FIELD],
        amount=f"{fields[AMOUNT_FIELD]:,.2f}",
        date=_date_cn(fields[DATE_FIELD]),
    )


def _date_cn(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{int(year)}年{int(month)}月{int(day)}日"


def build_documents(root: Path, documents: list[Document]) -> None:
    """把文档正文写到 `<root>/<目录>/<编号>.md`（已有文件会被覆盖）。"""
    for document in documents:
        path = root / document.file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(document.text + "\n", encoding="utf-8")
