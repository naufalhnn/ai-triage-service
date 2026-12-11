"""Dashboard incident API (PRD section 5 F6): list, detail, PATCH state, retriage."""

import itertools
from datetime import UTC, datetime, timedelta

import pytest
from app.models import Incident
from conftest import XHR_HEADERS

BASE_TIME = datetime(2026, 12, 11, 2, 0, tzinfo=UTC)
FULL_PHONE_FORMS = ("+6281234567890", "6281234567890", "081234567890", "81234567890")

_seq = itertools.count(1)


@pytest.fixture
def make_incident(db_session):
    """``make_incident(**fields)``: insert and commit an Incident, return its id.

    Defaults to a triaged LLM incident; pass ``priority=None, state="received"``
    for an untriaged one. ``minutes`` offsets created_at from BASE_TIME.
    """

    def factory(*, minutes: int = 0, **fields) -> int:
        n = next(_seq)
        values = {
            "event_id": f"evt-{n}",
            "source": "laravel-order-service",
            "order_id": str(1000 + n),
            "customer_phone_masked": "+62812****7890",
            "status": "delayed",
            "previous_status": "processing",
            "message": "Pesanan belum sampai",
            "occurred_at": BASE_TIME,
            "created_at": BASE_TIME + timedelta(minutes=minutes),
            "state": "triaged",
            "category": "delivery_delay",
            "priority": "medium",
            "sentiment": "neutral",
            "summary": "Pesanan terlambat",
            "suggested_action": "Cek status kurir",
            "requires_human": False,
            "confidence": 0.9,
            "triage_source": "llm",
            "triaged_at": BASE_TIME + timedelta(minutes=minutes, seconds=5),
            "raw_payload": {"event_id": f"evt-{n}", "customer_phone": "+62812****7890"},
        }
        values.update(fields)
        incident = Incident(**values)
        db_session.add(incident)
        db_session.commit()
        return incident.id

    return factory


def _ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def _get_state(client, incident_id: int) -> str:
    return client.get(f"/api/incidents/{incident_id}").json()["state"]


# GET /api/incidents


def test_list_empty(client):
    response = client.get("/api/incidents")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "page": 1, "page_size": 20}


def test_list_item_shape_omits_raw_payload_and_has_utc_timestamps(client, make_incident):
    incident_id = make_incident()
    item = client.get("/api/incidents").json()["items"][0]
    assert item["id"] == incident_id
    assert "raw_payload" not in item
    for field in (
        "event_id",
        "source",
        "order_id",
        "customer_phone_masked",
        "status",
        "previous_status",
        "message",
        "state",
        "category",
        "priority",
        "sentiment",
        "summary",
        "suggested_action",
        "requires_human",
        "confidence",
        "triage_source",
        "triage_error",
    ):
        assert field in item, field
    for ts in ("occurred_at", "created_at", "triaged_at"):
        parsed = datetime.fromisoformat(item[ts])
        assert parsed.utcoffset() == timedelta(0), ts
    assert datetime.fromisoformat(item["created_at"]) == BASE_TIME


@pytest.mark.parametrize(
    ("param", "value", "field"),
    [
        ("priority", "high", "priority"),
        ("category", "payment_issue", "category"),
        ("state", "needs_review", "state"),
        ("triage_source", "fallback", "triage_source"),
    ],
)
def test_list_filters_each(client, make_incident, param, value, field):
    match = make_incident(**{field: value})
    make_incident()  # medium / delivery_delay / triaged / llm
    make_incident(priority=None, category=None, triage_source=None, state="received")
    response = client.get("/api/incidents", params={param: value})
    assert _ids(response) == [match]
    assert response.json()["total"] == 1


def test_list_filters_combined(client, make_incident):
    both = make_incident(priority="high", category="payment_issue")
    make_incident(priority="high", category="delivery_delay")
    make_incident(priority="low", category="payment_issue")
    response = client.get(
        "/api/incidents", params={"priority": "high", "category": "payment_issue"}
    )
    assert _ids(response) == [both]
    assert response.json()["total"] == 1


def test_list_filters_all_four_combined(client, make_incident):
    target = make_incident(
        priority="critical",
        category="payment_issue",
        state="needs_review",
        triage_source="fallback",
    )
    make_incident(
        priority="critical", category="payment_issue", state="needs_review", triage_source="llm"
    )
    make_incident(
        priority="critical",
        category="payment_issue",
        state="acknowledged",
        triage_source="fallback",
    )
    params = {
        "priority": "critical",
        "category": "payment_issue",
        "state": "needs_review",
        "triage_source": "fallback",
    }
    assert _ids(client.get("/api/incidents", params=params)) == [target]


