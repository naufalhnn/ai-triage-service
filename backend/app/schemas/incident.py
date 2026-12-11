"""Dashboard API request/response models (PRD section 5 F6).

Timestamps are aware UTC datetimes (``UTCDateTime`` column) and serialise as
ISO-8601 with an offset. Only the masked phone is ever exposed.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.models.enums import Category, IncidentState, Priority, Sentiment, TriageSource

# Largest accepted ``page``: keeps OFFSET far from integer overflow (500) while
# being far beyond any real result set (1,000,000 x 100 rows).
MAX_PAGE = 1_000_000
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20


class IncidentListItem(BaseModel):
    """An incident as shown in the dashboard table (no raw payload)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    source: str
    order_id: str
    customer_phone_masked: str
    status: str
    previous_status: str | None
    message: str | None
    occurred_at: datetime
    created_at: datetime
    triaged_at: datetime | None
    state: IncidentState
    category: Category | None
    priority: Priority | None
    sentiment: Sentiment | None
    summary: str | None
    suggested_action: str | None
    requires_human: bool
    confidence: float | None
    triage_source: TriageSource | None
    triage_error: str | None
    triage_runs: int


class IncidentDetail(IncidentListItem):
    """Full incident, including the webhook body as received (phone masked at ingest)."""

    raw_payload: dict[str, Any]


class IncidentPage(BaseModel):
    items: list[IncidentListItem]
    total: int
    page: int
    page_size: int


class IncidentStateUpdate(BaseModel):
    """PATCH body. Only ``state`` is writable, and only to agent states."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["acknowledged", "resolved"]


class IncidentStats(BaseModel):
    """Counts per value. Every known value is present (0 if none); NULLs (untriaged) are not."""

    total: int
    by_priority: dict[str, int]
    by_category: dict[str, int]
    by_state: dict[str, int]
    by_triage_source: dict[str, int]
