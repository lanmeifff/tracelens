"""应用配置：环境变量 / .env 驱动，默认零配置可跑。"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TRACELENS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    db_url: str = "sqlite:///./data/tracelens.db"
    api_key: str = "tl_demo_key"
    provider: str = "mock"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    model: str = "gpt-4o-mini"
    mock_delay_ms: int = 25
    host: str = "127.0.0.1"
    port: int = 8000
    version: str = "0.1.0"

    @property
    def simulated(self) -> bool:
        return self.provider == "mock"


@lru_cache
def get_settings() -> Settings:
    return Settings()
