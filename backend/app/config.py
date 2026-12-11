from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_WEBHOOK_SECRET = "change-me"
MIN_WEBHOOK_SECRET_LEN = 32

# backend/ directory; the default SQLite file lives here whatever the cwd is.
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    # hide_input_in_errors: a rejected setting (e.g. a weak secret) is not echoed.
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), extra="ignore", hide_input_in_errors=True
    )

    app_env: str = "local"
    log_level: str = "INFO"
    database_url: str = f"sqlite:///{BACKEND_DIR / 'triage.db'}"
    # Connection pool, applied to non-SQLite engines only (Postgres).
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: float = 30.0
    cors_origins: str = "http://localhost:5173,http://localhost:8080"

    webhook_secret: str = DEFAULT_WEBHOOK_SECRET

    # LLM provider: WFLabs Router, OpenAI-compatible (docs/PRD.md section 9).
    llm_base_url: str = "https://api.wflabs.ai.id/v1"
    llm_api_key: str | None = None
    llm_model: str = "wf/deepseek-v4.1-flash"
    # Wall-clock deadline per LLM attempt, counted from the start of the attempt.
    llm_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    llm_max_retries: int = Field(default=1, ge=0, le=5)
    llm_max_tokens: int = Field(default=600, ge=1)
    llm_enabled: bool = True
    # Circuit breaker: after this many consecutive retryable failures (timeout,
    # 5xx, 429, connection) calls fail fast for the cooldown, then one probe.
    llm_breaker_threshold: int = Field(default=3, ge=1)
    llm_breaker_cooldown_seconds: float = Field(default=60.0, gt=0)

    # Dedicated threads for background triage (each may block for the whole LLM budget,
    # see triage_runner.stale_received_after).
    # 0 (inline triage) is only available through create_app(triage_workers=0) in tests.
    triage_workers: int = Field(default=4, ge=1)
    # How often stale `received` incidents are re-queued; 0 disables the periodic sweep.
    triage_sweep_interval_seconds: float = Field(default=60.0, ge=0)

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS_ORIGINS split on commas; also the origins the CSRF guard trusts."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_local(self) -> bool:
        return self.app_env.strip().lower() == "local"

    @model_validator(mode="after")
    def _require_strong_secret_outside_local(self) -> "Settings":
        if not self.is_local and (
            self.webhook_secret == DEFAULT_WEBHOOK_SECRET
            or len(self.webhook_secret) < MIN_WEBHOOK_SECRET_LEN
        ):
            raise ValueError(
                f"WEBHOOK_SECRET must be set to a random value of at least "
                f"{MIN_WEBHOOK_SECRET_LEN} characters when APP_ENV is not 'local'"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