@pytest.mark.parametrize(
    "params",
    [
        {"priority": "urgent"},
        {"priority": "HIGH"},
        {"category": "shipping"},
        {"state": "closed"},
        {"triage_source": "ai"},
        {"page": 0},
        {"page": -1},
        {"page": "abc"},
        {"page": 1_000_001},
        {"page_size": 0},
        {"page_size": 101},
    ],
)
def test_list_invalid_query_is_422(client, params):
    assert client.get("/api/incidents", params=params).status_code == 422


def test_list_page_size_bounds_accepted(client, make_incident):
    make_incident()
    assert client.get("/api/incidents", params={"page_size": 1}).status_code == 200
    assert client.get("/api/incidents", params={"page_size": 100}).status_code == 200


def test_list_pagination_math(client, make_incident):
    # Same priority, so order is created_at desc: newest (minutes=4) first.
    ids = [make_incident(minutes=i) for i in range(5)]
    newest_first = list(reversed(ids))

    page1 = client.get("/api/incidents", params={"page": 1, "page_size": 2})
    page2 = client.get("/api/incidents", params={"page": 2, "page_size": 2})
    page3 = client.get("/api/incidents", params={"page": 3, "page_size": 2})

    assert _ids(page1) == newest_first[0:2]
    assert _ids(page2) == newest_first[2:4]
    assert _ids(page3) == newest_first[4:5]
    for response, page in ((page1, 1), (page2, 2), (page3, 3)):
        body = response.json()
        assert (body["total"], body["page"], body["page_size"]) == (5, page, 2)


def test_list_page_out_of_range_is_empty_with_total(client, make_incident):
    for i in range(3):
        make_incident(minutes=i)
    response = client.get("/api/incidents", params={"page": 99, "page_size": 2})
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 3, "page": 99, "page_size": 2}


def test_list_pagination_total_respects_filters(client, make_incident):
    for i in range(3):
        make_incident(priority="high", minutes=i)
    make_incident(priority="low")
    body = client.get("/api/incidents", params={"priority": "high", "page_size": 2}).json()
    assert body["total"] == 3
    assert len(body["items"]) == 2


def test_list_sort_untriaged_first_then_priority_rank_then_newest(client, make_incident):
    low_new = make_incident(priority="low", minutes=50)
    critical_old = make_incident(priority="critical", minutes=1)
    medium = make_incident(priority="medium", minutes=10)
    high = make_incident(priority="high", minutes=5)
    critical_new = make_incident(priority="critical", minutes=20)
    untriaged_old = make_incident(
        priority=None, category=None, triage_source=None, state="received", minutes=0
    )
    untriaged_new = make_incident(
        priority=None, category=None, triage_source=None, state="received", minutes=30
    )

    assert _ids(client.get("/api/incidents")) == [
        untriaged_new,
        untriaged_old,
        critical_new,
        critical_old,
        high,
        medium,
        low_new,
    ]


def test_list_sort_puts_resolved_incidents_after_open_ones(client, make_incident):
    # A resolved critical incident must not sit above open work in the CS queue.
    resolved_critical = make_incident(priority="critical", state="resolved", minutes=40)
    open_low = make_incident(priority="low", state="triaged", minutes=0)
    acknowledged_high = make_incident(priority="high", state="acknowledged", minutes=10)
    resolved_low = make_incident(priority="low", state="resolved", minutes=50)

    assert _ids(client.get("/api/incidents")) == [
        acknowledged_high,
        open_low,
        resolved_critical,
        resolved_low,
    ]


def test_list_sort_puts_incidents_being_retriaged_with_the_untriaged(client, make_incident):
    # A retriage keeps the old priority while the state is `received`; it still
    # belongs at the top ("belum ditriage dulu", PRD F6).
    critical = make_incident(priority="critical", state="triaged", minutes=10)
    retriaging_low = make_incident(priority="low", state="received", minutes=0)

    assert _ids(client.get("/api/incidents")) == [retriaging_low, critical]


def test_list_sort_is_not_alphabetical(client, make_incident):
    # Alphabetical desc would give medium, low, high, critical.
    ids = {p: make_incident(priority=p) for p in ("medium", "low", "high", "critical")}
    order = _ids(client.get("/api/incidents"))
    assert order == [ids["critical"], ids["high"], ids["medium"], ids["low"]]


def test_list_sort_ties_broken_by_id_desc(client, make_incident):
    first = make_incident(minutes=0)
    second = make_incident(minutes=0)
    assert _ids(client.get("/api/incidents")) == [second, first]


# GET /api/incidents/{id}


