"""Webhook payload and responses for POST /api/webhooks/incidents (PRD section 5 F1)."""

import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.models.enums import IncidentState, OrderStatus
from app.models.incident import (
    EVENT_ID_MAX_LEN,
    MESSAGE_MAX_LEN,
    ORDER_ID_MAX_LEN,
    SOURCE_MAX_LEN,
)
from app.services.phone import normalize_phone

# Laravel order ids are unsigned BIGINT.
ORDER_ID_INT_MAX = 2**64 - 1
EVENT_ID_PATTERN = rf"^[A-Za-z0-9._:-]{{1,{EVENT_ID_MAX_LEN}}}$"
OCCURRED_AT_MIN_YEAR = 2000
OCCURRED_AT_MAX_FUTURE = timedelta(days=366)
# ISO-8601 date and time ("2026-12-11T09:30..."); bare numbers/epochs are rejected.
_ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}", re.ASCII)
_MESSAGE_ALLOWED_CONTROLS = {"\n", "\r", "\t"}


def _no_control_chars(value: str) -> str:
    """Reject NUL and other control characters (Postgres rejects NUL in text)."""
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        raise ValueError("must not contain control characters")
    return value


def _no_control_chars_except_whitespace(value: str) -> str:
    if any(
        unicodedata.category(ch) == "Cc" and ch not in _MESSAGE_ALLOWED_CONTROLS for ch in value
    ):
        raise ValueError("must not contain control characters other than newline and tab")
    return value


PositiveOrderId = Annotated[int, Field(strict=True, gt=0, le=ORDER_ID_INT_MAX)]
OrderIdString = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=ORDER_ID_MAX_LEN),
    AfterValidator(_no_control_chars),
]


class IncidentWebhook(BaseModel):
    """Incoming order incident. Unknown fields are ignored (and not stored), so
    the Laravel side can add fields without breaking ingestion."""

    model_config = ConfigDict(extra="ignore")

    event_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=EVENT_ID_PATTERN)]
    source: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=SOURCE_MAX_LEN),
        AfterValidator(_no_control_chars),
    ]
    order_id: PositiveOrderId | OrderIdString
    # Normalised to +62…; repr=False keeps the full number out of reprs and logs.
    customer_phone: str = Field(repr=False)
    status: OrderStatus
    previous_status: OrderStatus | None = None
    message: (
        Annotated[
            str,
            Field(max_length=MESSAGE_MAX_LEN),
            AfterValidator(_no_control_chars_except_whitespace),
        ]
        | None
    ) = None
    # ISO-8601 string with offset only: naive values, epochs (numbers or numeric
    # strings) and dates outside 2000..now+1 year are rejected.
    occurred_at: AwareDatetime

    @field_validator("customer_phone")
    @classmethod
    def _normalize_phone(cls, value: str) -> str:
        return normalize_phone(value)

    @field_validator("occurred_at", mode="before")
    @classmethod
    def _iso_string_only(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str) or not _ISO_DATETIME.match(value.strip()):
            raise ValueError("must be an ISO-8601 datetime string with timezone")
        return value

    @field_validator("occurred_at")
    @classmethod
    def _plausible_range(cls, value: datetime) -> datetime:
        try:
            utc = value.astimezone(UTC)
        except OverflowError:
            raise ValueError("is out of range") from None
        now = datetime.now(UTC)
        if utc.year < OCCURRED_AT_MIN_YEAR or utc > now + OCCURRED_AT_MAX_FUTURE:
            raise ValueError(f"must be between {OCCURRED_AT_MIN_YEAR} and one year from now")
        return value


class WebhookAccepted(BaseModel):
    """202: new event stored, triage scheduled."""

    incident_id: int
    state: IncidentState


class WebhookDuplicate(BaseModel):
    """200: ``event_id`` already stored; not reprocessed (unless its triage was lost)."""

    incident_id: int
    state: IncidentState
    duplicate: Literal[True] = True


class ValidationErrorItem(BaseModel):
    type: str
    loc: list[str | int]
    msg: str


class WebhookValidationError(BaseModel):
    """422: per-field errors. Input values are never echoed back (PII)."""

    detail: list[ValidationErrorItem]
