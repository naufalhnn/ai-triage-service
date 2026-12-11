"""GET /api/stats (PRD section 5 F6): counts per priority, category, state, triage source."""

import itertools
from datetime import UTC, datetime

from app.models import Incident
from app.services.stats import incident_stats
from conftest import XHR_HEADERS

T0 = datetime(2026, 12, 11, 2, 0, tzinfo=UTC)
_seq = itertools.count(1)


def _add(session, n: int, **fields) -> None:
    base = {
        "source": "laravel-order-service",
        "order_id": "1",
        "customer_phone_masked": "+62812****7890",
        "status": "delayed",
        "occurred_at": T0,
        "state": "received",
        "raw_payload": {},
    }
    for _ in range(n):
        session.add(Incident(event_id=f"evt-{next(_seq)}", **{**base, **fields}))
    session.commit()


def _seed_mixed(session) -> None:
    _add(session, 2)  # untriaged: no priority/category/source
    _add(
        session,
        3,
        state="triaged",
        priority="high",
        category="delivery_delay",
        triage_source="llm",
    )
    _add(
        session,
        1,
        state="needs_review",
        priority="critical",
        category="payment_issue",
        triage_source="fallback",
    )
    _add(
        session,
        1,
        state="acknowledged",
        priority="critical",
        category="delivery_delay",
        triage_source="llm",
    )
    _add(session, 1, state="resolved", priority="low", category="other", triage_source="fallback")


EXPECTED_MIXED = {
    "total": 8,
    "by_priority": {"critical": 2, "high": 3, "medium": 0, "low": 1},
    "by_category": {
        "delivery_delay": 4,
        "payment_issue": 1,
        "product_issue": 0,
        "cancellation": 0,
        "other": 1,
    },
    "by_state": {
        "received": 2,
        "triaged": 3,
        "needs_review": 1,
        "acknowledged": 1,
        "resolved": 1,
    },
    "by_triage_source": {"llm": 4, "fallback": 2},
}


def test_stats_empty_has_zero_counts_for_every_value(client):
    response = client.get("/api/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0
    assert body["by_priority"] == {"critical": 0, "high": 0, "medium": 0, "low": 0}
    assert set(body["by_category"]) == {
        "delivery_delay",
        "payment_issue",
        "product_issue",
        "cancellation",
        "other",
    }
    assert all(v == 0 for v in body["by_category"].values())
    assert body["by_state"] == {
        "received": 0,
        "triaged": 0,
        "needs_review": 0,
        "acknowledged": 0,
        "resolved": 0,
    }
    assert body["by_triage_source"] == {"llm": 0, "fallback": 0}


def test_stats_counts_mixed_data(client, db_session):
    _seed_mixed(db_session)
    response = client.get("/api/stats")
    assert response.status_code == 200
    assert response.json() == EXPECTED_MIXED


def test_stats_omit_null_keys_for_untriaged(client, db_session):
    _add(db_session, 2)
    body = client.get("/api/stats").json()
    for group in ("by_priority", "by_category", "by_triage_source"):
        assert None not in body[group]
        assert "null" not in body[group]
        assert "None" not in body[group]
        assert sum(body[group].values()) == 0
    assert body["by_state"]["received"] == 2
    assert body["total"] == 2


def test_stats_service_callable_without_fastapi(db_session):
    _seed_mixed(db_session)
    assert incident_stats(db_session).model_dump() == EXPECTED_MIXED


def test_stats_reflect_patch_and_webhook(client, signed_post, make_webhook_payload, db_session):
    # LLM disabled in tests: the inline runner falls back to rules -> needs_review.
    accepted = signed_post(client, make_webhook_payload(event_id="evt-stats-1"))
    assert accepted.status_code == 202
    incident_id = accepted.json()["incident_id"]
    body = client.get("/api/stats").json()
    assert body["total"] == 1
    assert body["by_state"]["needs_review"] == 1
    assert body["by_triage_source"]["fallback"] == 1

    assert client.patch(
        f"/api/incidents/{incident_id}", json={"state": "resolved"}, headers=XHR_HEADERS
    ).status_code == (200)
    body = client.get("/api/stats").json()
    assert body["by_state"]["needs_review"] == 0
    assert body["by_state"]["resolved"] == 1