def test_detail_includes_raw_payload(client, make_incident):
    incident_id = make_incident(triage_error="LLMTimeout: timed out")
    response = client.get(f"/api/incidents/{incident_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == incident_id
    assert body["raw_payload"]["customer_phone"] == "+62812****7890"
    assert body["triage_error"] == "LLMTimeout: timed out"
    assert body["customer_phone_masked"] == "+62812****7890"
    assert datetime.fromisoformat(body["occurred_at"]) == BASE_TIME


def test_detail_404(client):
    response = client.get("/api/incidents/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "incident not found"}


def test_detail_non_integer_id_is_422(client):
    assert client.get("/api/incidents/abc").status_code == 422


# PATCH /api/incidents/{id}


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("triaged", "acknowledged"),
        ("triaged", "resolved"),
        ("needs_review", "acknowledged"),
        ("needs_review", "resolved"),
        ("acknowledged", "resolved"),
    ],
)
def test_patch_valid_transitions(client, make_incident, start, target):
    incident_id = make_incident(state=start)
    response = client.patch(
        f"/api/incidents/{incident_id}", json={"state": target}, headers=XHR_HEADERS
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == incident_id
    assert body["state"] == target
    # Triage results are untouched by a state change.
    assert body["priority"] == "medium"
    assert _get_state(client, incident_id) == target


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("received", "acknowledged"),
        ("received", "resolved"),
        ("acknowledged", "acknowledged"),
        ("resolved", "resolved"),
        ("resolved", "acknowledged"),
    ],
)
def test_patch_invalid_transitions_are_409(client, make_incident, start, target):
    incident_id = make_incident(state=start)
    response = client.patch(
        f"/api/incidents/{incident_id}", json={"state": target}, headers=XHR_HEADERS
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert start in detail
    assert _get_state(client, incident_id) == start


def test_patch_received_message_says_not_triaged(client, make_incident):
    incident_id = make_incident(state="received", priority=None)
    response = client.patch(
        f"/api/incidents/{incident_id}", json={"state": "acknowledged"}, headers=XHR_HEADERS
    )
    assert response.status_code == 409
    assert "belum ditriage" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"state": "received"},
        {"state": "triaged"},
        {"state": "needs_review"},
        {"state": "closed"},
        {"state": None},
        {},
        {"state": "resolved", "priority": "low"},
    ],
)
def test_patch_invalid_body_is_422(client, make_incident, body):
    incident_id = make_incident(state="triaged")
    response = client.patch(f"/api/incidents/{incident_id}", json=body, headers=XHR_HEADERS)
    assert response.status_code == 422
    assert _get_state(client, incident_id) == "triaged"


def _change_state_elsewhere(session_factory, incident_id: int, state: str) -> None:
    with session_factory() as other:
        other.get(Incident, incident_id).state = state
        other.commit()


def test_patch_that_loses_a_race_is_refused_and_keeps_the_winning_state(
    db_session, session_factory, make_incident
):
    """The UPDATE is conditional on the state the agent saw (no lost update)."""
    from app.models.enums import IncidentState
    from app.services.incidents import InvalidTransition, change_state

    incident_id = make_incident(state="triaged")
    # Hold the instance: the identity map is weak, a dropped one would be re-read fresh.
    stale = db_session.get(Incident, incident_id)
    assert stale.state == "triaged"  # what this request saw
    _change_state_elsewhere(session_factory, incident_id, "resolved")  # another agent wins

    with pytest.raises(InvalidTransition, match="resolved"):
        change_state(db_session, incident_id, IncidentState.ACKNOWLEDGED)

    assert stale is db_session.get(Incident, incident_id)
    with session_factory() as s:
        assert s.get(Incident, incident_id).state == "resolved"


def test_patch_404(client):
    response = client.patch("/api/incidents/999", json={"state": "resolved"}, headers=XHR_HEADERS)
    assert response.status_code == 404
    assert response.json() == {"detail": "incident not found"}


# POST /api/incidents/{id}/retriage


@pytest.mark.parametrize("start", ["received", "triaged", "needs_review"])
def test_retriage_resets_to_received_and_submits(client, make_incident, triage_calls, start):
    incident_id = make_incident(state=start)
    response = client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["id"] == incident_id
    assert body["state"] == "received"
    # The previous result stays visible until the new triage overwrites it.
    assert body["priority"] == "medium"
    assert triage_calls == [incident_id]
    assert _get_state(client, incident_id) == "received"


def test_retriage_acknowledged_keeps_state(client, make_incident, triage_calls):
    incident_id = make_incident(state="acknowledged")
    response = client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS)
    assert response.status_code == 202
    assert response.json()["state"] == "acknowledged"
    assert triage_calls == [incident_id]
    assert _get_state(client, incident_id) == "acknowledged"


def test_retriage_resolved_is_409_and_not_submitted(client, make_incident, triage_calls):
    incident_id = make_incident(state="resolved")
    response = client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS)
    assert response.status_code == 409
    assert "resolved" in response.json()["detail"]
    assert triage_calls == []
    assert _get_state(client, incident_id) == "resolved"


