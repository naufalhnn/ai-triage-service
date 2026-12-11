"""Per-triage log context (PRD section 7: structured logs per incident).

``run_triage`` sets the incident id (and event id) for the duration of one
triage; any module logging on that thread (LLM client, orchestrator) adds
``log_fields()`` to its ``extra`` and ``incident_id=`` to its message, so every
triage-related line can be traced to its incident without passing ids around.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_incident_id: ContextVar[int | None] = ContextVar("triage_incident_id", default=None)
_event_id: ContextVar[str | None] = ContextVar("triage_event_id", default=None)


@contextmanager
def triage_log_context(incident_id: int, event_id: str | None = None) -> Iterator[None]:
    tokens = (_incident_id.set(incident_id), _event_id.set(event_id))
    try:
        yield
    finally:
        _incident_id.reset(tokens[0])
        _event_id.reset(tokens[1])


def set_event_id(event_id: str | None) -> None:
    """Fill in the event id once it is known (after the incident is loaded)."""
    _event_id.set(event_id)


def current_incident_id() -> int | None:
    return _incident_id.get()


def log_fields() -> dict[str, Any]:
    """``extra`` fields for the current triage (empty outside one)."""
    fields: dict[str, Any] = {}
    if (incident_id := _incident_id.get()) is not None:
        fields["incident_id"] = incident_id
    if (event_id := _event_id.get()) is not None:
        fields["event_id"] = event_id
    return fields
