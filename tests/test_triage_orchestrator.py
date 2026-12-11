"""Orchestrator unit tests: run_triage(session_factory, incident_id, llm_client)."""

import json
import threading
import time
from datetime import UTC, datetime

import pytest
from app.services.llm_client import LLMDisabled, LLMResponse, LLMTimeout

GOOD = {
    "category": "payment_issue",
    "priority": "medium",
    "sentiment": "neutral",
    "summary": "Pembayaran belum terverifikasi.",
    "suggested_action": "Cek mutasi rekening.",
    "requires_human": False,
    "confidence": 0.8,
}


class FakeLLM:
    def __init__(self, result=None, exc=None):
        self.result = result
        self.exc = exc
        self.messages = []

    def complete(self, messages):
        self.messages.append(messages)
        if self.exc:
            raise self.exc
        return LLMResponse(
            content=self.result, model="wf/fake", usage=None, latency_ms=5, attempts=1
        )


def _add_incident(session_factory, **overrides):
    from app.models import Incident

    fields = {
        "event_id": "evt-1",
        "source": "laravel",
        "order_id": "999",
        "customer_phone_masked": "+62812****7890",
        "status": "delayed",
        "previous_status": "processing",
        "message": "belum sampai",
        "occurred_at": datetime(2026, 12, 11, tzinfo=UTC),
        "raw_payload": {},
    }
    fields.update(overrides)
    with session_factory() as s:
        incident = Incident(**fields)
        s.add(incident)
        s.commit()
        return incident.id


def _get(session_factory, incident_id):
    from app.models import Incident

    with session_factory() as s:
        return s.get(Incident, incident_id)


def test_llm_result_is_persisted(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)

    run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))

    row = _get(session_factory, incident_id)
    assert (row.triage_source, row.state, row.category) == ("llm", "triaged", "payment_issue")


def test_llm_receives_only_incident_fields_not_phone(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    llm = FakeLLM(json.dumps(GOOD))

    run_triage(session_factory, incident_id, llm)

    text = json.dumps(llm.messages)
    assert "999" in text and "belum sampai" in text
    assert "+62" not in text and "7890" not in text


def test_missing_incident_is_logged_and_ignored(session_factory, caplog):
    from app.services.triage import run_triage

    llm = FakeLLM(json.dumps(GOOD))

    run_triage(session_factory, 12345, llm)

    assert llm.messages == []
    assert "12345" in caplog.text


@pytest.mark.parametrize("state", ["acknowledged", "resolved"])
def test_state_set_by_an_agent_is_not_downgraded(session_factory, state):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory, state=state)

    run_triage(session_factory, incident_id, FakeLLM(exc=LLMTimeout("t")))

    row = _get(session_factory, incident_id)
    assert row.state == state
    assert row.triage_source == "fallback"
    assert row.category == "delivery_delay"


def test_retriage_success_clears_previous_error(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    run_triage(session_factory, incident_id, FakeLLM(exc=LLMDisabled("off")))
    assert _get(session_factory, incident_id).triage_error.startswith("LLMDisabled")

    run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))

    row = _get(session_factory, incident_id)
    assert (row.state, row.triage_source, row.triage_error) == ("triaged", "llm", None)


def test_unexpected_llm_client_exception_falls_back(session_factory, caplog):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)

    run_triage(session_factory, incident_id, FakeLLM(exc=ValueError("weird")))

    row = _get(session_factory, incident_id)
    assert (row.triage_source, row.state) == ("fallback", "needs_review")
    assert row.triage_error.startswith("ValueError")
    assert any(r.exc_info for r in caplog.records)


