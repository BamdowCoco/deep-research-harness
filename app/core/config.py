"""应用配置：一份 Settings 贯穿全应用。

金额统一用「分」，预算按「每次运行」计算；模型与搜索都可替换，缺 key 时降级到 mock。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    app_name: str = "deep-research-harness"
    env: str = "dev"
    api_prefix: str = "/api/v1"

    database_url: str = "mysql+aiomysql://research:research@127.0.0.1:3320/research?charset=utf8mb4"
    database_url_sync: str = (
        "mysql+pymysql://research:research@127.0.0.1:3320/research?charset=utf8mb4"
    )

    search_provider: str = "mock"
    searxng_base_url: str = "http://127.0.0.1:8888"
    #: Tavily 的 API key（``tvly-`` 开头）。免费额度 1000 次/月，够本机把抽检跑几十轮。
    tavily_api_key: str = ""

    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-flash"
    llm_timeout_seconds: int = 30

    budget_max_steps: int = 24
    budget_max_tokens: int = 200_000
    budget_max_cost_cents: int = 500
    # 每千 token 的价格（分）。按 DeepSeek 官方价（deepseek-flash，高峰时段）：
    # 输入 ¥2/百万 → 0.2 分/千；输出 ¥8/百万 → 0.8 分/千。空闲时段是高峰的一半，
    # 计费时按北京时间自动折半（见 app/graph/budget.py:is_peak_hour）。
    llm_input_cents_per_1k: float = 0.2
    llm_output_cents_per_1k: float = 0.8
    #: 命中上下文缓存的输入单价（¥0.5/百万 → 0.05 分/千），约为未命中的 1/4。
    llm_cache_hit_cents_per_1k: float = 0.05

    sandbox_mode: str = "local"  # local（调试）| docker（隔离）
    sandbox_image: str = "deep-research-sandbox:0.1"
    sandbox_timeout_seconds: int = 10

    checkpoint_path: str = "data/checkpoints.db"

    # 租约时长（秒）。worker 在执行期间按它的 1/3 周期续租，
    # 所以单次运行时长可以超过租约本身，只要进程还活着。
    #: 租约时长。一次运行里检索段可能到 60–100 秒（拿正文 + 深页跟进），
    #: 60 秒会让它在中途被当成过期回收、重复认领；给到 180 秒，心跳仍按 1/3 间隔续。
    worker_lease_seconds: int = 300

    @property
    def is_dev(self) -> bool:
        return self.env == "dev"

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
