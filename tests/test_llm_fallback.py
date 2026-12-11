"""End to end: webhook -> triage -> LLM (MockTransport) or rule-based fallback (PRD F2, F5)."""

import json
import logging

import httpx
import pytest
from sqlalchemy import select

LLM_OUTPUT = {
    "category": "delivery_delay",
    "priority": "high",
    "sentiment": "negative",
    "summary": "Pesanan terlambat 5 hari.",
    "suggested_action": "Hubungi kurir untuk estimasi baru.",
    "requires_human": False,
    "confidence": 0.9,
}


def _completion(content: str, finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "wf/test-model",
            "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
            "usage": {"total_tokens": 10},
        },
    )


def _row(session_factory):
    from app.models import Incident

    with session_factory() as s:
        return s.scalars(select(Incident)).one()


def _llm_returns(content):
    return lambda request: _completion(content)


def _raise(exc):
    def handler(request):
        raise exc

    return handler


# success


def test_llm_success_is_stored_as_triaged(
    make_client, make_llm_client, signed_post, session_factory
):
    client = make_client(make_llm_client(_llm_returns(json.dumps(LLM_OUTPUT))))

    assert signed_post(client).status_code == 202

    row = _row(session_factory)
    assert row.triage_source == "llm"
    assert row.state == "triaged"
    assert row.category == "delivery_delay"
    assert row.priority == "high"
    assert row.sentiment == "negative"
    assert row.summary == "Pesanan terlambat 5 hari."
    assert row.suggested_action == "Hubungi kurir untuk estimasi baru."
    assert row.requires_human is False
    assert row.confidence == 0.9
    assert row.triage_error is None
    assert row.triaged_at is not None


def test_fenced_llm_output_is_accepted(make_client, make_llm_client, signed_post, session_factory):
    content = "```json\n" + json.dumps(LLM_OUTPUT) + "\n```"
    client = make_client(make_llm_client(_llm_returns(content)))

    signed_post(client)

    assert _row(session_factory).triage_source == "llm"


@pytest.mark.parametrize(
    ("overrides", "requires_human"),
    [
        ({"priority": "critical"}, True),
        ({"confidence": 0.59}, True),
        ({"requires_human": True}, True),
        ({"confidence": 0.6}, False),
    ],
)
def test_requires_human_is_escalated_for_critical_or_low_confidence(
    make_client, make_llm_client, signed_post, session_factory, overrides, requires_human
):
    content = json.dumps(LLM_OUTPUT | overrides)
    client = make_client(make_llm_client(_llm_returns(content)))

    signed_post(client)

    row = _row(session_factory)
    assert row.requires_human is requires_human
    assert row.state == "triaged"


def test_prompt_sent_to_llm_contains_no_phone(
    make_client, make_llm_client, signed_post, make_webhook_payload
):
    seen = []

    def handler(request):
        seen.append(request.content.decode())
        return _completion(json.dumps(LLM_OUTPUT))

    client = make_client(make_llm_client(handler))
    payload = make_webhook_payload(message="Tolong telepon saya di 0812 3456 7890 ya")
    signed_post(client, payload)

    [body] = seen
    digits = "".join(ch for ch in body if ch.isdigit())
    assert "81234567890" not in digits
    assert "****" not in body  # masked form is not sent either
    assert "customer_phone" not in body
    assert "Tolong telepon saya" in body


# failures -> fallback

