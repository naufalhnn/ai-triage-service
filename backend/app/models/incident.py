"""Table `incidents` (docs/PRD.md section 6)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UTCDateTime, utcnow
from app.models.enums import IncidentState

# Column limits. Postgres rejects longer values (DataError, a 500) while SQLite
# accepts them; request schemas use these as max_length so oversize input is a 422.
EVENT_ID_MAX_LEN = 64
SOURCE_MAX_LEN = 255
ORDER_ID_MAX_LEN = 255
MESSAGE_MAX_LEN = 2000  # PRD F1; stored as TEXT, enforced by the schema
PHONE_MASKED_MAX_LEN = 32

# Long enough for every enum value in app.models.enums.
_ENUM_LEN = 32


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(EVENT_ID_MAX_LEN), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(SOURCE_MAX_LEN))
    order_id: Mapped[str] = mapped_column(String(ORDER_ID_MAX_LEN), index=True)
    # Masked form only (+62812****7890); the full number is never stored.
    customer_phone_masked: Mapped[str] = mapped_column(String(PHONE_MASKED_MAX_LEN))
    status: Mapped[str] = mapped_column(String(_ENUM_LEN))
    previous_status: Mapped[str | None] = mapped_column(String(_ENUM_LEN))
    message: Mapped[str | None] = mapped_column(Text)

    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    triaged_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    state: Mapped[str] = mapped_column(
        String(_ENUM_LEN), default=IncidentState.RECEIVED.value, index=True
    )

    # Triage result (null until triaged).
    category: Mapped[str | None] = mapped_column(String(_ENUM_LEN), index=True)
    priority: Mapped[str | None] = mapped_column(String(_ENUM_LEN), index=True)
    sentiment: Mapped[str | None] = mapped_column(String(_ENUM_LEN))
    summary: Mapped[str | None] = mapped_column(Text)
    suggested_action: Mapped[str | None] = mapped_column(Text)
    requires_human: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    triage_source: Mapped[str | None] = mapped_column(String(_ENUM_LEN), index=True)
    triage_error: Mapped[str | None] = mapped_column(Text)
    # Completed triage writes, including a fallback that only set triage_error
    # on top of an earlier LLM result. The dashboard watches it to see a
    # retriage finish even when the visible fields do not change.
    triage_runs: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    # Webhook body as received, phone masked. Write-once: in-place mutation is
    # not tracked (no MutableDict) and would be lost.
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    def __repr__(self) -> str:
        return f"<Incident id={self.id} event_id={self.event_id!r} state={self.state!r}>"
