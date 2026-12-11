"""Hardening: concurrency, logging, restart sweep, config safety."""

import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

# triage does not block webhooks


def test_webhook_stays_fast_while_slow_triages_are_in_flight(
    tmp_path, make_llm_client, signed_post, make_webhook_payload
):
    """Slow LLM calls run on the dedicated triage pool, not on request threads."""
    from app.db import init_db, make_engine
    from app.main import create_app

    engine = make_engine(f"sqlite:///{tmp_path / 'concurrency.db'}")
    init_db(engine)
    release = threading.Event()
    started = []

    def slow_llm(request):
        started.append(1)
        release.wait(10)
        return httpx.Response(503)

    app = create_app(engine=engine, llm_client=make_llm_client(slow_llm), triage_workers=2)
    try:
        with TestClient(app) as client:
            for i in range(6):  # more than workers: the rest queue
                response = signed_post(client, make_webhook_payload(event_id=f"slow-{i}"))
                assert response.status_code == 202

            deadline = time.monotonic() + 5
            while len(started) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert len(started) == 2  # bounded by triage_workers

            t0 = time.monotonic()
            response = signed_post(client, make_webhook_payload(event_id="fast"))
            elapsed = time.monotonic() - t0

            assert response.status_code == 202
            # Generous bound: a blocked request would take the
            # full LLM wait (10 s); a slow CI machine still answers well under 3 s.
            assert elapsed < 3.0
            release.set()
    finally:
        release.set()
        engine.dispose()


# logging


def test_create_app_configures_info_logging_for_app_loggers():
    from app.main import create_app

    create_app(engine=None)
    app_logger = logging.getLogger("app")

    assert logging.getLogger("app.api.webhooks").getEffectiveLevel() == logging.INFO
    assert any(getattr(h, "_triage_handler", False) for h in app_logger.handlers)

    create_app(engine=None)  # idempotent: no duplicate handlers
    assert sum(getattr(h, "_triage_handler", False) for h in app_logger.handlers) == 1


# restart sweep


def _incident(session_factory, event_id, state, age):
    from app.models import Incident

    with session_factory() as s:
        incident = Incident(
            event_id=event_id,
            source="laravel",
            order_id="1",
            customer_phone_masked="+62812****7890",
            status="delayed",
            message="belum sampai",
            occurred_at=datetime(2026, 12, 11, tzinfo=UTC),
            created_at=datetime.now(UTC) - age,
            state=state,
            raw_payload={},
        )
        s.add(incident)
        s.commit()
        return incident.id


def test_startup_requeues_stale_received_incidents(engine, session_factory):
    from app.main import create_app
    from app.models import Incident
    from app.services.triage_runner import stale_received_after

    old = stale_received_after(create_app(engine=engine).state.settings) + timedelta(minutes=1)
    stale = _incident(session_factory, "stale", "received", old)
    fresh = _incident(session_factory, "fresh", "received", timedelta(seconds=1))
    done = _incident(session_factory, "done", "triaged", old)

    with TestClient(create_app(engine=engine, triage_workers=0)):
        pass

    with session_factory() as s:
        states = {i.id: i.state for i in s.scalars(select(Incident))}
    assert states[stale] == "needs_review"  # LLM disabled in tests -> fallback
    assert states[fresh] == "received"
    assert states[done] == "triaged"


def test_stale_threshold_is_twice_the_llm_budget():
    from app.config import Settings
    from app.services.triage_runner import stale_received_after

    settings = Settings(_env_file=None, llm_timeout_seconds=30, llm_max_retries=1)

    assert stale_received_after(settings) >= timedelta(seconds=2 * 30 * 2)


# SQL parameters hidden outside local


def test_engine_hides_sql_parameters_when_requested():
    from app.db import init_db, make_engine, make_session_factory
    from app.models import Incident

    engine = make_engine("sqlite://", hide_parameters=True)
    init_db(engine)
    factory = make_session_factory(engine)

    with factory() as s:
        s.add(
            Incident(
                event_id="x",
                source=None,
                order_id="1",
                customer_phone_masked="m",
                status="delayed",
                message="SECRET-MESSAGE",
                occurred_at=datetime.now(UTC),
                raw_payload={},
            )
        )
        with pytest.raises(IntegrityError) as exc:
            s.commit()

    assert "SECRET-MESSAGE" not in str(exc.value)
    engine.dispose()


