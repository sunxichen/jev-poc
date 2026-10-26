"""运行配置：密钥、外部服务地址、模型、慢通道参数、心跳间隔。

密钥只从环境变量或仓库根目录的 `.env` 读取（`.env` 不入库）。嵌套字段可用
`__` 分隔的环境变量覆盖，例如 `AGENT__MODELS__AGENT__NAME=deepseek-v4-pro`。

模型名按 DeepSeek 官方文档（api-docs.deepseek.com，2026-10）确认：OpenAI 兼容接口当前
提供 `deepseek-flash`（DeepSeek-V4.1-Flash）与 `deepseek-v4-pro`（DeepSeek-V4-Pro），
两者都支持思考 / 非思考模式，用 `thinking.type` 切换。
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

from habit_agent.llm.base import ModelConfig
from habit_agent.pricing import DEFAULT_USD_CNY_RATE, Pricing, default_pricing

REPO_ROOT = Path(__file__).resolve().parents[2]


class ModelsConfig(BaseModel):
    agent: ModelConfig = ModelConfig(name="deepseek-flash", thinking=False)
    """慢通道：对话模型（关闭思考）。"""
    param_filler: ModelConfig = ModelConfig(name="deepseek-flash", thinking=False)
    """参数填充：便宜、快的对话模型（关闭思考）。"""
    script: ModelConfig = ModelConfig(name="deepseek-flash", thinking=False)
    """技能脚本里的模型子调用（DESIGN 8.4）：单点子任务，用便宜、快的对话模型。"""
    judge: ModelConfig = ModelConfig(name="deepseek-flash", thinking=False)
    """降级决策后端：Jev 不可用时用大模型模拟打分（关闭思考）。"""
    forge: ModelConfig = ModelConfig(name="deepseek-v4-pro", thinking=True, reasoning_effort="high")
    """技能工坊：思考模型。"""


class AgentConfig(BaseModel):
    models: ModelsConfig = ModelsConfig()
    slow_path_max_steps: int = 20
    script_timeout_seconds: float = 60.0
    """技能脚本在子进程中的执行时限（DESIGN 8.4）。"""
    forge_max_retries: int = 2
    """技能工坊生成或验证失败后，带着错误重试的次数。"""
    on_missing_param: Literal["ask_user", "fallback"] = "ask_user"
    """快通道缺必填参数时的行为（DESIGN 7.2）：反问，或以 param_missing 回退。"""
    fast_path_enabled: bool = True
    """关闭时所有请求直接走慢通道（基线，DESIGN 16）。"""
    forge_enabled: bool = True
    """关闭时慢通道成功后不进技能工坊。基线同时关闭两者：学到的技能不会被用到。"""
    pruning_enabled: bool = False
    """入口裁剪（DESIGN 11，D7）：慢通道的长工具输出按块问 D7，无关块存档。默认关闭；
    演示服务由界面开关逐次覆盖。"""
    pruning_min_chars: int = 4000
    """工具输出超过这么多字符才切块。"""
    pruning_chunk_chars: int = 1200
    """每块的最大字符数（D7 的帧里 chunk 最多 4000 字符）。"""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )

    typesafe_api_key: str = ""
    typesafe_model: str = "jev-1.14.0"
    """固定模型版本，不用 jev-latest 等会移动的别名（ADR-0002）。"""
    typesafe_base_url: str = "https://api.typesafe.ai"
    typesafe_timeout_seconds: float = 10.0
    decisions_file: Path | None = None
    """决策点配置文件；为空时用内置的 habit_agent/decision/decisions.yaml。"""
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_timeout_seconds: float = 120.0

    agent: AgentConfig = AgentConfig()
    runtime_dir: Path = REPO_ROOT / "runtime"
    usd_cny_rate: float = DEFAULT_USD_CNY_RATE
    """美元兑人民币汇率，用于把 Jev 的美元单价换成人民币（见 pricing）。"""

    # 演示服务
    heartbeat_interval_seconds: float = 1.0
    demo_script_file: Path | None = None
    """演示剧本；为空时用内置的 habit_agent/demo_script.yaml。"""
    clarification_timeout_seconds: float = 600.0
    """反问时等演示者回答的最长时间，超时按拿不到回答处理。"""
    featured_eval_run: str | None = "default-formal-20261022"
    """回合 6 默认展示的已有运行（正式报告那次）；没有在跑的评测时界面自动读回它。"""

    def pricing(self) -> Pricing:
        """按配置的汇率得到单价表；演示请求、技能工坊和评测都用它计价。"""
        return default_pricing(self.usd_cny_rate)
