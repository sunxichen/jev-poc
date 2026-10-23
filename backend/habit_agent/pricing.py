"""估算费用的单价表与计价函数（DESIGN 16：按配置的单价表计算，大模型与 Jev 分开）。

费用一律按人民币计，单价单位是元 / 百万 token。DeepSeek 接口只返回 token（输入含缓存命中、
缓存命中、输出），不返回金额，金额都按这张表估算：

- DeepSeek（官方中文价格页 https://api-docs.deepseek.com/zh-cn/quick_start/pricing ，
  2026-10-23 查阅）：一律取**高峰时段**价格，偏保守；空闲时段是一半，不区分时段。
  deepseek-flash 输入缓存命中 0.04、缓存未命中 2、输出 8；deepseek-v4-pro 输入缓存命中 0.30、
  缓存未命中 9.0、输出 27.0。
- Jev（TypeSafe）按美元计价：输入 0.042 美元 / 百万 token，输出不计费。公开页面写的是
  jev-1.13 的价格，jev-1.14 沿用同一价格（假设，待 TypeSafe 账单核对）。按固定汇率换成人民币，
  默认 6.72（2026-10-20 人民币中间价），可用 `Settings.usd_cny_rate`（环境变量
  `USD_CNY_RATE`）覆盖。单价表里同时保留美元原价和汇率，便于核对。

`input_tokens` 含缓存命中部分（见 metering），计价时拆成未命中与命中两部分。

演示请求、技能工坊和评测报告都用 `Pricing.cost` 计价：请求内的大模型 token 按慢通道（agent）
模型计价，技能工坊按 forge 模型计价，Jev 按输入 token 计价。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from habit_agent.metering import PerRequestCost, TokenUsage

PER_MILLION = 1_000_000
DEFAULT_USD_CNY_RATE = 6.72
"""美元兑人民币汇率：2026-10-20 人民币中间价。"""
JEV_INPUT_USD_PER_M = 0.042
"""Jev 输入单价（美元 / 百万 token）。"""


@dataclass(frozen=True)
class ModelPrice:
    """一个大模型的单价（元 / 百万 token）。"""

    input_per_m: float
    """输入（未命中缓存）。"""
    cached_input_per_m: float
    output_per_m: float

    def cost(self, usage: TokenUsage) -> float:
        uncached = usage.input_tokens - usage.cached_tokens
        return (
            uncached * self.input_per_m
            + usage.cached_tokens * self.cached_input_per_m
            + usage.output_tokens * self.output_per_m
        ) / PER_MILLION


@dataclass(frozen=True)
class CostCny:
    """一次计量的估算费用（元）：大模型与 Jev 分开。"""

    llm: float
    jev: float

    @property
    def total(self) -> float:
        return self.llm + self.jev

    def to_dict(self) -> dict[str, float]:
        return {"llm": self.llm, "jev": self.jev, "total": self.total}


@dataclass(frozen=True)
class Pricing:
    models: Mapping[str, ModelPrice] = field(default_factory=dict)
    jev_input_usd_per_m: float = 0.0
    """Jev 输入的美元原价；人民币单价按 `usd_cny_rate` 换算。"""
    usd_cny_rate: float = DEFAULT_USD_CNY_RATE
    source: str = ""

    @property
    def jev_input_per_m(self) -> float:
        """Jev 输入单价（元 / 百万 token）。"""
        return self.jev_input_usd_per_m * self.usd_cny_rate

    def llm(self, model: str, usage: TokenUsage) -> float:
        if usage == TokenUsage():
            return 0.0
        try:
            price = self.models[model]
        except KeyError:
            raise KeyError(f"单价表里没有模型 {model}") from None
        return price.cost(usage)

    def jev(self, input_tokens: int) -> float:
        return input_tokens * self.jev_input_per_m / PER_MILLION

    def cost(self, model: str, cost: PerRequestCost) -> CostCny:
        """一次计量（单次成本或技能工坊）的费用：大模型 token 按 `model` 计价。"""
        return CostCny(llm=self.llm(model, cost.llm_tokens), jev=self.jev(cost.jev_input_tokens))

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit": "CNY / 1M tokens",
            "models": {name: asdict(price) for name, price in self.models.items()},
            "jev_input_per_m": self.jev_input_per_m,
            "jev_input_usd_per_m": self.jev_input_usd_per_m,
            "usd_cny_rate": self.usd_cny_rate,
            "source": self.source,
        }


def default_pricing(usd_cny_rate: float = DEFAULT_USD_CNY_RATE) -> Pricing:
    rate_note = "2026-10-20 人民币中间价" if usd_cny_rate == DEFAULT_USD_CNY_RATE else "配置覆盖"
    return Pricing(
        models={
            "deepseek-flash": ModelPrice(
                input_per_m=2.0, cached_input_per_m=0.04, output_per_m=8.0
            ),
            "deepseek-v4-pro": ModelPrice(
                input_per_m=9.0, cached_input_per_m=0.30, output_per_m=27.0
            ),
        },
        jev_input_usd_per_m=JEV_INPUT_USD_PER_M,
        usd_cny_rate=usd_cny_rate,
        source=(
            "单位元 / 百万 token；DeepSeek 官方中文价格页（高峰时段价，2026-10-23 查阅）；"
            f"Jev 按 TypeSafe 公布的 {JEV_INPUT_USD_PER_M} 美元 / 百万输入 token，"
            f"按汇率 {usd_cny_rate}（{rate_note}）换算"
        ),
    )


DEFAULT_PRICING = default_pricing()


def cost_payload(cost: PerRequestCost, pricing: Pricing, model: str) -> dict[str, Any]:
    """事件里的 cost：计量本身加上按单价表估算的人民币金额（`cny`：大模型 / Jev / 合计）。"""
    return {**cost.to_dict(), "cny": pricing.cost(model, cost).to_dict()}


def format_cny(value: float | None) -> str:
    """金额很小（一条慢通道请求约 0.02 元），不足 1 元保留 4 位小数，更小的取 2 位有效数字，
    不会显示成 ¥0.00。"""
    if value is None:
        return "—"
    if value == 0:
        return "¥0"
    if abs(value) >= 1:
        return f"¥{value:,.2f}"
    if abs(value) >= 0.0001:
        return f"¥{value:.4f}"
    digits = math.ceil(-math.log10(abs(value))) + 1
    return f"¥{value:.{digits}f}"
