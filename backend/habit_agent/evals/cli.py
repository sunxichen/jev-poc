"""`habit-agent eval` 子命令：生成评测集、运行两组、输出报告。

示例（在 backend/ 下）：
  # 生成默认评测集（50 条，S1/S2/S3 = 20/15/15，未注册的场景按比例重新分配）
  uv run habit-agent eval generate
  # 只生成 S1 的 10 条小评测集，第 6 条之前改名金额字段，不调用大模型改写
  uv run habit-agent eval generate --name s1-smoke --total 10 --mix s1=1 \\
      --env-change s1:rename_amount@6 --no-rewrite
  # 快通道组和基线组各跑 1 遍（--repeat 3 跑 3 遍），输出 report.md / report.json
  uv run habit-agent eval run --set evals/sets/s1-smoke.jsonl
  # 两组同时跑（墙钟时间约减半）
  uv run habit-agent eval run --set evals/sets/default.jsonl --parallel
  # 从已有的运行目录重新生成报告
  uv run habit-agent eval report --run ../runtime/evals/s1-smoke-20261021-120000
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from habit_agent.decision import DecisionError, DecisionPoints, LLMJudgeBackend
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.evals.eval_set import EnvChangeStep, EvalSet
from habit_agent.evals.generator import (
    DEFAULT_MIX,
    DEFAULT_SEED,
    DEFAULT_TOTAL,
    EnvChangePlan,
    GeneratorConfig,
    generate,
)
from habit_agent.evals.report import build_report, write_report
from habit_agent.evals.rewrite import RequestRewriter
from habit_agent.evals.runner import (
    LANE_TITLES,
    LANES,
    CaseResult,
    EvalRun,
    EvalRunner,
    Lane,
    LaneBackends,
)
from habit_agent.llm import LLMError
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.pricing import format_cny
from habit_agent.scenarios import ScenarioSet
from habit_agent.scenarios.registry import REGISTERED
from habit_agent.settings import REPO_ROOT, Settings

EVAL_SETS_DIR = REPO_ROOT / "backend" / "evals" / "sets"
"""冻结的评测集纳入代码仓库（快通道组和基线组读同一份文件）。"""

_FASTPATH_LANES: dict[str, tuple[Lane, ...]] = {
    "on": ("fast",),
    "off": ("baseline",),
    "both": LANES,
}


def add_eval_parser(commands: Any) -> None:
    evals = commands.add_parser("eval", help="评测：生成评测集、运行快通道组与基线组、输出报告")
    sub = evals.add_subparsers(dest="eval_command", required=True)

    gen = sub.add_parser("generate", help="按固定种子生成评测集并冻结为 JSONL")
    gen.add_argument("--name", default="default", help="评测集名称（默认 default）")
    gen.add_argument("--out", type=Path, help="输出文件（默认 backend/evals/sets/<name>.jsonl）")
    gen.add_argument("--total", type=int, default=DEFAULT_TOTAL, help="总条数（默认 50）")
    gen.add_argument(
        "--mix",
        default=",".join(f"{sid}={n}" for sid, n in DEFAULT_MIX.items()),
        help="场景比例，如 s1=20,s2=15,s3=15（未注册的场景按比例重新分配）",
    )
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子")
    gen.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="评测运行使用的今天（ISO 日期，默认今天）",
    )
    gen.add_argument(
        "--env-change",
        action="append",
        default=[],
        metavar="SCENARIO:ID@N",
        help="在第 N 条之前执行环境变化，可重复；默认 s1:rename_amount 在 60%% 处",
    )
    gen.add_argument("--no-env-change", action="store_true", help="不注入环境变化")
    gen.add_argument("--no-rewrite", action="store_true", help="不调用大模型改写措辞")
    gen.add_argument("--workdir", type=Path, help="生成时使用的场景数据目录")

    run = sub.add_parser("run", help="读评测集，快通道组与基线组各自从空技能库开始运行")
    run.add_argument("--set", dest="set_path", type=Path, required=True, help="评测集 JSONL")
    run.add_argument(
        "--fastpath",
        choices=sorted(_FASTPATH_LANES),
        default="both",
        help="on 只跑快通道组，off 只跑基线组，both 两组都跑（默认）",
    )
    run.add_argument("--repeat", type=int, default=1, help="每组跑几遍（默认 1）")
    run.add_argument(
        "--parallel", action="store_true", help="同一遍的各组同时跑，每组各用一套客户端"
    )
    run.add_argument("--out", type=Path, help="输出目录（默认 runtime/evals/<评测集>-<时间>）")

    report = sub.add_parser("report", help="从评测运行目录重新生成报告")
    report.add_argument("--run", dest="run_dir", type=Path, required=True, help="评测运行目录")


def run_eval_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    settings = Settings()
    if args.eval_command == "generate":
        return _generate(args, parser, settings)
    if args.eval_command == "run":
        return _run(args, settings)
    run = EvalRun.load(args.run_dir)
    json_path, md_path = write_report(run, args.run_dir, settings.pricing())
    print(f"报告：{md_path}\n数据：{json_path}")
    return 0


def _generate(args: argparse.Namespace, parser: argparse.ArgumentParser, settings: Settings) -> int:
    mix: dict[str, int] = {}
    for item in args.mix.split(","):
        sid, _, weight = item.partition("=")
        if not sid or not weight.isdigit():
            parser.error(f"--mix 的格式是 s1=20,s2=15：{item}")
        mix[sid.strip()] = int(weight)
    env_changes: list[EnvChangePlan] | None = None
    if args.no_env_change:
        env_changes = []
    elif args.env_change:
        env_changes = []
        for item in args.env_change:
            target, _, position = item.rpartition("@")
            sid, _, change_id = target.partition(":")
            if not sid or not change_id or not position.isdigit():
                parser.error(f"--env-change 的格式是 SCENARIO:ID@N：{item}")
            env_changes.append(EnvChangePlan(sid, change_id, int(position)))
    config = GeneratorConfig(
        today=args.today or date.today(),
        name=args.name,
        total=args.total,
        mix=mix,
        seed=args.seed,
        env_changes=env_changes,
    )
    workdir: Path = args.workdir or settings.runtime_dir / "evals" / "_generate"
    scenarios = ScenarioSet(factory(workdir / sid) for sid, factory in REGISTERED.items())
    llm: DeepSeekClient | None = None
    try:
        if not args.no_rewrite:
            llm = DeepSeekClient.from_settings(settings)
        rewriter = RequestRewriter(llm, settings.agent.models.param_filler) if llm else None
        eval_set = generate(scenarios, config, rewriter=rewriter)
    except LLMError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        if llm is not None:
            llm.close()
    out: Path = args.out or EVAL_SETS_DIR / f"{config.name}.jsonl"
    eval_set.dump(out)
    header = eval_set.header
    print(f"评测集：{out}")
    print(f"条数 {header.total} · 场景 {header.mix} · 用例类型 {header.kinds}")
    for step in eval_set.env_changes:
        print(f"环境变化：第 {step.before} 条之前 {step.scenario}:{step.change_id}")
    for note in header.notes:
        print(f"说明：{note}")
    for case in eval_set.cases:
        mark = "" if case.rewritten or header.rewrite_model is None else "（改写不合格，保留模板）"
        print(f"  {case.index:>3} {case.scenario} {case.kind:<18} {case.request}{mark}")
    return 0


def _run(args: argparse.Namespace, settings: Settings) -> int:
    eval_set = EvalSet.load(args.set_path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out: Path = args.out or settings.runtime_dir / "evals" / f"{args.set_path.stem}-{stamp}"
    lanes = _FASTPATH_LANES[args.fastpath]
    first_lane = lanes[0]
    parallel = args.parallel and len(lanes) > 1
    closers: list[Callable[[], None]] = []
    backends: dict[Lane, LaneBackends] = {}
    try:
        # 并行时每组一套客户端（与 16 的后台评测相同），串行时各组共用一套
        for lane in lanes if parallel else (first_lane,):
            llm = DeepSeekClient.from_settings(settings)
            closers.append(llm.close)
            jev = TypeSafeBackend.from_settings(settings)
            closers.append(jev.close)
            backends[lane] = LaneBackends(
                llm=llm,
                decision_backend=jev,
                fallback=LLMJudgeBackend(llm, settings.agent.models.judge),
            )
    except (LLMError, DecisionError) as exc:
        for closer in closers:
            closer()
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    first = backends[first_lane]
    runner = EvalRunner(
        llm=first.llm,
        decision_backend=first.decision_backend,
        fallback_backend=first.fallback,
        scenario_factories=REGISTERED,
        config=settings.agent,
        points=DecisionPoints.load(settings.decisions_file),
        on_case=_print_case,
        on_env_change=_print_env_change,
        lane_backends=backends.__getitem__ if parallel else None,
    )
    print(f"评测集：{args.set_path}（{len(eval_set.cases)} 条）→ {out}")
    try:
        run = runner.run(eval_set, out, lanes=lanes, repeat=args.repeat, parallel=parallel)
    finally:
        for closer in closers:
            closer()
    pricing = settings.pricing()
    json_path, md_path = write_report(run, out, pricing)
    _print_summary(build_report(run, pricing))
    print(f"\n报告：{md_path}\n数据：{json_path}")
    return 0


def _print_env_change(lane: Lane, repeat: int, step: EnvChangeStep) -> None:
    print(
        f"[{LANE_TITLES[lane]} r{repeat}] 环境变化：{step.scenario}:{step.change_id} {step.title}"
    )


def _print_case(result: CaseResult) -> None:
    reason = f"({result.fallback_reason})" if result.fallback_reason else ""
    verdict = result.verdict or "未判卷"
    learned = ""
    if result.forge is not None:
        learned = (
            f" · 学习 {result.forge.operation}:{result.forge.outcome}"
            f" {result.forge.cost.total_ms} ms"
        )
    tokens = result.cost.llm_tokens.input_tokens + result.cost.llm_tokens.output_tokens
    print(
        f"[{LANE_TITLES[result.lane]} r{result.repeat}] #{result.index} {result.scenario} "
        f"{result.kind} → {result.path}{reason} · {verdict} · 大模型 {tokens} token"
        f" · Jev {result.cost.jev_calls} 次 · {result.cost.total_ms} ms{learned}"
        + (f" · 错误：{result.error}" if result.error else ""),
        flush=True,
    )


def _print_summary(report: dict[str, Any]) -> None:
    print("\n========== 汇总 ==========")
    for entry in report["lanes"]:
        s = entry["summary"]
        total = s["total"]
        print(
            f"{LANE_TITLES[entry['lane']]} r{entry['repeat']}：成功率 {_pct(s['success_rate'])}"
            f" · 命中率 {_pct(s['hit_rate'])} · 误匹配率 {_pct(s['mismatch_rate'])}"
            f" · 回退率 {_pct(s['fallback_rate'])} · 陷阱拒绝率 {_pct(s['trap_rejection_rate'])}"
            f" · 反问 {s['clarifications']}（多余 {s['superfluous_clarifications']}）"
            f" · 请求账 {total['request_llm_tokens']} token / {total['request_ms']} ms"
            f" / {format_cny(total['request_cny'])}"
            f" · 学习账 {total['forge_llm_tokens']} token / {total['forge_ms']} ms"
            f" / {format_cny(total['forge_cny'])}"
        )
    for repeat in report["repeats"]:
        comparison = repeat["comparison"]
        if comparison:
            print(f"第 {repeat['repeat']} 遍学习投入回收点：{comparison['break_even']}")


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"
