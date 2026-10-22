"""`habit-agent ledger` 子命令：账本报告与阈值扫描（DESIGN 12；PRD 55、56）。

示例（在 backend/ 下）：
  uv run habit-agent ledger report --ledger ../runtime/cli/ledger.sqlite
  uv run habit-agent ledger sweep D1.skill.match --ledger ../runtime/cli/ledger.sqlite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from habit_agent.decision.analysis import (
    build_report,
    render_report,
    render_sweep,
    sweep,
    write_report,
)
from habit_agent.decision.ledger import Ledger
from habit_agent.settings import Settings

DEFAULT_LEDGER = ("cli", "ledger.sqlite")
"""`habit-agent run` 默认用的账本，相对 `runtime/`。"""


def add_ledger_parser(commands: Any) -> None:
    ledger = commands.add_parser("ledger", help="决策账本：按决策点报告、在历史上扫描阈值")
    sub = ledger.add_subparsers(dest="ledger_command", required=True)

    report = sub.add_parser("report", help="按决策点列出通过率、平均耗时和与真实结果的一致性")
    report.add_argument(
        "--ledger", type=Path, help="账本 SQLite 文件（默认 runtime/cli/ledger.sqlite）"
    )
    report.add_argument("--out", type=Path, help="把报告写成 <out>/ledger-report.md 和 .json")

    scan = sub.add_parser("sweep", help="在一个决策点的历史记录上扫描不同阈值")
    scan.add_argument("decision_id", help="决策点标识，如 D1.skill.match")
    scan.add_argument(
        "--ledger", type=Path, help="账本 SQLite 文件（默认 runtime/cli/ledger.sqlite）"
    )
    scan.add_argument(
        "--max-mismatch",
        type=float,
        default=0.02,
        help="可接受的误匹配率上限，用于挑推荐阈值（默认 0.02）",
    )
    scan.add_argument("--out", type=Path, help="把扫描结果写成 <out>/sweep-<决策点>.md 和 .json")


def run_ledger_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    settings = Settings()
    path: Path = args.ledger or settings.runtime_dir.joinpath(*DEFAULT_LEDGER)
    if not path.is_file():
        print(f"错误：账本文件不存在：{path}", file=sys.stderr)
        return 2
    entries = Ledger(path).entries()
    if args.ledger_command == "report":
        report = build_report(entries, path=str(path))
        text = render_report(report)
        print(text, end="")
        if args.out:
            md, payload = write_report(args.out / "ledger-report", text, report.to_dict())
            print(f"\n报告：{md}\n数据：{payload}")
        return 0

    result = sweep(entries, args.decision_id, max_mismatch=args.max_mismatch)
    if result.rows == 0:
        known = sorted({entry.decision_id for entry in entries})
        print(f"错误：账本里没有决策点 {args.decision_id}", file=sys.stderr)
        if known:
            print(f"账本里有：{', '.join(known)}", file=sys.stderr)
        return 2
    text = render_sweep(result)
    print(text, end="")
    if args.out:
        name = args.decision_id.replace(".", "-")
        md, payload = write_report(args.out / f"sweep-{name}", text, result.to_dict())
        print(f"\n报告：{md}\n数据：{payload}")
    return 0
