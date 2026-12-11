from pathlib import Path

import pytest


def test_default_sqlite_path_is_absolute_in_backend_dir(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir("/")

    url = Settings(_env_file=None).database_url

    assert url.startswith("sqlite:///")
    path = Path(url.removeprefix("sqlite:///"))
    assert path.is_absolute()
    assert path == Path(__file__).resolve().parent.parent / "backend" / "triage.db"


_DEFAULTED_ENV = (
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "DB_POOL_TIMEOUT",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "LLM_MAX_TOKENS",
    "LLM_ENABLED",
    "LLM_BREAKER_THRESHOLD",
    "LLM_BREAKER_COOLDOWN_SECONDS",
    "TRIAGE_SWEEP_INTERVAL_SECONDS",
)


def test_settings_defaults_match_prd(monkeypatch):
    """PRD F3 (base URL, 30 s timeout, 1 retry, enabled) plus pool/breaker/sweep defaults."""
    from app.config import Settings

    for name in _DEFAULTED_ENV:
        monkeypatch.delenv(name, raising=False)

    s = Settings(_env_file=None)

    assert s.llm_base_url == "https://api.wflabs.ai.id/v1"
    assert s.llm_model == "wf/deepseek-v4.1-flash"
    assert (s.llm_timeout_seconds, s.llm_max_retries, s.llm_enabled) == (30.0, 1, True)
    assert s.llm_max_tokens == 600
    assert (s.llm_breaker_threshold, s.llm_breaker_cooldown_seconds) == (3, 60.0)
    assert s.triage_sweep_interval_seconds == 60.0
    assert (s.db_pool_size, s.db_max_overflow, s.db_pool_timeout) == (5, 10, 30.0)


@pytest.mark.parametrize(
    ("env", "value"),
    [
        ("TRIAGE_WORKERS", "0"),
        ("TRIAGE_WORKERS", "-1"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "-5"),
        ("LLM_TIMEOUT_SECONDS", "121"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_RETRIES", "6"),
        ("LLM_MAX_TOKENS", "0"),
        ("LLM_BREAKER_THRESHOLD", "0"),
        ("LLM_BREAKER_COOLDOWN_SECONDS", "0"),
        ("TRIAGE_SWEEP_INTERVAL_SECONDS", "-1"),
    ],
)
def test_out_of_range_values_from_env_are_rejected(monkeypatch, env, value):
    from app.config import Settings
    from pydantic import ValidationError

    monkeypatch.setenv(env, value)

    with pytest.raises(ValidationError, match=env.lower()):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("env", "value"),
    [
        ("TRIAGE_WORKERS", "1"),
        ("LLM_TIMEOUT_SECONDS", "0.5"),
        ("LLM_TIMEOUT_SECONDS", "120"),
        ("LLM_MAX_RETRIES", "0"),
        ("LLM_MAX_RETRIES", "5"),
        ("TRIAGE_SWEEP_INTERVAL_SECONDS", "0"),
    ],
)
def test_boundary_values_from_env_are_accepted(monkeypatch, env, value):
    from app.config import Settings

    monkeypatch.setenv(env, value)

    Settings(_env_file=None)


def test_create_app_still_accepts_zero_workers_override(engine):
    from app.main import create_app

    app = create_app(engine=engine, triage_workers=0)

    assert app.state.triage_runner.workers == 0


def test_suite_settings_are_hermetic():
    """The shell env and the repo .env cannot change test behaviour."""
    from app.config import Settings, get_settings
    from conftest import PINNED_ENV

    get_settings.cache_clear()
    settings = get_settings()

    assert Settings.model_config["env_file"] is None
    assert settings.log_level == PINNED_ENV["LOG_LEVEL"] == "INFO"
    assert settings.triage_sweep_interval_seconds == 0
    assert settings.llm_enabled is False
    assert (settings.llm_timeout_seconds, settings.llm_max_retries) == (30.0, 1)  # defaults
