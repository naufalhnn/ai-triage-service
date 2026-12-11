"""Shared fixtures.

Database rules for tests:

- Every test gets a fresh in-memory SQLite database (``engine`` fixture). It
  uses a StaticPool, so ALL sessions in a test share ONE connection: closing or
  rolling back any session discards rows another session only flushed.
  Commit test data before calling ``client`` (and before opening another
  session); never rely on flushed-but-uncommitted rows.
- Use ``client`` (built with ``create_app(engine=engine)``) or the
  ``session_factory`` / ``db_session`` fixtures. The module-level
  ``app.main.app`` is poisoned per test, so code that bypasses
  ``app.state.session_factory`` fails loudly instead of using another database.
"""

import copy
import hashlib
import hmac
import json
import os

import pytest
from app.config import Settings  # side-effect free (get_settings is lazy)
from fastapi.testclient import TestClient

# Hermetic settings: Settings env vars are cleared, .env is not read, these values
# are forced. Override with monkeypatch.setenv + get_settings.cache_clear().
TEST_WEBHOOK_SECRET = "test-secret"
PINNED_ENV = {
    "APP_ENV": "local",
    "LOG_LEVEL": "INFO",
    "DATABASE_URL": "sqlite://",
    "LLM_ENABLED": "false",
    "WEBHOOK_SECRET": TEST_WEBHOOK_SECRET,
    "TRIAGE_SWEEP_INTERVAL_SECONDS": "0",
}
for _name in list(os.environ):
    if _name.lower() in Settings.model_fields:
        del os.environ[_name]
os.environ.update(PINNED_ENV)
Settings.model_config["env_file"] = None

# Header the dashboard sends on state-changing calls (CSRF guard, PRD F6).
XHR_HEADERS = {"X-Requested-With": "XMLHttpRequest"}

WEBHOOK_PATH = "/api/webhooks/incidents"
VALID_WEBHOOK_PAYLOAD = {
    "event_id": "7f1c2e4a-1b2c-4d5e-9f00-123456789abc",
    "source": "laravel-order-service",
    "order_id": 12345,
    "customer_phone": "+6281234567890",
    "status": "delayed",
    "previous_status": "processing",
    "message": "Pesanan saya belum sampai sudah 5 hari",
    "occurred_at": "2026-12-11T09:30:00+07:00",
}

_POISON_MSG = (
    "module-level app.main.app database used in a test; use the per-test "
    "`client`/`session_factory` fixtures or create_app(engine=...)"
)


class _PoisonedEngine:
    def __getattr__(self, name):
        raise RuntimeError(_POISON_MSG)


def _poisoned_session_factory(*args, **kwargs):
    raise RuntimeError(_POISON_MSG)


@pytest.fixture(autouse=True)
def _poison_module_level_app():
    # Manual save/restore: pytest's monkeypatch restores via the instance
    # __dict__, which Starlette's State does not use (undo would delete them).
    from app.main import app

    saved = (app.state.engine, app.state.session_factory)
    app.state.engine = _PoisonedEngine()
    app.state.session_factory = _poisoned_session_factory
    try:
        yield
    finally:
        app.state.engine, app.state.session_factory = saved


@pytest.fixture
def engine():
    """Fresh in-memory SQLite database per test, schema already created."""
    from app.db import init_db, make_engine

    eng = make_engine("sqlite://")
    init_db(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    from app.db import make_session_factory

    return make_session_factory(engine)


@pytest.fixture
def db_session(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(engine):
    """TestClient whose app (and its get_db) is bound to this test's database."""
    from app.main import create_app

    with TestClient(create_app(engine=engine, triage_workers=0)) as c:
        yield c


# Webhook helpers


def make_webhook_payload(*, drop: tuple[str, ...] = (), **overrides) -> dict:
    """Valid PRD F1 payload with ``overrides`` applied and ``drop`` fields removed."""
    payload = copy.deepcopy(VALID_WEBHOOK_PAYLOAD)
    payload.update(overrides)
    for key in drop:
        payload.pop(key, None)
    return payload


def sign_body(body: bytes, secret: str = TEST_WEBHOOK_SECRET) -> str:
    """X-Signature value, computed independently of app.services.signature."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def signed_post(
    client,
    payload=None,
    *,
    secret: str = TEST_WEBHOOK_SECRET,
    body: bytes | None = None,
    signed_body: bytes | None = None,
    signature: str | bytes | None = None,
    omit_signature: bool = False,
):
    """POST to the webhook with a valid HMAC signature unless told otherwise.

    body:          raw bytes to send (default: JSON of ``payload``)
    signed_body:   bytes to sign instead of ``body`` (simulates tampering)
    signature:     explicit X-Signature header value
    omit_signature: send no X-Signature header at all
    """
    if body is None:
        body = json.dumps(payload if payload is not None else make_webhook_payload()).encode()
    headers = {"Content-Type": "application/json"}
    if not omit_signature:
        if signature is None:
            signature = sign_body(signed_body if signed_body is not None else body, secret)
        headers["X-Signature"] = signature
    return client.post(WEBHOOK_PATH, content=body, headers=headers)


@pytest.fixture(name="signed_post")
def signed_post_fixture():
    """``signed_post(client, payload, secret=..., ...)``; see conftest.signed_post."""
    return signed_post


@pytest.fixture(name="make_webhook_payload")
def make_webhook_payload_fixture():
    """``make_webhook_payload(drop=("field",), **overrides)``."""
    return make_webhook_payload


@pytest.fixture
def triage_calls(monkeypatch):
    """Record triage submissions instead of running them; returns the incident ids."""
    from app.services.triage_runner import TriageRunner

    calls = []
    monkeypatch.setattr(TriageRunner, "submit", lambda self, incident_id: calls.append(incident_id))
    return calls


def llm_settings(**overrides):
    """Settings with the LLM enabled, for clients built on a MockTransport."""
    from app.config import Settings

    values = {
        "llm_enabled": True,
        "llm_api_key": "sk-test-key",
        "llm_base_url": "https://llm.test/v1",
        "llm_model": "wf/test-model",
        "llm_timeout_seconds": 5.0,
        "llm_max_retries": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def make_llm_client():
    """``make_llm_client(handler, **settings)``: LLMClient on httpx.MockTransport, no sleeps."""
    import httpx
    from app.services.llm_client import LLMClient

    def factory(handler, **settings):
        return LLMClient(
            llm_settings(**settings), transport=httpx.MockTransport(handler), sleep=lambda s: None
        )

    return factory


@pytest.fixture
def make_client(engine):
    """``make_client(llm_client=None, triage_workers=0)``: TestClient on this test's DB.

    triage_workers=0 runs triage inline after the response, so assertions see results.
    """
    from app.main import create_app

    clients = []

    def factory(llm_client=None, triage_workers=0):
        c = TestClient(
            create_app(engine=engine, llm_client=llm_client, triage_workers=triage_workers)
        )
        c.__enter__()
        clients.append(c)
        return c

    yield factory
    for c in clients:
        c.__exit__(None, None, None)