def test_create_app_hides_parameters_outside_local(monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WEBHOOK_SECRET", "p" * 40)
    get_settings.cache_clear()
    try:
        assert create_app().state.engine.hide_parameters is True
    finally:
        get_settings.cache_clear()


def test_local_engine_shows_parameters():
    from app.main import create_app

    assert create_app().state.engine.hide_parameters is False


# webhook secret safety


@pytest.mark.parametrize("secret", ["change-me", "short-secret", "x" * 31, ""])
def test_non_local_env_refuses_weak_webhook_secret(secret):
    from app.config import Settings
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="WEBHOOK_SECRET"):
        Settings(_env_file=None, app_env="production", webhook_secret=secret)


def test_non_local_env_accepts_strong_secret_and_local_accepts_default():
    from app.config import Settings

    assert Settings(_env_file=None, app_env="production", webhook_secret="s" * 32)
    assert Settings(_env_file=None, app_env="local", webhook_secret="change-me")


def test_error_message_does_not_echo_the_secret():
    from app.config import Settings
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, app_env="staging", webhook_secret="WEAK-SENTINEL")

    assert "WEAK-SENTINEL" not in str(exc.value)


# Stale threshold and restart recovery


def test_stale_budget_includes_the_connect_timeout():
    from app.config import Settings
    from app.services.triage_runner import stale_received_after

    settings = Settings(_env_file=None, llm_timeout_seconds=30, llm_max_retries=1)

    # per attempt: 10 s connect + 30 s deadline; 2 attempts; 5 s max retry wait
    assert stale_received_after(settings) == timedelta(seconds=2 * ((10 + 30) * 2 + 5))


def test_work_cancelled_at_shutdown_is_triaged_soon_after_restart(
    tmp_path, monkeypatch, signed_post, make_webhook_payload
):
    """Deploy: queued triages are cancelled and the running one is interrupted
    (nothing stored); the restarted process picks all of them up once they pass
    the stale threshold, without waiting for another restart.

    "Once they pass the threshold" is driven by an injected clock, not by real
    elapsed time, so a slow CI machine cannot make the rows stale before the
    startup sweep and flake the test.
    """
    from app.config import get_settings
    from app.db import init_db, make_engine, make_session_factory
    from app.main import create_app
    from app.models import Incident
    from app.services import triage_runner
    from app.services.llm_client import LLMTimeout

    monkeypatch.setenv("TRIAGE_SWEEP_INTERVAL_SECONDS", "0.05")
    get_settings.cache_clear()
    clock = {"offset": timedelta(0)}
    real_utcnow = triage_runner.utcnow
    monkeypatch.setattr(triage_runner, "utcnow", lambda: real_utcnow() + clock["offset"])
    engine = make_engine(f"sqlite:///{tmp_path / 'restart.db'}")
    init_db(engine)
    factory = make_session_factory(engine)
    release = threading.Event()
    started = threading.Event()

    class BlockingLLM:
        def complete(self, messages):
            started.set()
            release.wait(5)
            raise LLMTimeout("t")

    def states():
        with factory() as s:
            return [i.state for i in s.scalars(select(Incident).order_by(Incident.id))]

    try:
        with TestClient(create_app(engine=engine, llm_client=BlockingLLM(), triage_workers=1)) as c:
            for i in range(3):
                assert signed_post(c, make_webhook_payload(event_id=f"r-{i}")).status_code == 202
            assert started.wait(5)
            # The running triage ends in the fallback during shutdown: not stored.
            threading.Timer(0.1, release.set).start()
        assert states() == ["received"] * 3  # 1 interrupted + 2 cancelled

        with TestClient(create_app(engine=engine, triage_workers=1)):
            time.sleep(0.2)  # several sweeps run; the rows are not stale yet
            assert states() == ["received"] * 3
            clock["offset"] = triage_runner.stale_received_after(get_settings()) * 2
            deadline = time.monotonic() + 10
            while "received" in states() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert states() == ["needs_review"] * 3
    finally:
        release.set()
        get_settings.cache_clear()
        engine.dispose()


def test_main_does_not_re_export_stale_received_after():
    """The helper lives in app.services.triage_runner only."""
    import app.main

    assert "stale_received_after" not in app.main.__all__
    assert not hasattr(app.main, "stale_received_after")
