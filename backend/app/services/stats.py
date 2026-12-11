"""Incident counts for the dashboard cards (PRD section 5 F6), one GROUP BY per column."""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.models import Incident
from app.models.enums import Category, IncidentState, Priority, TriageSource
from app.schemas.incident import IncidentStats


def _counts(
    session: Session, column: InstrumentedAttribute[str | None], values: Iterable[str]
) -> dict[str, int]:
    """Count per value of ``column``. Every known value is present (0 if unused);
    NULL (not yet triaged) is left out."""
    counts = dict.fromkeys(values, 0)
    rows = session.execute(select(column, func.count()).where(column.is_not(None)).group_by(column))
    for value, count in rows:
        counts[value] = count
    return counts


def incident_stats(session: Session) -> IncidentStats:
    total = session.scalar(select(func.count()).select_from(Incident)) or 0
    return IncidentStats(
        total=total,
        # Most urgent first (Priority is declared lowest to highest).
        by_priority=_counts(session, Incident.priority, [p.value for p in reversed(Priority)]),
        by_category=_counts(session, Incident.category, [c.value for c in Category]),
        by_state=_counts(session, Incident.state, [s.value for s in IncidentState]),
        by_triage_source=_counts(session, Incident.triage_source, [t.value for t in TriageSource]),
    )