FAILURES = {
    "timeout": (_raise(httpx.ReadTimeout("timed out")), "LLMTimeout"),
    "connect": (_raise(httpx.ConnectError("refused")), "LLMUnavailable"),
    "503": (lambda r: httpx.Response(503), "LLMUnavailable"),
    "429": (lambda r: httpx.Response(429), "LLMUnavailable"),
    "401": (lambda r: httpx.Response(401), "LLMAuthError"),
    "400": (lambda r: httpx.Response(400), "LLMBadResponse"),
    "non-json-body": (lambda r: httpx.Response(200, text="<html>"), "LLMBadResponse"),
    "empty-content": (_llm_returns("   "), "LLMBadResponse"),
    "cut-by-length": (
        lambda r: _completion(json.dumps(LLM_OUTPUT)[:40], finish_reason="length"),
        "LLMBadResponse",
    ),
    "non-json-content": (_llm_returns("Maaf, saya tidak bisa."), "TriageParseError"),
    "invalid-enum": (
        _llm_returns(json.dumps(LLM_OUTPUT | {"category": "order_delay"})),
        "TriageParseError",
    ),
    "missing-field": (
        _llm_returns(json.dumps({k: v for k, v in LLM_OUTPUT.items() if k != "priority"})),
        "TriageParseError",
    ),
}


@pytest.mark.parametrize(("handler", "error"), FAILURES.values(), ids=FAILURES.keys())
def test_llm_failure_stores_rule_based_fallback(
    make_client, make_llm_client, signed_post, session_factory, handler, error
):
    client = make_client(make_llm_client(handler))

    response = signed_post(client)

    assert response.status_code == 202
    row = _row(session_factory)
    assert row.triage_source == "fallback"
    assert row.state == "needs_review"
    assert row.triage_error.startswith(error + ":")
    # PRD F5: status delayed, no angry keyword -> delivery_delay / medium
    assert (row.category, row.priority) == ("delivery_delay", "medium")
    assert row.requires_human is True
    assert row.confidence == 0.0
    assert row.summary and row.suggested_action
    assert row.triaged_at is not None


def test_llm_timeout_is_retried_then_falls_back(
    make_client, make_llm_client, signed_post, session_factory
):
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ReadTimeout("timed out")

    client = make_client(make_llm_client(handler, llm_max_retries=1))

    assert signed_post(client).status_code == 202

    assert len(calls) == 2  # 1 attempt + LLM_MAX_RETRIES
    row = _row(session_factory)
    assert (row.triage_source, row.state) == ("fallback", "needs_review")
    assert row.triage_error.startswith("LLMTimeout:")


def test_transient_llm_failure_recovered_by_retry_is_stored_as_llm(
    make_client, make_llm_client, signed_post, session_factory
):
    responses = [httpx.Response(503), _completion(json.dumps(LLM_OUTPUT))]
    client = make_client(make_llm_client(lambda request: responses.pop(0)))

    signed_post(client)

    row = _row(session_factory)
    assert (row.triage_source, row.state, row.priority) == ("llm", "triaged", "high")
    assert row.triage_error is None


def test_open_circuit_falls_back_without_calling_the_llm(
    make_client, make_llm_client, signed_post, make_webhook_payload, session_factory
):
    from app.models import Incident

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503)

    llm = make_llm_client(handler, llm_max_retries=0, llm_breaker_threshold=1)
    client = make_client(llm)
    signed_post(client, make_webhook_payload(event_id="opens-circuit"))
    assert len(calls) == 1

    assert signed_post(client, make_webhook_payload(event_id="fails-fast")).status_code == 202

    assert len(calls) == 1  # no network call while the circuit is open
    with session_factory() as s:
        row = s.scalars(select(Incident).where(Incident.event_id == "fails-fast")).one()
    assert (row.triage_source, row.state) == ("fallback", "needs_review")
    assert row.triage_error.startswith("LLMCircuitOpen:")


def test_llm_failure_applies_rule_order_payment_before_failed_status(
    make_client, make_llm_client, signed_post, make_webhook_payload, session_factory
):
    client = make_client(make_llm_client(lambda request: httpx.Response(503)))

    signed_post(client, make_webhook_payload(status="failed", message="Sudah transfer, gagal"))

    row = _row(session_factory)
    assert (row.triage_source, row.category, row.priority) == (
        "fallback",
        "payment_issue",
        "high",
    )


