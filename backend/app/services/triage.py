"""Triage orchestrator (PRD section 5 F2).

``run_triage`` is executed off the request path by ``TriageRunner``:

1. Short session: load the incident by id, copy the fields the LLM may see
   (``TriageInput``: no phone), close the session.
2. No session open: build the prompt, call the LLM, parse the output.
3. Any LLMError / TriageParseError, or any unexpected exception, falls back to
   the deterministic rules; ``triage_error`` records why.
4. New short session: write the result, ``triage_source`` and ``triaged_at``
   with conditional UPDATEs, and increment ``triage_runs``. If the write fails
   it is retried once, then the rule-based fallback is written instead
   (``triage_error="StoreError: <type>"``); if even that fails the row stays
   ``received`` and the periodic stale sweep (``TriageRunner``) queues it again.

Shutdown: if the LLM client was closed under the call (``LLMClientClosed``),
or the outcome is a fallback while the runner is stopping, nothing is stored
and nothing is logged as an error. A ``received`` row stays ``received`` and
the next process's stale sweep triages it.

State: LLM result -> ``triaged``; fallback -> ``needs_review``. A state an agent
set (``acknowledged``/``resolved``) is kept, decided by the database at write
time; triage fields are still written. A fallback never overwrites an earlier
LLM result (PRD section 5 F2): only ``triage_error`` is set (and
``triage_runs`` incremented), ``triaged_at`` and the fields stay, and a row a
retriage reset to ``received`` returns to ``triaged``. ``run_triage`` never
raises: there is no caller to report to. Every log line carries
``incident_id`` (``log_context``).

Known gap (accepted): the stale sweep only re-queues ``received`` rows. A
retriage of an ``acknowledged`` incident keeps that state, so if the process
stops before it runs (queued work is cancelled on shutdown, or it is
interrupted as above) the retriage is lost and the earlier result stays; the
agent has to click retriage again. Closing the gap needs a "retriage pending"
marker column, which is out of scope without migrations.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import ColumnElement, case, or_, update
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Incident
from app.models.enums import IncidentState, Priority, TriageSource
from app.schemas.triage import TriageResult
from app.services.fallback import rule_based_triage
from app.services.llm_client import LLMClientClosed, LLMError, LLMResponse
from app.services.log_context import (
    current_incident_id,
    log_fields,
    set_event_id,
    triage_log_context,
)
from app.services.triage_parser import TriageParseError, parse_triage
from app.services.triage_prompt import TriageInput, build_messages

logger = logging.getLogger(__name__)

# LLM output below this confidence is flagged for a human.
MIN_CONFIDENCE = 0.6
TRIAGE_ERROR_MAX_LEN = 500
_AGENT_STATES = {IncidentState.ACKNOWLEDGED.value, IncidentState.RESOLVED.value}


class SessionFactory(Protocol):
    def __call__(self) -> Session: ...


class CompletesChat(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> LLMResponse: ...


@dataclass(frozen=True)
class TriageOutcome:
    result: TriageResult
    source: TriageSource
    error: str | None
    llm_latency_ms: int | None
    # The LLM client was closed under the call (shutdown): nothing is stored.
    interrupted: bool = False


def _error_text(exc: BaseException, *, include_message: bool = True) -> str:
    text = f"{type(exc).__name__}: {exc}" if include_message else type(exc).__name__
    if len(text) > TRIAGE_ERROR_MAX_LEN:
        text = text[: TRIAGE_ERROR_MAX_LEN - 1] + "…"
    return text


def triage_input(incident_input: TriageInput, llm_client: CompletesChat) -> TriageOutcome:
    """Steps 2-3: LLM with rule-based fallback. Never raises."""
    try:
        response = llm_client.complete(build_messages(incident_input))
        result = parse_triage(response.content)
    except LLMClientClosed as exc:
        fallback = rule_based_triage(incident_input.status, incident_input.message)
        return TriageOutcome(fallback, TriageSource.FALLBACK, _error_text(exc), None, True)
    except (LLMError, TriageParseError) as exc:
        error = _error_text(exc)
    except Exception as exc:  # anything else must still end in the fallback
        logger.exception(
            "triage: unexpected error incident_id=%s, using fallback",
            current_incident_id(),
            extra=log_fields(),
        )
        # The message of an unknown exception could contain anything (PII,
        # internals) and triage_error is shown on the dashboard: store the type only.
        error = _error_text(exc, include_message=False)
    else:
        if result.priority == Priority.CRITICAL or result.confidence < MIN_CONFIDENCE:
            result = result.model_copy(update={"requires_human": True})
        return TriageOutcome(result, TriageSource.LLM, None, response.latency_ms)

    fallback = rule_based_triage(incident_input.status, incident_input.message)
    return TriageOutcome(fallback, TriageSource.FALLBACK, error, None)


def _load(session_factory: SessionFactory, incident_id: int) -> tuple[TriageInput, str] | None:
    with session_factory() as session:
        incident = session.get(Incident, incident_id)
        if incident is None:
            return None
        return (
            TriageInput(
                order_id=incident.order_id,
                status=incident.status,
                previous_status=incident.previous_status,
                message=incident.message,
            ),
            incident.event_id,
        )


def _store(session_factory: SessionFactory, incident_id: int, outcome: TriageOutcome) -> bool:
    """Write ``outcome``; False if the incident no longer exists.

    Conditional UPDATEs, evaluated by the database at write time, so an agent
    state change that lands while triage runs is never overwritten.
    """
    result = outcome.result
    keep_agent_state = case(
        (Incident.state.in_(_AGENT_STATES), Incident.state),
        else_=(
            IncidentState.TRIAGED.value
            if outcome.source == TriageSource.LLM
            else IncidentState.NEEDS_REVIEW.value
        ),
    )
    values = {
        "category": result.category.value,
        "priority": result.priority.value,
        "sentiment": result.sentiment.value,
        "summary": result.summary,
        "suggested_action": result.suggested_action,
        "requires_human": result.requires_human,
        "confidence": result.confidence,
        "triage_source": outcome.source.value,
        "triage_error": outcome.error,
        "triaged_at": utcnow(),
        "state": keep_agent_state,
        "triage_runs": Incident.triage_runs + 1,
    }
    llm = TriageSource.LLM.value
    with session_factory() as session:
        if outcome.source == TriageSource.LLM:
            updated = _update(session, incident_id, values)
        else:
            # A fallback never replaces an earlier LLM result (e.g. a retriage that
            # fails): keep its fields, record why this run fell back.
            updated = _update(
                session,
                incident_id,
                values,
                or_(Incident.triage_source.is_(None), Incident.triage_source != llm),
            ) or _update(
                session,
                incident_id,
                {
                    "triage_error": outcome.error,
                    "triage_runs": Incident.triage_runs + 1,
                    # A retriage reset it to received: the kept LLM result is triaged.
                    "state": case(
                        (
                            Incident.state == IncidentState.RECEIVED.value,
                            IncidentState.TRIAGED.value,
                        ),
                        else_=Incident.state,
                    ),
                },
                Incident.triage_source == llm,
            )
        session.commit()
        return updated


def _update(
    session: Session, incident_id: int, values: dict[str, Any], *conditions: ColumnElement[bool]
) -> bool:
    result = session.execute(
        update(Incident)
        .where(Incident.id == incident_id, *conditions)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


def _persist(
    session_factory: SessionFactory,
    incident_id: int,
    incident_input: TriageInput,
    outcome: TriageOutcome,
) -> tuple[bool, TriageOutcome] | None:
    """Store ``outcome``; retry once, then store the rule-based fallback instead.

    Returns ``(stored, outcome_written)``, or None if nothing could be written
    (the row stays ``received`` and the periodic stale sweep retries it).
    """
    error: Exception | None = None
    for attempt in (1, 2):
        try:
            return _store(session_factory, incident_id, outcome), outcome
        except Exception as exc:
            error = exc
            logger.warning(
                "triage: store failed incident_id=%s attempt=%d error=%s",
                incident_id,
                attempt,
                type(exc).__name__,
                extra=log_fields(),
            )
    fallback = TriageOutcome(
        rule_based_triage(incident_input.status, incident_input.message),
        TriageSource.FALLBACK,
        f"StoreError: {type(error).__name__}",
        None,
    )
    try:
        return _store(session_factory, incident_id, fallback), fallback
    except Exception:
        logger.exception(
            "triage: could not store any result incident_id=%s; left received for the sweep",
            incident_id,
            extra=log_fields(),
        )
        return None


def _never() -> bool:
    return False


def run_triage(
    session_factory: SessionFactory,
    incident_id: int,
    llm_client: CompletesChat,
    *,
    stopping: Callable[[], bool] = _never,
) -> None:
    """Triage one incident and store the result (steps 1-4). Never raises.

    ``stopping`` (the runner's shutdown flag) is checked once the outcome is
    known: a fallback produced while the process shuts down, or after the LLM
    client was closed under the call, is not stored (see module docstring).
    """
    with triage_log_context(incident_id):
        started = time.monotonic()
        try:
            loaded = _load(session_factory, incident_id)
            if loaded is None:
                logger.warning(
                    "triage: incident_id=%s not found, skipped", incident_id, extra=log_fields()
                )
                return
            incident_input, event_id = loaded
            set_event_id(event_id)

            outcome = triage_input(incident_input, llm_client)
            if outcome.interrupted or (outcome.source == TriageSource.FALLBACK and stopping()):
                logger.info(
                    "triage: interrupted by shutdown incident_id=%s error=%s; nothing stored, "
                    "left for the stale sweep",
                    incident_id,
                    (outcome.error or "-").split(":", 1)[0],
                    extra=log_fields(),
                )
                return
            persisted = _persist(session_factory, incident_id, incident_input, outcome)
            if persisted is None:
                return
            stored, outcome = persisted
            if not stored:
                logger.warning(
                    "triage: incident_id=%s deleted before store", incident_id, extra=log_fields()
                )
                return
            logger.info(
                "triage done incident_id=%s event_id=%s triage_source=%s priority=%s "
                "llm_latency_ms=%s duration_ms=%d error=%s",
                incident_id,
                event_id,
                outcome.source.value,
                outcome.result.priority.value,
                outcome.llm_latency_ms,
                int((time.monotonic() - started) * 1000),
                (outcome.error or "-").split(":", 1)[0],
                extra={
                    **log_fields(),
                    "triage_source": outcome.source.value,
                    "llm_latency_ms": outcome.llm_latency_ms,
                },
            )
        except Exception:  # background job: log, never raise
            logger.exception("triage: failed for incident_id=%s", incident_id, extra=log_fields())
