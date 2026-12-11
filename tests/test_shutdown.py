"""Shutdown order and triages interrupted by shutdown.

Lifespan exit: stop the sweeper and cancel queued triages, wait (bounded) for
the running ones, only then close the LLM client and dispose the engine. A
triage that ends in the fallback because the runner is stopping, or because the
LLM client was closed under it, stores nothing: the row stays ``received`` for
the stale sweep of the next process.
"""

import json
import logging
import threading
import time
from datetime import UTC, datetime

import httpx
import pytest
from app.models import Incident
from app.services.llm_client import LLMResponse, LLMTimeout
from fastapi.testclient import TestClient

GOOD = {
    "category": "delivery_delay",
    "priority": "high",
    "sentiment": "negative",
    "summary": "Pesanan terlambat",
    "suggested_action": "Cek kurir",
    "requires_human": False,
    "confidence": 0.9,
}


class GatedLLM:
    """Blocks in complete() until ``release`` is set, then answers or raises."""

    def __init__(self, exc: Exception | None = None) -> None:
        self.exc = exc
        self.started = threading.Event()
        self.release = threading.Event()
        self.events: list[str] = []

    def complete(self, messages):
        self.events.append("complete-start")
        self.started.set()
        self.release.wait(5)
        self.events.append("complete-end")
        if self.exc is not None:
            raise self.exc
        return LLMResponse(json.dumps(GOOD), "m", None, 5, 1)

    def close(self):
        self.events.append("close")


@pytest.fixture
def file_factory(tmp_path):
    """File-backed SQLite: worker threads get their own connections."""
    from app.db import init_db, make_engine, make_session_factory

    engine = make_engine(f"sqlite:///{tmp_path / 'shutdown.db'}")
    init_db(engine)
    yield engine, make_session_factory(engine)
    engine.dispose()


def _add(factory, event_id="evt-sd") -> int:
    with factory() as s:
        incident = Incident(
            event_id=event_id,
            source="laravel",
            order_id="1",
            customer_phone_masked="+62812****7890",
            status="delayed",
            message="belum sampai",
            occurred_at=datetime(2026, 12, 11, tzinfo=UTC),
            state="received",
            raw_payload={},
        )
        s.add(incident)
        s.commit()
        return incident.id


def _row(factory, incident_id):
    with factory() as s:
        return s.get(Incident, incident_id)


def test_runner_stopping_leaves_a_fallback_unstored(file_factory):
    from app.services.triage_runner import TriageRunner

    _, factory = file_factory
    incident_id = _add(factory)
    llm = GatedLLM(exc=LLMTimeout("t"))
    runner = TriageRunner(factory, llm, workers=1)
    future = runner.submit(incident_id)
    assert llm.started.wait(5)

    runner.shutdown(timeout=0)  # stopping; the running triage is still in the LLM call
    llm.release.set()
    future.result(timeout=5)

    row = _row(factory, incident_id)
    assert (row.state, row.triage_source, row.triage_error) == ("received", None, None)
    assert row.triage_runs == 0


def test_llm_result_that_lands_while_stopping_is_still_stored(file_factory):
    from app.services.triage_runner import TriageRunner

    _, factory = file_factory
    incident_id = _add(factory)
    llm = GatedLLM()
    runner = TriageRunner(factory, llm, workers=1)
    future = runner.submit(incident_id)
    assert llm.started.wait(5)

    runner.shutdown(timeout=0)
    llm.release.set()
    future.result(timeout=5)

    assert _row(factory, incident_id).state == "triaged"


def test_shutdown_wait_for_running_triages_is_bounded(file_factory):
    from app.services.triage_runner import TriageRunner

    _, factory = file_factory
    llm = GatedLLM(exc=LLMTimeout("t"))
    runner = TriageRunner(factory, llm, workers=1)
    runner.submit(_add(factory))
    assert llm.started.wait(5)

    t0 = time.monotonic()
    runner.shutdown(timeout=0.2)
    elapsed = time.monotonic() - t0
    llm.release.set()

    assert 0.15 <= elapsed < 3.0


def test_app_shutdown_waits_for_running_triage_before_closing_the_llm_client(
    file_factory, signed_post, make_webhook_payload
):
    from app.main import create_app

    engine, factory = file_factory
    llm = GatedLLM()
    with TestClient(create_app(engine=engine, llm_client=llm, triage_workers=1)) as client:
        incident_id = signed_post(client, make_webhook_payload()).json()["incident_id"]
        assert llm.started.wait(5)
        threading.Timer(0.2, llm.release.set).start()

    assert llm.events == ["complete-start", "complete-end", "close"]
    assert _row(factory, incident_id).state == "triaged"


def test_closed_llm_client_fails_fast_without_network(make_llm_client):
    from app.services.llm_client import LLMClientClosed

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    client = make_llm_client(handler)
    client.close()

    with pytest.raises(LLMClientClosed):
        client.complete([{"role": "user", "content": "x"}])
    assert calls == []
    assert client._http is None  # not silently recreated after close


def test_client_closed_mid_request_is_reported_as_closed(make_llm_client):
    from app.services.llm_client import LLMClientClosed

    holder = {}

    def handler(request):
        holder["client"].close()  # app shutdown closes the pool under the request
        raise httpx.ReadError("pool closed")

    client = make_llm_client(handler)
    holder["client"] = client

    with pytest.raises(LLMClientClosed):
        client.complete([{"role": "user", "content": "x"}])
    assert client.breaker.state == "closed"  # shutdown is not a provider failure


def test_triage_on_a_closed_client_stores_nothing_and_logs_no_error(
    session_factory, make_llm_client, caplog
):
    from app.services.triage import run_triage

    caplog.set_level(logging.INFO, logger="app")
    incident_id = _add(session_factory)
    client = make_llm_client(lambda request: httpx.Response(500))
    client.close()

    run_triage(session_factory, incident_id, client)

    row = _row(session_factory, incident_id)
    assert (row.state, row.triage_error, row.triage_runs) == ("received", None, 0)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("shutdown" in r.getMessage() for r in caplog.records)
