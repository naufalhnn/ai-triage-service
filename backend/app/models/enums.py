"""Allowed string values shared by models, schemas, services and the LLM prompt.

Values match docs/PRD.md section 5 (F1, F2) and section 6 exactly. Columns
store them as plain varchar; StrEnum members compare equal to their value.
"""

from enum import StrEnum
from typing import Any

from sqlalchemy import Case, case
from sqlalchemy.sql.elements import ColumnElement


class IncidentState(StrEnum):
    """Lifecycle: received -> triaged / needs_review -> acknowledged -> resolved."""

    RECEIVED = "received"
    TRIAGED = "triaged"
    NEEDS_REVIEW = "needs_review"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class Priority(StrEnum):
    """Ordered lowest to highest."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# Sort weight per priority; higher is more urgent. NULL (not yet triaged) is 0.
PRIORITY_RANK: dict[str, int] = {
    Priority.CRITICAL.value: 4,
    Priority.HIGH.value: 3,
    Priority.MEDIUM.value: 2,
    Priority.LOW.value: 1,
}


def priority_rank(column: ColumnElement[Any]) -> Case[int]:
    """SQL expression ranking a priority column; use ``.desc()`` for most urgent first."""
    return case(PRIORITY_RANK, value=column, else_=0)


class Category(StrEnum):
    DELIVERY_DELAY = "delivery_delay"
    PAYMENT_ISSUE = "payment_issue"
    PRODUCT_ISSUE = "product_issue"
    CANCELLATION = "cancellation"
    OTHER = "other"


class Sentiment(StrEnum):
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    POSITIVE = "positive"


class TriageSource(StrEnum):
    LLM = "llm"
    FALLBACK = "fallback"


class OrderStatus(StrEnum):
    """Order status values accepted in the webhook (`status`, `previous_status`)."""

    PENDING = "pending"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELAYED = "delayed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    FAILED = "failed"