def test_expected_llm_failure_is_not_logged_as_an_unexpected_error(
    make_client, make_llm_client, signed_post, session_factory, caplog
):
    caplog.set_level(logging.DEBUG, logger="app")
    client = make_client(make_llm_client(_raise(httpx.ReadTimeout("timed out"))))

    signed_post(client)

    assert _row(session_factory).triage_source == "fallback"
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_llm_timeout_with_angry_message_falls_back_to_high(
    make_client, make_llm_client, signed_post, make_webhook_payload, session_factory
):
    client = make_client(make_llm_client(_raise(httpx.ReadTimeout("timed out"))))

    signed_post(client, make_webhook_payload(message="Saya sangat kecewa, akan saya laporkan"))

    row = _row(session_factory)
    assert (row.triage_source, row.state) == ("fallback", "needs_review")
    assert (row.category, row.priority, row.sentiment) == ("delivery_delay", "high", "negative")


def test_llm_disabled_falls_back(client, signed_post, session_factory):
    # The default `client` fixture runs with LLM_ENABLED=false.
    assert signed_post(client).status_code == 202

    row = _row(session_factory)
    assert row.triage_source == "fallback"
    assert row.state == "needs_review"
    assert row.triage_error.startswith("LLMDisabled:")


def test_unexpected_parser_exception_falls_back(
    make_client, make_llm_client, signed_post, session_factory, monkeypatch
):
    from app.services import triage

    def boom(content):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(triage, "parse_triage", boom)
    client = make_client(make_llm_client(_llm_returns(json.dumps(LLM_OUTPUT))))

    assert signed_post(client).status_code == 202

    row = _row(session_factory)
    assert row.triage_source == "fallback"
    assert row.state == "needs_review"
    assert row.triage_error.startswith("RuntimeError")


def test_duplicate_webhook_does_not_retriage(
    make_client, make_llm_client, signed_post, session_factory
):
    calls = []

    def handler(request):
        calls.append(1)
        return _completion(json.dumps(LLM_OUTPUT))

    client = make_client(make_llm_client(handler))
    signed_post(client)
    assert signed_post(client).status_code == 200

    assert len(calls) == 1


# Redelivery of an incident whose triage was lost


def _age_all_incidents(session_factory, hours=1):
    from datetime import UTC, datetime, timedelta

    from app.models import Incident

    with session_factory() as s:
        for incident in s.scalars(select(Incident)):
            incident.created_at = datetime.now(UTC) - timedelta(hours=hours)
        s.commit()


def test_duplicate_of_a_stale_received_incident_is_resubmitted(
    client, signed_post, session_factory, triage_calls
):
    first = signed_post(client)
    assert first.status_code == 202
    incident_id = first.json()["incident_id"]
    _age_all_incidents(session_factory)  # triage lost: still received long after

    again = signed_post(client)

    assert again.status_code == 200
    assert again.json() == {"incident_id": incident_id, "state": "received", "duplicate": True}
    assert triage_calls == [incident_id, incident_id]
    from app.models import Incident

    with session_factory() as s:
        assert len(s.scalars(select(Incident)).all()) == 1


def test_duplicate_of_a_fresh_received_incident_is_not_resubmitted(
    client, signed_post, triage_calls
):
    incident_id = signed_post(client).json()["incident_id"]

    assert signed_post(client).status_code == 200
    assert triage_calls == [incident_id]  # its triage may simply still be running


def test_duplicate_of_a_stale_incident_already_in_flight_is_not_resubmitted(
    client, signed_post, session_factory, triage_calls, monkeypatch
):
    # A retriage resets an old incident to `received` while it is queued/running in
    # this process; a redelivered webhook must not queue a second LLM call.
    from app.services.triage_runner import TriageRunner

    incident_id = signed_post(client).json()["incident_id"]
    _age_all_incidents(session_factory)
    monkeypatch.setattr(TriageRunner, "in_flight", lambda self: {incident_id})

    assert signed_post(client).status_code == 200
    assert triage_calls == [incident_id]
