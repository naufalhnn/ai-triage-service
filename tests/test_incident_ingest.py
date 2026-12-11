"""Service-level tests for app.services.incident_ingest (no HTTP)."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError


def _payload(make_webhook_payload, **overrides):
    from app.schemas.webhook import IncidentWebhook

    return IncidentWebhook.model_validate(make_webhook_payload(**overrides))


def test_ingest_creates_incident_then_returns_existing_on_duplicate(
    session_factory, make_webhook_payload
):
    from app.models import Incident
    from app.services.incident_ingest import ingest_incident

    with session_factory() as s:
        first, created = ingest_incident(s, _payload(make_webhook_payload))
    with session_factory() as s:
        again, created_again = ingest_incident(s, _payload(make_webhook_payload))
        count = s.scalar(select(func.count()).select_from(Incident))

    assert created is True
    assert created_again is False
    assert again.id == first.id
    assert count == 1


def test_ingest_reraises_non_unique_integrity_errors(session_factory, make_webhook_payload):
    from app.schemas.webhook import IncidentWebhook
    from app.services.incident_ingest import ingest_incident

    # Bypass validation to force a NOT NULL violation in the database.
    broken = IncidentWebhook.model_construct(**_payload(make_webhook_payload).__dict__)
    object.__setattr__(broken, "source", None)

    with session_factory() as s, pytest.raises(IntegrityError):
        ingest_incident(s, broken)


def test_schema_repr_hides_full_phone(make_webhook_payload):
    payload = _payload(make_webhook_payload)

    assert payload.customer_phone == "+6281234567890"
    assert "81234567890" not in repr(payload)
    assert "81234567890" not in str(payload)


# Duplicate handling and order_id type


def _count_inserts(engine, fn):
    from sqlalchemy import event

    inserts = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT"):
            inserts.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return result, len(inserts)


def test_duplicate_is_found_by_select_without_attempting_an_insert(
    engine, session_factory, make_webhook_payload
):
    """On Postgres a failed INSERT logs a unique-violation ERROR server-side."""
    from app.services.incident_ingest import ingest_incident

    with session_factory() as s:
        (first, _), first_inserts = _count_inserts(
            engine, lambda: ingest_incident(s, _payload(make_webhook_payload))
        )
    with session_factory() as s:
        (again, created), dup_inserts = _count_inserts(
            engine, lambda: ingest_incident(s, _payload(make_webhook_payload))
        )

    assert first_inserts == 1
    assert (again.id, created) == (first.id, False)
    assert dup_inserts == 0


def test_duplicate_inserted_between_select_and_insert_returns_the_existing_row(
    session_factory, make_webhook_payload
):
    """The IntegrityError path still covers two requests racing past the SELECT."""
    from app.models import Incident
    from app.services.incident_ingest import ingest_incident
    from sqlalchemy import event

    fired = []

    def other_request_wins(orm_execute_state):
        if fired or not orm_execute_state.is_select:
            return None
        fired.append(1)
        result = orm_execute_state.invoke_statement()  # sees no row yet
        with session_factory() as other:
            ingest_incident(other, _payload(make_webhook_payload))
        return result

    with session_factory() as s:
        event.listen(s, "do_orm_execute", other_request_wins)
        incident, created = ingest_incident(s, _payload(make_webhook_payload))
        count = s.scalar(select(func.count()).select_from(Incident))

    assert fired
    assert created is False
    assert count == 1
    assert incident.event_id == make_webhook_payload()["event_id"]


@pytest.mark.parametrize(("order_id", "expected"), [(12345, "12345"), ("ORD-7", "ORD-7")])
def test_raw_payload_order_id_is_a_string_like_the_column(
    session_factory, make_webhook_payload, order_id, expected
):
    """One type for order_id everywhere (column, API, raw_payload)."""
    from app.services.incident_ingest import ingest_incident

    with session_factory() as s:
        incident, _ = ingest_incident(s, _payload(make_webhook_payload, order_id=order_id))

    assert incident.order_id == expected
    assert incident.raw_payload["order_id"] == expected
