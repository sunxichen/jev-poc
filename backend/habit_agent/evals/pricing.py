"""估算成本的单价表（DESIGN 16：按配置的单价表计算，大模型与 Jev 分开）。

单价单位是美元 / 百万 token。默认值（2026-10-21 查阅）：

- DeepSeek（https://api-docs.deepseek.com/quick_start/pricing/，页面日期 2026-10-20）：
  取**高峰时段**价格，偏保守。deepseek-flash 输入未命中缓存 0.30、命中缓存 0.006、输出 1.20；
  deepseek-v4-pro 输入未命中缓存 1.32、命中缓存 0.044、输出 3.96。非高峰时段是一半。
- Jev（TypeSafe 文档与 OpenRouter 页面）：输入 0.042，输出不计费。公开页面写的是 jev-1.13
  的价格，jev-1.14 沿用同一价格（假设，待 TypeSafe 账单核对）。

`input_tokens` 含缓存命中部分（见 metering），计价时拆成未命中与命中两部分。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from habit_agent.metering import TokenUsage

PER_MILLION = 1_000_000


@dataclass(frozen=True)
class ModelPrice:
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
class Pricing:
    models: Mapping[str, ModelPrice] = field(default_factory=dict)
    jev_input_per_m: float = 0.0
    source: str = ""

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

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit": "USD / 1M tokens",
            "models": {name: asdict(price) for name, price in self.models.items()},
            "jev_input_per_m": self.jev_input_per_m,
            "source": self.source,
        }


DEFAULT_PRICING = Pricing(
    models={
        "deepseek-flash": ModelPrice(input_per_m=0.30, cached_input_per_m=0.006, output_per_m=1.20),
        "deepseek-v4-pro": ModelPrice(
            input_per_m=1.32, cached_input_per_m=0.044, output_per_m=3.96
        ),
    },
    jev_input_per_m=0.042,
    source="DeepSeek 官方价格页（高峰时段，2026-10-20）；Jev 按 TypeSafe 公布的 0.042/M 输入",
)
