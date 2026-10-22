"""规则解析：用代码从请求原文里确定格式固定的信息（DESIGN 5.1 第 2 步、7 节第 1 段）。

目前解析两类：月份（`2026年9月`、`2026-09`、`9月`、`九月`、`本月`、`上个月`）和文件夹名
（`contracts 文件夹` / `archive 目录` 这类写法，S2 的目录参数）。没写年份的月份按今天所在
的年份补全。月份结果统一为 `YYYY-MM`，按在请求中出现的顺序去重。
"""

from __future__ import annotations

import re
from datetime import date

_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

_YEAR_MONTH = re.compile(r"(?<!\d)(\d{4})\s*(?:年|-|/|\.)\s*(\d{1,2})(?!\d)\s*月?")
_MONTH_ONLY = re.compile(r"(?<![\d年\-/.])(\d{1,2})\s*月")
_CN_MONTH = re.compile(r"(十[一二]?|[一二三四五六七八九])月")
_RELATIVE = re.compile(r"(本月|这个月|当月|上个月|上月)")
_DIRECTORY = re.compile(r"([A-Za-z][A-Za-z0-9_\-/]*)\s*(?:文件夹|目录)")


def parse_months(text: str, today: date) -> list[str]:
    """请求里提到的全部月份（`YYYY-MM`），按出现位置排序并去重。"""
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []

    def add(match: re.Match[str], year: int, month: int) -> None:
        span = match.span()
        if any(start < span[1] and span[0] < end for start, end in taken):
            return
        taken.append(span)
        if 1 <= month <= 12:
            found.append((span[0], f"{year:04d}-{month:02d}"))

    for match in _YEAR_MONTH.finditer(text):
        add(match, int(match.group(1)), int(match.group(2)))
    for match in _MONTH_ONLY.finditer(text):
        add(match, today.year, int(match.group(1)))
    for match in _CN_MONTH.finditer(text):
        add(match, today.year, _cn_number(match.group(1)))
    for match in _RELATIVE.finditer(text):
        if match.group(1) in ("上个月", "上月"):
            year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        else:
            year, month = today.year, today.month
        add(match, year, month)

    months: list[str] = []
    for _, month in sorted(found):
        if month not in months:
            months.append(month)
    return months


def parse_directories(text: str) -> list[str]:
    """请求里提到的文件夹名：`contracts 文件夹`、`archive目录` 这类写法，按出现顺序去重。"""
    names: list[str] = []
    for match in _DIRECTORY.finditer(text):
        name = match.group(1).rstrip("/")
        if name and name not in names:
            names.append(name)
    return names


def parse_request(text: str, today: date) -> dict[str, str]:
    """规则预解析结果，放进 D1 / D2 的状态（帧字段 `parsed`）。没有解析出东西时为空。"""
    months = parse_months(text, today)
    return {"months": ", ".join(months)} if months else {}


def _cn_number(text: str) -> int:
    if text.startswith("十"):
        return 10 + _CN_DIGITS.get(text[1:], 0)
    return _CN_DIGITS[text]