def test_unexpected_exception_message_is_not_stored_or_shown(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    leak = "secret-ish detail +6281234567890 from some library"

    run_triage(session_factory, incident_id, FakeLLM(exc=ValueError(leak)))

    assert _get(session_factory, incident_id).triage_error == "ValueError"


def test_run_triage_never_raises_even_if_database_fails():
    from app.services.triage import run_triage

    def broken_factory():
        raise RuntimeError("db down")

    run_triage(broken_factory, 1, FakeLLM(json.dumps(GOOD)))  # must not raise


def test_triage_error_is_bounded(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)

    run_triage(session_factory, incident_id, FakeLLM(exc=ValueError("x" * 5000)))

    assert len(_get(session_factory, incident_id).triage_error) <= 500


# TriageRunner


def test_inline_runner_runs_immediately(session_factory):
    from app.services.triage_runner import TriageRunner

    incident_id = _add_incident(session_factory)
    runner = TriageRunner(session_factory, FakeLLM(json.dumps(GOOD)), workers=0)

    runner.submit(incident_id)

    assert _get(session_factory, incident_id).state == "triaged"
    runner.shutdown()


def test_executor_runner_runs_off_thread_and_bounds_concurrency(monkeypatch):
    from app.services import triage
    from app.services.triage_runner import TriageRunner

    release = threading.Event()
    running = []
    lock = threading.Lock()
    peak = []

    def slow(factory, incident_id, llm_client, **kwargs):
        with lock:
            running.append(incident_id)
            peak.append(len(running))
        release.wait(5)
        with lock:
            running.remove(incident_id)

    monkeypatch.setattr(triage, "run_triage", slow)
    runner = TriageRunner(lambda: None, None, workers=2)

    futures = [runner.submit(i) for i in range(5)]  # returns immediately
    assert not any(f.done() for f in futures)
    deadline = time.monotonic() + 5
    while len(running) < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    release.set()
    for f in futures:
        f.result(timeout=5)

    assert max(peak) == 2
    runner.shutdown()


# Store failures, agent races, retriage fallback, log context


def _data_error():
    from sqlalchemy.exc import DataError

    return DataError("UPDATE incidents ...", {}, Exception("invalid byte sequence"))


def test_store_failure_after_llm_success_is_retried_then_falls_back(session_factory, monkeypatch):
    from app.services import triage

    incident_id = _add_incident(session_factory)
    real_store = triage._store
    attempts = []

    def failing_for_llm(factory, iid, outcome):
        attempts.append(outcome.source.value)
        if outcome.source.value == "llm":
            raise _data_error()
        return real_store(factory, iid, outcome)

    monkeypatch.setattr(triage, "_store", failing_for_llm)

    triage.run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))

    row = _get(session_factory, incident_id)
    assert attempts == ["llm", "llm", "fallback"]  # one retry, then the fallback
    assert (row.state, row.triage_source) == ("needs_review", "fallback")
    assert row.triage_error == "StoreError: DataError"
    assert row.category == "delivery_delay"  # rule-based, from status delayed


def test_store_failure_that_recovers_on_retry_keeps_the_llm_result(session_factory, monkeypatch):
    from app.services import triage

    incident_id = _add_incident(session_factory)
    real_store = triage._store
    attempts = []

    def fails_once(factory, iid, outcome):
        attempts.append(outcome.source.value)
        if len(attempts) == 1:
            raise _data_error()
        return real_store(factory, iid, outcome)

    monkeypatch.setattr(triage, "_store", fails_once)

    triage.run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))

    row = _get(session_factory, incident_id)
    assert attempts == ["llm", "llm"]
    assert (row.state, row.triage_source, row.triage_error) == ("triaged", "llm", None)


def test_store_failing_every_time_is_logged_with_incident_id(session_factory, monkeypatch, caplog):
    from app.services import triage

    incident_id = _add_incident(session_factory)

    def always_fails(factory, iid, outcome):
        raise _data_error()

    monkeypatch.setattr(triage, "_store", always_fails)

    triage.run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))  # no raise

    assert _get(session_factory, incident_id).state == "received"  # sweep recovers it
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert errors and all(r.incident_id == incident_id for r in errors)


def test_llm_text_with_nul_and_lone_surrogate_is_stored(session_factory):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    content = json.dumps(GOOD).replace(
        json.dumps(GOOD["summary"]), '"ringkasan \\u0000 dengan \\ud800 aneh"'
    )

    run_triage(session_factory, incident_id, FakeLLM(content))

    row = _get(session_factory, incident_id)
    assert (row.state, row.triage_source) == ("triaged", "llm")
    assert "\x00" not in row.summary
    row.summary.encode("utf-8")


def _inject_state_before_triage_write(engine, incident_id, state):
    """Simulate an agent PATCH landing between the triage's read and its write."""
    from sqlalchemy import event

    fired = []

    def before(conn, cursor, statement, params, context, executemany):
        if not fired and statement.lstrip().upper().startswith("UPDATE INCIDENTS"):
            fired.append(1)
            cursor.execute("UPDATE incidents SET state = ? WHERE id = ?", (state, incident_id))

    event.listen(engine, "before_cursor_execute", before)
    return fired


@pytest.mark.parametrize(
    "llm", [FakeLLM(json.dumps(GOOD)), FakeLLM(exc=LLMTimeout("t"))], ids=["llm", "fallback"]
)
def test_agent_state_written_during_store_is_not_overwritten(engine, session_factory, llm):
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    fired = _inject_state_before_triage_write(engine, incident_id, "acknowledged")

    run_triage(session_factory, incident_id, llm)

    row = _get(session_factory, incident_id)
    assert fired
    assert row.state == "acknowledged"
    assert row.triage_source is not None  # triage fields still written


