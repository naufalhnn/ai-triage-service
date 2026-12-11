"""CSRF guard on the state-changing dashboard endpoints (PRD F6).

PATCH /api/incidents/{id} and POST /api/incidents/{id}/retriage need
``X-Requested-With: XMLHttpRequest`` (a header a plain HTML form or a
"simple" cross-site request cannot set), and an ``Origin``, when sent, must be
in CORS_ORIGINS or the request's own host. The webhook (HMAC) is unaffected.
"""

from datetime import UTC, datetime

import pytest
from app.models import Incident
from conftest import XHR_HEADERS

ALLOWED_ORIGIN = "http://localhost:8080"  # in the default CORS_ORIGINS
EVIL_ORIGIN = "https://evil.example"
MISSING = {"detail": "missing X-Requested-With header"}


@pytest.fixture
def triaged_id(session_factory) -> int:
    with session_factory() as s:
        incident = Incident(
            event_id="evt-csrf",
            source="laravel",
            order_id="1",
            customer_phone_masked="+62812****7890",
            status="delayed",
            message="belum sampai",
            occurred_at=datetime(2026, 12, 11, tzinfo=UTC),
            state="triaged",
            priority="medium",
            triage_source="llm",
            raw_payload={},
        )
        s.add(incident)
        s.commit()
        return incident.id


def _state(session_factory, incident_id: int) -> str:
    with session_factory() as s:
        return s.get(Incident, incident_id).state


def _calls(client, incident_id, headers):
    return {
        "patch": lambda: client.patch(
            f"/api/incidents/{incident_id}", json={"state": "resolved"}, headers=headers
        ),
        "retriage": lambda: client.post(f"/api/incidents/{incident_id}/retriage", headers=headers),
    }


@pytest.mark.parametrize("endpoint", ["patch", "retriage"])
def test_cross_origin_request_without_header_is_403_and_changes_nothing(
    client, session_factory, triaged_id, triage_calls, endpoint
):
    # What `curl -X POST -H 'Origin: https://evil.example'` or an HTML form would send.
    response = _calls(client, triaged_id, {"Origin": EVIL_ORIGIN})[endpoint]()

    assert response.status_code == 403
    assert response.json() == MISSING
    assert _state(session_factory, triaged_id) == "triaged"
    assert triage_calls == []


@pytest.mark.parametrize("endpoint", ["patch", "retriage"])
def test_request_without_header_and_without_origin_is_403(
    client, session_factory, triaged_id, triage_calls, endpoint
):
    response = _calls(client, triaged_id, {})[endpoint]()

    assert response.status_code == 403
    assert response.json() == MISSING
    assert _state(session_factory, triaged_id) == "triaged"
    assert triage_calls == []


@pytest.mark.parametrize("value", ["", "fetch", "XMLHttpRequestX"])
def test_wrong_header_value_is_403(client, triaged_id, triage_calls, value):
    response = _calls(client, triaged_id, {"X-Requested-With": value})["retriage"]()

    assert response.status_code == 403
    assert triage_calls == []


@pytest.mark.parametrize("endpoint", ["patch", "retriage"])
@pytest.mark.parametrize("origin", [EVIL_ORIGIN, "null", "http://localhost:8080.evil.example"])
def test_header_with_disallowed_origin_is_403(
    client, session_factory, triaged_id, triage_calls, endpoint, origin
):
    response = _calls(client, triaged_id, {**XHR_HEADERS, "Origin": origin})[endpoint]()

    assert response.status_code == 403
    assert response.json() == {"detail": "origin not allowed"}
    assert _state(session_factory, triaged_id) == "triaged"
    assert triage_calls == []


def test_retriage_with_header_from_allowed_origin_is_accepted(
    client, session_factory, triaged_id, triage_calls
):
    response = _calls(client, triaged_id, {**XHR_HEADERS, "Origin": ALLOWED_ORIGIN})["retriage"]()

    assert response.status_code == 202, response.text
    assert triage_calls == [triaged_id]


def test_patch_with_header_from_allowed_origin_is_accepted(client, session_factory, triaged_id):
    response = _calls(client, triaged_id, {**XHR_HEADERS, "Origin": ALLOWED_ORIGIN})["patch"]()

    assert response.status_code == 200, response.text
    assert _state(session_factory, triaged_id) == "resolved"


def test_same_origin_request_is_accepted(client, session_factory, triaged_id, triage_calls):
    # Served through the nginx proxy: Origin equals the Host the browser used.
    headers = {**XHR_HEADERS, "Origin": "http://dashboard.internal:9000"}
    headers["Host"] = "dashboard.internal:9000"

    response = _calls(client, triaged_id, headers)["retriage"]()

    assert response.status_code == 202, response.text
    assert triage_calls == [triaged_id]


def test_header_without_origin_is_accepted(client, triaged_id, triage_calls):
    # Non-browser clients (curl with the header, tests) send no Origin.
    response = _calls(client, triaged_id, XHR_HEADERS)["retriage"]()

    assert response.status_code == 202
    assert triage_calls == [triaged_id]


def test_guard_runs_before_body_validation_and_lookup(client):
    assert client.patch("/api/incidents/999", json={"state": "nope"}).status_code == 403
    assert client.post("/api/incidents/999/retriage").status_code == 403


def test_read_endpoints_and_webhook_do_not_need_the_header(
    client, signed_post, make_webhook_payload, triage_calls
):
    assert client.get("/api/incidents", headers={"Origin": EVIL_ORIGIN}).status_code == 200
    assert client.get("/api/stats").status_code == 200
    response = signed_post(client, make_webhook_payload(event_id="evt-no-xhr"))
    assert response.status_code == 202


def test_cors_preflight_allows_the_header_for_allowed_origins(client):
    response = client.options(
        "/api/incidents/1/retriage",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-requested-with",
        },
    )

    assert response.status_code == 200
    assert "x-requested-with" in response.headers["access-control-allow-headers"].lower()
