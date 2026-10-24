"""命令行：在同一个技能库上依次运行一条或多条请求，打印路径、检查结果和单次计量。

示例（在 backend/ 下）：
  uv run habit-agent run "统计华东区9月的销售额，做成表格" \\
      --truth '{"dept":"华东","month":"2026-09","metric":"销售额","output_format":"表格"}'
  uv run habit-agent run --sample --seed 3 --count 2
  # 冷启动 → 命中：两条请求，--truth 按顺序与请求一一对应
  uv run habit-agent run "统计华东区9月的销售额，做成表格" "请把华南部门8月的订单数整理成图表" \\
      --truth '{...}' --truth '{...}'
  # 修复回合：第 2 条请求之前把 orders.amount 改名为 total_amount
  uv run habit-agent run "<请求1>" "<请求2>" "<请求3>" --truth ... --env-change rename_amount@2
  # 评测：生成评测集、运行快通道组与基线组、输出报告（见 habit_agent/evals/cli.py）
  uv run habit-agent eval generate | eval run --set <评测集> | eval report --run <目录>
  # 账本：按决策点报告、在历史上扫描阈值（见 habit_agent/decision/cli.py）
  uv run habit-agent ledger report --ledger ../runtime/cli/ledger.sqlite
  uv run habit-agent ledger sweep D1.skill.match --ledger ../runtime/cli/ledger.sqlite
  # 实验：中英提问对比（ADR-0003，需要真实 key；见 habit_agent/evals/language.py）
  uv run habit-agent experiment language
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
from habit_agent.clarification import PrefilledResponder, SimulatedUser
from habit_agent.decision import (
    DecisionClient,
    DecisionError,
    DecisionPoints,
    Ledger,
    LLMJudgeBackend,
    RecordReplayBackend,
)
from habit_agent.decision.cli import add_ledger_parser, run_ledger_command
from habit_agent.decision.typesafe import TypeSafeBackend
from habit_agent.evals.cli import add_eval_parser, run_eval_command
from habit_agent.evals.language import add_experiment_parser, run_experiment_command
from habit_agent.events import Event, EventBus
from habit_agent.library import SkillLibrary
from habit_agent.llm import LLMError
from habit_agent.llm.deepseek import DeepSeekClient
from habit_agent.metering import PerRequestCost
from habit_agent.scenarios import ScenarioSet
from habit_agent.scenarios.s1_report import S1Scenario
from habit_agent.scenarios.s2_documents import S2Scenario
from habit_agent.scenarios.s3_tickets import S3Scenario
from habit_agent.settings import Settings
from habit_agent.trace import TraceStore


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="habit-agent", description="HabitAgent PoC 命令行")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="依次处理一条或多条请求（共用技能库）")
    run.add_argument("text", nargs="*", help="请求原文，可以给多条；与 --sample 二选一")
    run.add_argument("--scenario", default="s1", help="判卷用的场景 id（默认 s1）")
    run.add_argument(
        "--truth",
        action="append",
        default=[],
        help="真实参数 JSON，提供后由检查器判卷；多条请求时按顺序每条给一个",
    )
    run.add_argument(
        "--sample", action="store_true", help="用所选场景的参数采样器和请求模板生成请求"
    )
    run.add_argument("--seed", type=int, default=0, help="--sample 的随机种子")
    run.add_argument("--count", type=int, default=1, help="--sample 生成的请求条数")
    run.add_argument(
        "--answer",
        action="append",
        default=[],
        help="反问的预填回答，按反问顺序给出（没有 --answer 时用 --truth 当模拟用户）",
    )
    run.add_argument("--workdir", type=Path, help="运行目录（默认 runtime/cli）")
    run.add_argument("--quiet", action="store_true", help="不打印逐步过程")
    run.add_argument(
        "--env-change",
        action="append",
        default=[],
        metavar="ID@N",
        help="在第 N 条请求之前执行 --scenario 场景的环境变化操作 ID（如 rename_amount@2）",
    )
    add_eval_parser(commands)
    add_experiment_parser(commands)
    add_ledger_parser(commands)
    args = parser.parse_args(argv)
    if args.command == "eval":
        return run_eval_command(args, parser)
    if args.command == "experiment":
        return run_experiment_command(args, parser)
    if args.command == "ledger":
        return run_ledger_command(args, parser)

    settings = Settings()
    workdir: Path = args.workdir or settings.runtime_dir / "cli"
    scenarios = ScenarioSet(
        [
            S1Scenario.create(workdir / "scenarios" / "s1"),
            S2Scenario.create(workdir / "scenarios" / "s2"),
            # S3 的工单改动和通知记录要跨请求延续，不能每次启动都重置
            S3Scenario.open_or_create(workdir / "scenarios" / "s3"),
        ]
    )
    sampled = scenarios.get(args.scenario)

    requests: list[tuple[str, dict[str, Any] | None]] = []
    if args.sample:
        rng = random.Random(args.seed)
        for _ in range(args.count):
            params = sampled.sample_params(rng)
            requests.append((sampled.render_request(params, rng), params))
    elif args.text:
        if args.truth and len(args.truth) != len(args.text):
            parser.error("--truth 的个数必须与请求条数相同")
        truths = [json.loads(item) for item in args.truth] or [None] * len(args.text)
        requests = list(zip(args.text, truths, strict=True))
    else:
        parser.error("需要请求原文，或使用 --sample")
    env_changes: dict[int, list[str]] = {}
    for item in args.env_change:
        change_id, _, position = item.rpartition("@")
        if not change_id or not position.isdigit():
            parser.error(f"--env-change 的格式是 ID@N：{item}")
        env_changes.setdefault(int(position), []).append(change_id)

    try:
        llm = DeepSeekClient.from_settings(settings)
        jev = TypeSafeBackend.from_settings(settings)
    except (LLMError, DecisionError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    decisions = DecisionClient(
        RecordReplayBackend(jev, workdir / "recordings" / "jev"),
        points=DecisionPoints.load(settings.decisions_file),
        ledger=Ledger(workdir / "ledger.sqlite"),
        # Jev 不可用时切到降级后端，请求继续（PRD 50）；账本与事件里标成 degraded
        fallback=LLMJudgeBackend(llm, settings.agent.models.judge),
    )

    events = EventBus()
    if not args.quiet:
        events.subscribe(_print_event)
    agent = HabitAgent(
        llm=llm,
        scenarios=scenarios,
        library=SkillLibrary(workdir / "skills"),
        traces=TraceStore(workdir / "traces"),
        events=events,
        decisions=decisions,
        config=settings.agent,
        pricing=settings.pricing(),
    )
    results: list[RequestResult] = []
    try:
        for index, (text, truth) in enumerate(requests, start=1):
            if len(requests) > 1:
                print(f"\n========== 第 {index} 条请求 ==========")
            for change_id in env_changes.get(index, []):
                change = scenarios.get(args.scenario).apply_env_change(change_id)
                print(f"[环境变化] {change.title}：{change.description}")
            print(f"请求：{text}")
            if truth is not None:
                print(f"真实参数：{json.dumps(truth, ensure_ascii=False)}")
            if args.answer:
                clarify: PrefilledResponder | SimulatedUser | None = PrefilledResponder(
                    list(args.answer)
                )
            else:
                clarify = SimulatedUser(truth) if truth is not None else None
            result = agent.handle(
                Request(text=text, scenario=args.scenario, truth=truth), clarify=clarify
            )
            _print_result(result)
            results.append(result)
    except LLMError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        llm.close()
        jev.close()

    if len(results) > 1:
        _print_comparison(results)
    failed = any(r.check is not None and not r.check.passed for r in results)
    return 1 if failed else 0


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
    elif event.type == "context_pruned":
        print(
            f"    入口裁剪：存档 {len(data['archived'])} 段 · 折叠 {data['folded_lines']} 行"
            f" · {data['original_chars']} → {data['pruned_chars']} 字符"
            f"（少 ≈{data['saved_tokens']} token）"
        )
    elif event.type == "param_filled":
        source = _FILL_SOURCES[data["source"]]
        if data["prob"] is not None:
            source += f" {data['prob']:.2f}"
        print(
            f"    参数 {data['name']} = {json.dumps(data['value'], ensure_ascii=False)}［{source}］"
        )
    elif event.type == "script_started":
        params = json.dumps(data["params"], ensure_ascii=False)
        print(f"[快通道] 执行 {data['skill']} v{data['version']}：{params}")
    elif event.type == "script_finished":
        if data["ok"]:
            status = f"完成：{data['summary']}"
        else:
            status = f"失败（{data['error']['kind']}）：{data['error']['message'][:300]}"
        print(f"    {data['tool_calls']} 次工具调用 · {data['latency_ms']} ms · {status}")
    elif event.type == "effects_staged":
        print(f"[快通道] 暂存 {len(data['effects'])} 项副作用（D4 通过后才真正执行）：")
        for effect in data["effects"]:
            print(f"    · {effect['summary']}")
    elif event.type == "effects_committed":
        print(f"[快通道] D4 通过，已提交 {len(data['effects'])} 项副作用")
    elif event.type == "effects_discarded":
        print(f"[快通道] 丢弃 {len(data['effects'])} 项暂存的副作用（{data['reason']}）")
    elif event.type == "fallback":
        disabled = "（技能已停用）" if data["skill_disabled"] else ""
        print(f"[快通道] 回退：{data['reason']} · {data['detail'][:300]}{disabled}")
    elif event.type == "clarification_asked":
        print(f"[反问] {data['question']}")
    elif event.type == "clarification_answered":
        mark = "（多余反问）" if data["superfluous"] else ""
        print(f"[反问] 回答：{data['answer']}{mark}")
    elif event.type == "forge_started":
        if data["operation"] == "repair":
            print(f"[技能工坊] 开始修复 {data['skill']}（依据 {data['trace_id']}）")
        else:
            print(f"[技能工坊] 开始处理 {data['trace_id']}")
    elif event.type == "decision_made":
        probs = " · ".join(f"{label} {p:.2f}" for label, p in data["probs"].items())
        verdict = "通过" if data["passed"] else "未通过"
        replayed = "，录制回放" if data["replayed"] else ""
        degraded = "，降级后端" if data["degraded"] else ""
        print(
            f"    {data['decision_id']}（{data['mode']}）：{probs} → {data['picked']}"
            f"，阈值 {data['threshold']:.2f} {verdict}"
            f"（{data['model_version']} · {data['latency_ms']} ms{replayed}{degraded}）"
        )
    elif event.type == "forge_step":
        stage = _FORGE_STAGES[data["stage"]]
        detail = ""
        if data["stage"] == "generate" and data["ok"]:
            detail = (
                f"（{data['model']} · 输入 {data['input_tokens']} · 输出 {data['output_tokens']}"
                f" · {data['latency_ms']} ms）"
            )
        if data["stage"] == "regression":
            detail = f"（{data['passed']}/{data['total']} 条用例通过）"
        status = "通过" if data["ok"] else "未通过：" + "；".join(data["errors"])[:300]
        print(f"    第 {data['attempt']} 次 · {stage}：{status}{detail}")
    elif event.type == "skill_admitted":
        print(f"[技能工坊] 新技能 {data['name']} v{data['version']} 已入库（{data['status']}）")
    elif event.type == "skill_upgraded":
        operation = _UPGRADES[data["operation"]]
        print(
            f"[技能工坊] {operation}：{data['name']} v{data['from_version']} → v{data['version']}"
            f"（{data['cases']} 条回归用例全部通过）· {data['change_summary']}"
        )
        if data["pitfall"]:
            print(f"    已知坑：{data['pitfall']}")
    elif event.type == "skill_rejected":
        if data["operation"] == "distill":
            print(f"[技能工坊] {data['attempts']} 次尝试都没有通过验证，已丢弃")
        else:
            print(
                f"[技能工坊] {_UPGRADES[data['operation']]}：{data['attempts']} 次尝试都没有通过"
                f"回归验证，保持 {data['name']} v{data['kept_version']}（棘轮）"
            )
    elif event.type == "forge_finished" and data["outcome"] in _GATE_OUTCOMES:
        target = f" {data['merge_target']}" if data.get("merge_target") else ""
        print(f"[技能工坊] {_GATE_OUTCOMES[data['outcome']]}{target}")


_FILL_SOURCES = {"rule": "规则解析", "jev_choice": "Jev 选择", "llm": "模型生成"}

_GATE_OUTCOMES = {
    "not_worth": "D5：不值得归纳，只记录",
    "discarded": "D6：丢弃",
}

_UPGRADES = {"repair": "修复", "merge": "合并"}

_FORGE_STAGES = {
    "decide": "决策",
    "generate": "生成",
    "validate": "校验草稿",
    "ast_check": "AST 检查",
    "replay": "重放验证",
    "regression": "回归验证",
}


def _print_result(result: RequestResult) -> None:
    cost = result.cost
    tokens = cost.llm_tokens
    print()
    reason = f"（{result.fallback_reason}）" if result.fallback_reason else ""
    print(f"路径：{result.path}{reason}")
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
        f" · Jev {cost.jev_calls} 次 {cost.jev_ms} ms · 总耗时 {cost.total_ms} ms"
        f"{_wait_note(cost)}"
    )
    if cost.clarifications:
        print(
            f"反问：{cost.clarifications} 次（其中多余反问 {cost.superfluous_clarifications} 次）"
        )
    usage = result.fast.usage if result.fast is not None else None
    if usage is not None:
        stats = usage.stats
        print(
            f"技能统计：{usage.name}（{usage.status}）· 选中 {stats['matched']}"
            f" · 成功 {stats['succeeded']} · 执行错误 {stats['exec_error']}"
            f" · 确认失败 {stats['verify_failed']} · 效用 {usage.utility:.2f}"
        )
    print(f"轨迹：{result.trace_path}")
    forge = result.forge
    if forge is not None:
        learned = forge.cost
        outcome = f"{forge.skill.name} v{forge.skill.version}" if forge.skill else forge.outcome
        print(
            f"学习：{outcome} · 尝试 {len(forge.attempts)} 次 · 大模型 {learned.llm_calls} 次"
            f" · 输入 {learned.llm_tokens.input_tokens} · 输出 {learned.llm_tokens.output_tokens}"
            f" · Jev {learned.jev_calls} 次 {learned.jev_ms} ms"
            f" · 学习耗时 {learned.total_ms} ms"
        )
        if forge.review_reason:
            print(f"待复核：{forge.review_reason}")


def _print_comparison(results: list[RequestResult]) -> None:
    print("\n========== 对比 ==========")
    for index, result in enumerate(results, start=1):
        cost = result.cost
        tokens = cost.llm_tokens.input_tokens + cost.llm_tokens.output_tokens
        verdict = result.check.verdict if result.check else "未判卷"
        reason = f"（{result.fallback_reason}）" if result.fallback_reason else ""
        print(
            f"第 {index} 条：{result.path}{reason} · 检查 {verdict} · 大模型 {cost.llm_calls} 次"
            f" {tokens} token · Jev {cost.jev_calls} 次 {cost.jev_ms} ms"
            f" · 总耗时 {cost.total_ms} ms{_wait_note(cost)}"
        )


def _wait_note(cost: PerRequestCost) -> str:
    return f"（另等待用户 {cost.wait_ms} ms）" if cost.wait_ms else ""


if __name__ == "__main__":
    raise SystemExit(main())
