"""Dashboard operations on incidents (PRD section 5 F6): list, get, state change, retriage.

Framework-free: routers map ``IncidentNotFound`` to 404 and ``InvalidTransition``
to 409.

State rules (PRD section 6: received -> triaged / needs_review -> acknowledged -> resolved):

- PATCH ``acknowledged``: from ``triaged`` or ``needs_review``.
- PATCH ``resolved``: from ``triaged``, ``needs_review`` or ``acknowledged``.
- Anything else is refused. In particular ``received`` cannot be acknowledged or
  resolved: triage is still pending and would otherwise land on an incident an
  agent already handled without seeing its priority. Refusing it also means no
  agent state change can race an in-flight triage write.
- Retriage: ``resolved`` is refused (checked at write time). ``received`` /
  ``triaged`` / ``needs_review`` go back to ``received`` so the dashboard shows
  triage as pending and the stale sweep can recover it; ``acknowledged`` is
  retriaged in place (known gap, see triage.py).

State changes are conditional UPDATEs (``WHERE state IN allowed``), so two
concurrent requests cannot both apply a transition from the same state.
"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, case, func, select, update
from sqlalchemy.orm import Session

from app.models import Incident
from app.models.enums import (
    Category,
    IncidentState,
    Priority,
    TriageSource,
    priority_rank,
)

S = IncidentState

# target state -> states it may be reached from via PATCH
ALLOWED_FROM: dict[IncidentState, frozenset[str]] = {
    S.ACKNOWLEDGED: frozenset({S.TRIAGED.value, S.NEEDS_REVIEW.value}),
    S.RESOLVED: frozenset({S.TRIAGED.value, S.NEEDS_REVIEW.value, S.ACKNOWLEDGED.value}),
}
# Retriage resets these to ``received``; acknowledged is retriaged in place.
RETRIAGE_RESETS = frozenset({S.RECEIVED.value, S.TRIAGED.value, S.NEEDS_REVIEW.value})


class IncidentNotFound(Exception):
    def __init__(self, incident_id: int) -> None:
        super().__init__(f"incident {incident_id} not found")
        self.incident_id = incident_id


class InvalidTransition(Exception):
    """Requested state change or retriage is not allowed from the current state."""

    def __init__(self, message: str, current: str) -> None:
        super().__init__(message)
        self.message = message
        self.current = current


@dataclass(frozen=True)
class IncidentFilters:
    priority: Priority | None = None
    category: Category | None = None
    state: IncidentState | None = None
    triage_source: TriageSource | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        pairs = (
            (Incident.priority, self.priority),
            (Incident.category, self.category),
            (Incident.state, self.state),
            (Incident.triage_source, self.triage_source),
        )
        return [column == value.value for column, value in pairs if value is not None]


def list_incidents(
    session: Session, filters: IncidentFilters, *, page: int, page_size: int
) -> tuple[list[Incident], int]:
    """One page of incidents and the total matching ``filters``.

    Order: untriaged (state received, including a running retriage) first so
    they get noticed, resolved incidents last so closed work never sits above
    open work, then priority by rank (critical > high > medium > low, never
    alphabetical), newest first, then id desc for a stable order. A page past
    the end is empty.
    """
    if page < 1 or page_size < 1:
        raise ValueError("page and page_size must be >= 1")
    conditions = filters.conditions()
    total = session.scalar(select(func.count()).select_from(Incident).where(*conditions)) or 0
    untriaged_first = case((Incident.state == IncidentState.RECEIVED.value, 0), else_=1)
    resolved_last = case((Incident.state == IncidentState.RESOLVED.value, 1), else_=0)
    rows = session.scalars(
        select(Incident)
        .where(*conditions)
        .order_by(
            untriaged_first,
            resolved_last,
            priority_rank(Incident.priority).desc(),
            Incident.created_at.desc(),
            Incident.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


def get_incident(session: Session, incident_id: int) -> Incident:
    incident = session.get(Incident, incident_id)
    if incident is None:
        raise IncidentNotFound(incident_id)
    return incident


def _transition_error(current: str, target: IncidentState) -> InvalidTransition:
    if current == S.RECEIVED:
        message = (
            "incident belum ditriage (state received); tunggu hasil triage sebelum mengubah state"
        )
    elif current == target:
        message = f"incident sudah berstatus {current}"
    elif current == S.RESOLVED:
        message = "incident sudah resolved; state tidak dapat diubah lagi"
    else:
        message = f"state tidak dapat diubah dari {current} ke {target.value}"
    return InvalidTransition(message, current)


def _reload(session: Session, incident_id: int) -> Incident:
    incident = session.get(Incident, incident_id, populate_existing=True)
    if incident is None:
        raise IncidentNotFound(incident_id)
    return incident


def change_state(session: Session, incident_id: int, target: IncidentState) -> Incident:
    """Apply an agent state change (``acknowledged`` / ``resolved``) and commit."""
    if target not in ALLOWED_FROM:
        raise ValueError(f"{target!r} is not an agent-settable state")
    allowed = ALLOWED_FROM[target]
    incident = get_incident(session, incident_id)
    if incident.state not in allowed:
        raise _transition_error(incident.state, target)
    result = session.execute(
        update(Incident)
        .where(Incident.id == incident_id, Incident.state.in_(allowed))
        .values(state=target.value)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    incident = _reload(session, incident_id)
    if result.rowcount == 0:  # type: ignore[attr-defined]  # lost a race
        raise _transition_error(incident.state, target)
    return incident


def _resolved_error(current: str) -> InvalidTransition:
    return InvalidTransition("incident sudah resolved; tidak dapat ditriage ulang", current)


def prepare_retriage(session: Session, incident_id: int) -> Incident:
    """Validate and prepare a retriage; the caller then submits the id to the runner.

    One conditional UPDATE decides, at write time, with no earlier read that
    could be stale: ``WHERE state != resolved``, resetting received / triaged /
    needs_review to ``received`` and leaving acknowledged as it is. Zero rows
    means resolved (409) or missing (404). The row is then reloaded and
    re-checked, so a resolve that lands between the write and the reload is
    refused too (only acknowledged can be resolved in that window: a row reset
    to received cannot be resolved until triage finishes).

    Raises ``IncidentNotFound`` or ``InvalidTransition`` (resolved).
    """
    result = session.execute(
        update(Incident)
        .where(Incident.id == incident_id, Incident.state != S.RESOLVED.value)
        .values(
            state=case(
                (Incident.state.in_(RETRIAGE_RESETS), S.RECEIVED.value),
                else_=Incident.state,
            )
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    incident = _reload(session, incident_id)
    if result.rowcount == 0 or incident.state == S.RESOLVED:  # type: ignore[attr-defined]
        raise _resolved_error(incident.state)
    return incident
