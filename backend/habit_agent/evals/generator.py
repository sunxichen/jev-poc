"""评测集生成器（DESIGN 13.3、13.4）。

步骤：
1. 读取已注册的全部场景。配置里有、但没有注册的场景跳过，它的份额按其余场景的比例
   重新分配，保证总条数不变（S2、S3 注册后自动纳入）。
2. 按场景比例（最大余数法）定各场景条数，再按"等间隔"交错排列。
3. 按用例类型比例（最大余数法）定全局条数。每个场景前 `leading_normals` 条固定为普通变体；
   其余类型按各场景的条数比例分配，只分给实现了 `EvalCaseSource` 的场景，分不出去的份额
   改为普通变体并记入说明。各场景内部的类型顺序用种子打乱。
4. 逐条起草（`draft_case`），场景实现了 `SupportsDedupKey` 时重抽重复的参数组合。
5. 可选：大模型改写措辞（`RequestRewriter`）；不改写时措辞就是模板原文。
6. 在指定位置插入环境变化。

只用一个 `random.Random(seed)`，同一种子、同样注册的场景、同样的改写结果，得到完全相同的
评测集。真实改写模型的输出不可复现，所以改写后的评测集要冻结成文件。
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from habit_agent.evals.eval_set import EnvChangeStep, EvalCase, EvalSet, EvalSetHeader
from habit_agent.evals.rewrite import REWRITE_STYLES, RequestRewriter
from habit_agent.scenarios import (
    CASE_KINDS,
    CaseDraft,
    CaseKind,
    EvalCaseSource,
    Scenario,
    ScenarioSet,
    SupportsDedupKey,
)

DEFAULT_SEED = 20261021
DEFAULT_TOTAL = 50
DEFAULT_MIX: Mapping[str, int] = {"s1": 20, "s2": 15, "s3": 15}
DEFAULT_KIND_RATIOS: Mapping[CaseKind, float] = {
    "normal": 0.64,
    "trap": 0.16,
    "missing_param": 0.10,
    "precondition_unmet": 0.10,
}
DEFAULT_ENV_CHANGE_POSITION = 0.6
"""DESIGN 13.4：50 条里"第 30 条之前"注入环境变化，其他总条数按同一比例换算。"""
MAX_DEDUP_DRAWS = 200


@dataclass(frozen=True)
class EnvChangePlan:
    scenario: str
    change_id: str
    before: int


def default_env_changes(total: int) -> tuple[EnvChangePlan, ...]:
    """默认环境变化：S1 的金额字段改名，位置按总条数的 60% 换算（50 条 → 第 30 条之前）。"""
    return (
        EnvChangePlan("s1", "rename_amount", max(1, round(total * DEFAULT_ENV_CHANGE_POSITION))),
    )


@dataclass(frozen=True)
class GeneratorConfig:
    today: date
    name: str = "default"
    total: int = DEFAULT_TOTAL
    mix: Mapping[str, int] = field(default_factory=lambda: dict(DEFAULT_MIX))
    kind_ratios: Mapping[CaseKind, float] = field(default_factory=lambda: dict(DEFAULT_KIND_RATIOS))
    seed: int = DEFAULT_SEED
    leading_normals: int = 2
    env_changes: Sequence[EnvChangePlan] | None = None
    """None 表示用默认环境变化（`default_env_changes`）；空序列表示不注入。"""


def apportion[K: str](total: int, weights: Mapping[K, float]) -> dict[K, int]:
    """最大余数法：按权重把 `total` 分成整数份，余数相同时按配置顺序。"""
    weight_sum = sum(weights.values())
    if total < 0 or weight_sum <= 0:
        raise ValueError("总数不能为负，权重之和必须大于 0")
    quotas = {key: total * weight / weight_sum for key, weight in weights.items()}
    counts = {key: int(quota) for key, quota in quotas.items()}
    order = list(weights)
    leftovers = sorted(order, key=lambda key: (-(quotas[key] - counts[key]), order.index(key)))
    for key in leftovers[: total - sum(counts.values())]:
        counts[key] += 1
    return counts


def interleave(counts: Mapping[str, int]) -> list[str]:
    """等间隔交错：第 i 条（共 n 条）排在 (i + 0.5) / n 处，位置相同时按配置顺序。"""
    order = list(counts)
    slots = [((i + 0.5) / n, order.index(key), key) for key, n in counts.items() for i in range(n)]
    return [key for _, _, key in sorted(slots)]


def generate(
    scenarios: ScenarioSet, config: GeneratorConfig, *, rewriter: RequestRewriter | None = None
) -> EvalSet:
    if config.total < 1:
        raise ValueError("评测集至少要有 1 条用例")
    notes: list[str] = []
    registered = {scenario.id: scenario for scenario in scenarios}
    weights = {sid: float(w) for sid, w in config.mix.items() if sid in registered and w > 0}
    skipped = [sid for sid in config.mix if sid not in registered]
    if not weights:
        raise ValueError(f"配置的场景都没有注册：{', '.join(config.mix)}")
    if skipped:
        notes.append(
            f"场景 {', '.join(skipped)} 没有注册，已跳过；它们的份额按其余场景的比例重新分配。"
        )
    extra = [sid for sid in registered if sid not in config.mix]
    if extra:
        notes.append(f"场景 {', '.join(extra)} 已注册但不在配置比例里，没有纳入。")

    mix = apportion(config.total, weights)
    order = interleave(mix)
    kind_counts = apportion(config.total, dict(config.kind_ratios))
    for kind in kind_counts:
        if kind not in CASE_KINDS:
            raise ValueError(f"未知的用例类型：{kind}")
    rng = random.Random(config.seed)
    plans = _plan_kinds(mix, kind_counts, registered, config.leading_normals, rng, notes)

    cases: list[EvalCase] = []
    seen: dict[str, set[str]] = {sid: set() for sid in mix}
    cursors = dict.fromkeys(mix, 0)
    for index, sid in enumerate(order, start=1):
        kind = plans[sid][cursors[sid]]
        cursors[sid] += 1
        scenario = registered[sid]
        draft = _draft(scenario, kind, rng, seen[sid])
        style = rng.choice(REWRITE_STYLES)
        request, rewritten = draft.request, False
        if rewriter is not None:
            result = rewriter.rewrite(draft, style)
            request, rewritten = result.text, result.rewritten
            if not rewritten:
                notes.append(f"第 {index} 条改写不合格，保留模板原文：{'；'.join(result.errors)}")
        cases.append(
            EvalCase(
                index=index,
                id=f"c{index:03d}",
                scenario=sid,
                kind=kind,
                request=request,
                template=draft.request,
                truth=dict(draft.truth),
                checkable=draft.checkable,
                missing=tuple(draft.missing),
                note=draft.note,
                rewritten=rewritten,
                style=style if rewriter is not None else None,
            )
        )

    env_steps = _env_changes(config, registered, mix, notes)
    actual_kinds = {kind: sum(1 for case in cases if case.kind == kind) for kind in kind_counts}
    header = EvalSetHeader(
        name=config.name,
        seed=config.seed,
        today=config.today.isoformat(),
        total=config.total,
        mix=dict(mix),
        requested_mix=dict(config.mix),
        kinds=actual_kinds,
        kind_ratios={kind: float(ratio) for kind, ratio in config.kind_ratios.items()},
        leading_normals=config.leading_normals,
        rewrite_model=rewriter.model_name if rewriter is not None else None,
        notes=notes,
    )
    return EvalSet(header=header, cases=tuple(cases), env_changes=tuple(env_steps))


def _plan_kinds(
    mix: Mapping[str, int],
    kind_counts: Mapping[CaseKind, int],
    registered: Mapping[str, Scenario],
    leading_normals: int,
    rng: random.Random,
    notes: list[str],
) -> dict[str, list[CaseKind]]:
    """每个场景按出现顺序的用例类型列表。"""
    total = sum(mix.values())
    capacity = {sid: max(0, n - leading_normals) for sid, n in mix.items()}
    eligible = [sid for sid in mix if isinstance(registered[sid], EvalCaseSource)]
    plain = [sid for sid in mix if sid not in eligible]
    if plain:
        notes.append(
            f"场景 {', '.join(plain)} 没有实现 EvalCaseSource，只提供普通变体；"
            "其他用例类型由其余场景承担。"
        )
    assigned: dict[str, list[CaseKind]] = {sid: [] for sid in mix}
    order = list(mix)
    for kind, count in kind_counts.items():
        if kind == "normal":
            continue
        targets = {sid: count * mix[sid] / total for sid in mix}
        given = dict.fromkeys(mix, 0)
        short = 0
        for _ in range(count):
            open_ = [sid for sid in eligible if len(assigned[sid]) < capacity[sid]]
            if not open_:
                short += 1
                continue
            sid = max(open_, key=lambda s: (targets[s] - given[s], -order.index(s)))
            assigned[sid].append(kind)
            given[sid] += 1
        if short:
            notes.append(f"{kind} 有 {short} 条没有场景能承担，改为普通变体。")
    plans: dict[str, list[CaseKind]] = {}
    for sid, n in mix.items():
        lead = min(leading_normals, n)
        normal: list[CaseKind] = ["normal"]
        rest: list[CaseKind] = assigned[sid] + normal * (n - lead - len(assigned[sid]))
        rng.shuffle(rest)
        plans[sid] = normal * lead + rest
    return plans


def _draft(scenario: Scenario, kind: CaseKind, rng: random.Random, seen: set[str]) -> CaseDraft:
    for _ in range(MAX_DEDUP_DRAWS):
        if isinstance(scenario, EvalCaseSource):
            draft = scenario.draft_case(kind, rng)
        else:
            params = scenario.sample_params(rng)
            draft = CaseDraft(
                kind="normal", request=scenario.render_request(params, rng), truth=params
            )
        key = scenario.dedup_key(draft.truth) if isinstance(scenario, SupportsDedupKey) else None
        if key is None or key not in seen:
            if key is not None:
                seen.add(key)
            return draft
    raise ValueError(
        f"场景 {scenario.id} 抽了 {MAX_DEDUP_DRAWS} 次仍然得不到不重复的参数组合，"
        "评测集条数超过了它能提供的组合数"
    )


def _env_changes(
    config: GeneratorConfig,
    registered: Mapping[str, Scenario],
    mix: Mapping[str, int],
    notes: list[str],
) -> list[EnvChangeStep]:
    plans = default_env_changes(config.total) if config.env_changes is None else config.env_changes
    steps: list[EnvChangeStep] = []
    for plan in plans:
        scenario = registered.get(plan.scenario)
        if scenario is None or plan.scenario not in mix:
            notes.append(f"环境变化 {plan.scenario}:{plan.change_id} 的场景不在评测集里，已跳过。")
            continue
        changes = {change.id: change for change in scenario.env_changes()}
        if plan.change_id not in changes:
            notes.append(f"场景 {plan.scenario} 没有环境变化 {plan.change_id}，已跳过。")
            continue
        if not 1 <= plan.before <= config.total:
            notes.append(
                f"环境变化 {plan.scenario}:{plan.change_id} 的位置 {plan.before} 超出 "
                f"1–{config.total}，已跳过。"
            )
            continue
        steps.append(
            EnvChangeStep(plan.before, plan.scenario, plan.change_id, changes[plan.change_id].title)
        )
    return steps
