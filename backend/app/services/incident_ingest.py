"""Store a validated webhook as an Incident, idempotent on ``event_id`` (PRD F1)."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import is_unique_violation
from app.models import Incident
from app.models.enums import IncidentState
from app.models.incident import MESSAGE_MAX_LEN
from app.schemas.triage import truncate
from app.schemas.webhook import IncidentWebhook
from app.services.phone import mask_phone, redact_phone_numbers


def _redacted_message(message: str | None) -> str | None:
    """Phone numbers the customer typed into the message are never stored.

    Redaction NFKC-normalises the text, which can lengthen it (U+FDFA becomes
    18 characters), so the result is cut back to MESSAGE_MAX_LEN afterwards.
    Redact first, then cut: cutting first could leave half a number unredacted.
    """
    if not message:
        return message
    return truncate(redact_phone_numbers(message), MESSAGE_MAX_LEN)


def masked_raw_payload(payload: IncidentWebhook, masked_phone: str) -> dict[str, Any]:
    """Validated fields as JSON, phone replaced by its masked form.

    Unknown extra fields are not kept: they could carry PII we cannot mask.
    """
    data = payload.model_dump(mode="json")
    data["order_id"] = str(payload.order_id)  # same type as the column and the API
    data["customer_phone"] = masked_phone
    data["message"] = _redacted_message(payload.message)
    return data


def _existing(session: Session, event_id: str) -> Incident | None:
    return session.scalars(select(Incident).where(Incident.event_id == event_id)).one_or_none()


def ingest_incident(session: Session, payload: IncidentWebhook) -> tuple[Incident, bool]:
    """Insert the incident; return ``(incident, created)``.

    A duplicate ``event_id`` returns the existing row with ``created=False``
    and does not modify it. It is looked up first, so a redelivery never
    attempts an INSERT (on Postgres a failed INSERT is logged server-side as a
    unique-violation ERROR); the IntegrityError path remains for two requests
    racing past the lookup. Other integrity errors propagate.
    """
    existing = _existing(session, payload.event_id)
    if existing is not None:
        return existing, False
    masked = mask_phone(payload.customer_phone)
    incident = Incident(
        event_id=payload.event_id,
        source=payload.source,
        order_id=str(payload.order_id),
        customer_phone_masked=masked,
        status=payload.status.value,
        previous_status=payload.previous_status.value if payload.previous_status else None,
        message=_redacted_message(payload.message),
        occurred_at=payload.occurred_at,
        state=IncidentState.RECEIVED.value,
        raw_payload=masked_raw_payload(payload, masked),
    )
    session.add(incident)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if not is_unique_violation(exc):
            raise
        winner = _existing(session, payload.event_id)
        if winner is None:  # pragma: no cover  (unique violation implies the row exists)
            raise
        return winner, False
    return incident, True
