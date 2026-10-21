"""命令行：对一条请求运行 HabitAgent，打印路径、检查结果和单次计量。

示例（在 backend/ 下）：
  uv run habit-agent run "统计华东区9月的销售额，做成表格" \\
      --truth '{"dept":"华东","month":"2026-09","metric":"销售额","output_format":"表格"}'
  uv run habit-agent run --sample --seed 3
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from habit_agent.agent import HabitAgent, Request, RequestResult
from habit_agent.events import Event, EventBus
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMError
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.scenarios import ScenarioSet
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.settings import Settings
from habit_agent.trace import TraceStore


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="habit-agent", description="HabitAgent PoC 命令行")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="处理一条请求")
    run.add_argument("text", nargs="?", help="请求原文；与 --sample 二选一")
    run.add_argument("--scenario", default="s1", help="判卷用的场景 id（默认 s1）")
    run.add_argument("--truth", help="真实参数 JSON，提供后由检查器判卷")
    run.add_argument("--sample", action="store_true", help="用 S1 参数采样器和请求模板生成请求")
    run.add_argument("--seed", type=int, default=0, help="--sample 的随机种子")
    run.add_argument("--workdir", type=Path, help="运行目录（默认 runtime/cli）")
    run.add_argument("--quiet", action="store_true", help="不打印逐步过程")
    args = parser.parse_args(argv)

    settings = Settings()
    workdir: Path = args.workdir or settings.runtime_dir / "cli"
    s1 = S1Scenario.create(workdir / "scenarios" / "s1")

    if args.sample:
        rng = random.Random(args.seed)
        truth: dict[str, Any] | None = s1.sample_params(rng)
        text = s1.render_request(truth, rng)
    elif args.text:
        text = args.text
        truth = json.loads(args.truth) if args.truth else None
    else:
        parser.error("需要请求原文，或使用 --sample")

    try:
        llm = DeepSeekClient.from_settings(settings)
    except LLMError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    events = EventBus()
    if not args.quiet:
        events.subscribe(_print_event)
    agent = HabitAgent(
        llm=llm,
        scenarios=ScenarioSet([s1]),
        library=SkillLibrary(workdir / "skills"),
        traces=TraceStore(workdir / "traces"),
        events=events,
        config=settings.agent,
    )
    print(f"请求：{text}")
    if truth is not None:
        print(f"真实参数：{json.dumps(truth, ensure_ascii=False)}")
    try:
        result = agent.handle(Request(text=text, scenario=args.scenario, truth=truth))
    except LLMError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        llm.close()

    _print_result(result)
    return 1 if result.check is not None and not result.check.passed else 0


def _print_event(event: Event) -> None:
    data = event.data
    if event.type == "llm_step":
        calls = "，".join(
            f"{call['name']}({json.dumps(call['args'], ensure_ascii=False)})"
            for call in data["tool_calls"]
        )
        print(
            f"[第 {data['step']} 轮] {data['model']} · 输入 {data['input_tokens']}"
            f"（缓存命中 {data['cached_tokens']}）· 输出 {data['output_tokens']}"
            f" · {data['latency_ms']} ms" + (f" → {calls}" if calls else " → 回答")
        )
    elif event.type == "tool_step":
        status = "ok" if data["ok"] else f"失败：{data['error']}"
        print(
            f"    {data['tool']}：{status}（{data['output_chars']} 字符，{data['latency_ms']} ms）"
        )


def _print_result(result: RequestResult) -> None:
    cost = result.cost
    tokens = cost.llm_tokens
    print()
    print(f"路径：{result.path}")
    print(f"回答：{result.outcome.answer}")
    for artifact in result.outcome.artifacts:
        print(f"产物：{artifact.get('kind')} {artifact.get('path', '')}")
    if result.check is None:
        print("检查：未判卷（没有真实参数）")
    else:
        print(f"检查：{result.check.verdict}")
        for reason in result.check.reasons:
            print(f"    {reason}")
    print(
        f"计量：大模型 {cost.llm_calls} 次 · 输入 {tokens.input_tokens}"
        f"（缓存命中 {tokens.cached_tokens}）· 输出 {tokens.output_tokens}"
        f" · 模型耗时 {cost.llm_ms} ms · 工具 {cost.tool_calls} 次 {cost.tool_ms} ms"
        f" · 总耗时 {cost.total_ms} ms"
    )
    print(f"轨迹：{result.trace_path}")


if __name__ == "__main__":
    raise SystemExit(main())