@pytest.mark.parametrize(("state", "expected"), [("received", "triaged"), ("acknowledged",) * 2])
def test_retriage_fallback_keeps_an_earlier_llm_result(session_factory, state, expected):
    from app.models import Incident
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    run_triage(session_factory, incident_id, FakeLLM(json.dumps(GOOD)))
    first = _get(session_factory, incident_id)
    with session_factory() as s:  # retriage resets triaged -> received, or keeps acknowledged
        s.get(Incident, incident_id).state = state
        s.commit()

    run_triage(session_factory, incident_id, FakeLLM(exc=LLMTimeout("t")))

    row = _get(session_factory, incident_id)
    assert row.state == expected
    assert row.triage_source == "llm"
    assert (row.category, row.priority, row.summary) == (
        "payment_issue",
        "medium",
        GOOD["summary"],
    )
    assert row.triage_error.startswith("LLMTimeout")
    assert row.triaged_at == first.triaged_at


@pytest.mark.parametrize(
    "llm_kind", ["http-503", "unexpected-exception"], ids=["llm-client", "orchestrator"]
)
def test_every_triage_log_line_carries_the_incident_id(
    session_factory, make_llm_client, caplog, llm_kind
):
    import logging

    import httpx
    from app.services.triage import run_triage

    incident_id = _add_incident(session_factory)
    llm = (
        make_llm_client(lambda r: httpx.Response(503))
        if llm_kind == "http-503"
        else FakeLLM(exc=ValueError("weird"))
    )
    caplog.set_level(logging.INFO, logger="app")

    run_triage(session_factory, incident_id, llm)

    records = [r for r in caplog.records if r.name.startswith("app.services")]
    assert len(records) >= 2
    for record in records:
        assert record.incident_id == incident_id
        assert f"incident_id={incident_id}" in record.getMessage()


# TriageRunner: in-flight tracking, shutdown, periodic sweep


def _aged_incident(session_factory, event_id):
    from datetime import timedelta

    return _add_incident(
        session_factory, event_id=event_id, created_at=datetime.now(UTC) - timedelta(hours=1)
    )


def _blocking_run_triage(monkeypatch):
    from app.services import triage

    release = threading.Event()
    started = threading.Event()
    calls = []

    def blocking(factory, incident_id, llm_client, **kwargs):
        calls.append(incident_id)
        started.set()
        release.wait(5)

    monkeypatch.setattr(triage, "run_triage", blocking)
    return release, started, calls


def test_sweep_does_not_resubmit_incidents_queued_or_running_here(session_factory, monkeypatch):
    from datetime import timedelta

    from app.services.triage_runner import TriageRunner

    release, started, calls = _blocking_run_triage(monkeypatch)
    running, queued, idle = (_aged_incident(session_factory, f"e{i}") for i in range(3))
    runner = TriageRunner(session_factory, None, workers=1)
    try:
        runner.submit(running)
        assert started.wait(5)
        runner.submit(queued)

        assert runner.resubmit_stale(timedelta(0)) == [idle]
    finally:
        release.set()
        runner.shutdown(wait=True)

    assert sorted(calls) == sorted([running, queued, idle])


def test_submitting_an_already_queued_incident_is_a_no_op(session_factory, monkeypatch):
    from app.services.triage_runner import TriageRunner

    release, started, calls = _blocking_run_triage(monkeypatch)
    runner = TriageRunner(session_factory, None, workers=1)
    try:
        runner.submit(1)
        assert started.wait(5)
        runner.submit(2)
        runner.submit(2)  # still queued: skipped
        runner.submit(1)  # running: a new request (e.g. retriage) is queued again
    finally:
        release.set()
        runner.shutdown(wait=True)

    assert sorted(calls) == [1, 1, 2]


def test_shutdown_logs_how_many_queued_triages_were_cancelled(session_factory, monkeypatch, caplog):
    import logging

    from app.services.triage_runner import TriageRunner

    caplog.set_level(logging.INFO, logger="app.services.triage_runner")
    release, started, calls = _blocking_run_triage(monkeypatch)
    runner = TriageRunner(session_factory, None, workers=1)
    for i in range(4):
        runner.submit(i)
    assert started.wait(5)

    runner.shutdown(wait=False, timeout=0)  # don't wait for the blocked running one
    release.set()

    [record] = [r for r in caplog.records if "cancelled" in r.getMessage()]
    assert record.cancelled == 3
    assert calls == [0]


def test_periodic_sweep_picks_up_stale_incidents_and_stops_on_shutdown(tmp_path):
    import time
    from datetime import timedelta

    from app.db import init_db, make_engine, make_session_factory
    from app.services.triage_runner import TriageRunner

    engine = make_engine(f"sqlite:///{tmp_path / 'sweep.db'}")
    init_db(engine)
    factory = make_session_factory(engine)
    runner = TriageRunner(factory, FakeLLM(exc=LLMTimeout("t")), workers=1)
    try:
        runner.start_sweeper(interval=0.02, older_than=timedelta(0))
        incident_id = _add_incident(factory)  # added after start: only the sweeper sees it

        deadline = time.monotonic() + 5
        while _get(factory, incident_id).state == "received" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert _get(factory, incident_id).state == "needs_review"
    finally:
        runner.shutdown(wait=True)
        engine.dispose()

    assert not runner.sweeper_alive