def test_retriage_that_loses_a_race_to_resolve_is_refused(
    db_session, session_factory, make_incident
):
    from app.services.incidents import InvalidTransition, prepare_retriage

    incident_id = make_incident(state="triaged")
    stale = db_session.get(Incident, incident_id)  # held: see the PATCH race test
    assert stale.state == "triaged"
    _change_state_elsewhere(session_factory, incident_id, "resolved")

    with pytest.raises(InvalidTransition, match="resolved"):
        prepare_retriage(db_session, incident_id)

    assert stale is db_session.get(Incident, incident_id)
    with session_factory() as s:
        assert s.get(Incident, incident_id).state == "resolved"


def test_retriage_404_not_submitted(client, triage_calls):
    response = client.post("/api/incidents/999/retriage", headers=XHR_HEADERS)
    assert response.status_code == 404
    assert response.json() == {"detail": "incident not found"}
    assert triage_calls == []


def test_retriage_runs_triage_end_to_end(client, make_incident):
    # LLM disabled in tests: real runner (inline) falls back to the rules.
    incident_id = make_incident(state="needs_review", triage_source="fallback", priority="low")
    assert (
        client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS).status_code
        == 202
    )
    body = client.get(f"/api/incidents/{incident_id}").json()
    assert body["state"] == "needs_review"
    assert body["triage_source"] == "fallback"
    assert body["triage_error"]


def test_retriage_that_falls_back_keeps_the_earlier_llm_result(client, make_incident):
    # PRD F2: a fallback never overwrites a valid LLM result; only triage_error is set.
    incident_id = make_incident(state="triaged", triage_source="llm", priority="low")
    assert (
        client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS).status_code
        == 202
    )
    body = client.get(f"/api/incidents/{incident_id}").json()
    assert (body["state"], body["triage_source"], body["priority"]) == ("triaged", "llm", "low")
    assert body["triage_error"].startswith("LLMDisabled")


# PII


def test_no_full_phone_in_any_response(client, signed_post, make_webhook_payload, triage_calls):
    payload = make_webhook_payload(customer_phone="+6281234567890")
    accepted = signed_post(client, payload)
    assert accepted.status_code == 202
    incident_id = accepted.json()["incident_id"]

    responses = [
        client.get("/api/incidents"),
        client.get(f"/api/incidents/{incident_id}"),
        client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS),
        client.get("/api/stats"),
    ]
    for response in responses:
        assert response.status_code < 300, response.text
        for form in FULL_PHONE_FORMS:
            assert form not in response.text

    detail = responses[1].json()
    assert detail["customer_phone_masked"] == "+62812****7890"
    assert detail["raw_payload"]["customer_phone"] == "+62812****7890"


def test_no_full_phone_in_patch_response(client, make_incident):
    incident_id = make_incident(state="triaged")
    response = client.patch(
        f"/api/incidents/{incident_id}", json={"state": "acknowledged"}, headers=XHR_HEADERS
    )
    assert response.status_code == 200
    for form in FULL_PHONE_FORMS:
        assert form not in response.text


# Retriage re-checks `resolved` at write time


def test_retriage_of_acknowledged_with_a_stale_read_is_refused(
    db_session, session_factory, make_incident
):
    from app.services.incidents import InvalidTransition, prepare_retriage

    incident_id = make_incident(state="acknowledged")
    stale = db_session.get(Incident, incident_id)  # held: see the PATCH race test
    assert stale.state == "acknowledged"
    _change_state_elsewhere(session_factory, incident_id, "resolved")

    with pytest.raises(InvalidTransition, match="resolved"):
        prepare_retriage(db_session, incident_id)

    with session_factory() as s:
        assert s.get(Incident, incident_id).state == "resolved"


@pytest.mark.parametrize("start", ["acknowledged", "triaged"])
def test_retriage_resolved_right_after_the_first_db_round_trip_is_409_and_not_submitted(
    client, session_factory, make_incident, triage_calls, start
):
    """Deterministic race: another agent resolves the incident right after the
    request's first statement (its read or its write) has run."""
    from sqlalchemy import event

    incident_id = make_incident(state=start)
    request_sessions = client.app.state.session_factory
    fired = []

    def resolve_after_first_statement(orm_execute_state):
        if fired:
            return None
        fired.append(orm_execute_state.statement.__class__.__name__)
        result = orm_execute_state.invoke_statement()
        _change_state_elsewhere(session_factory, incident_id, "resolved")
        return result

    event.listen(request_sessions, "do_orm_execute", resolve_after_first_statement)
    try:
        response = client.post(f"/api/incidents/{incident_id}/retriage", headers=XHR_HEADERS)
    finally:
        event.remove(request_sessions, "do_orm_execute", resolve_after_first_statement)

    assert fired  # the race was injected
    assert response.status_code == 409, response.text
    assert "resolved" in response.json()["detail"]
    assert triage_calls == []
    with session_factory() as s:
        assert s.get(Incident, incident_id).state == "resolved"
