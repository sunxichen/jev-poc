"""运行配置：密钥、外部服务地址、心跳间隔。

密钥只从环境变量或仓库根目录的 `.env` 读取（`.env` 不入库）。
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 外部服务（ticket 01 只读取，不调用）
    typesafe_api_key: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""

    # 演示服务
    heartbeat_interval_seconds: float = 1.0
