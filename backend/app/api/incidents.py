"""Dashboard incident endpoints (PRD section 5 F6). Rules live in services/incidents.py."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status

from app.db import DbSession
from app.models.enums import Category, IncidentState, Priority, TriageSource
from app.schemas.incident import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE,
    MAX_PAGE_SIZE,
    IncidentDetail,
    IncidentListItem,
    IncidentPage,
    IncidentStateUpdate,
)
from app.services import incidents as service
from app.services.csrf import csrf_rejection

router = APIRouter(prefix="/api/incidents", tags=["incidents"])

NOT_FOUND = "incident not found"
_ERRORS = {
    404: {"description": NOT_FOUND},
}


def require_xhr_from_trusted_origin(request: Request) -> None:
    """CSRF guard for state-changing calls (see services/csrf.py). Runs before
    body validation and the incident lookup, so a forged request learns nothing."""
    problem = csrf_rejection(
        request.headers.get("x-requested-with"),
        request.headers.get("origin"),
        request.headers.get("host"),
        request.app.state.settings.cors_origin_list,
    )
    if problem is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=problem)


_CSRF = [Depends(require_xhr_from_trusted_origin)]
_CSRF_ERRORS = {
    403: {"description": "missing X-Requested-With: XMLHttpRequest, or origin not allowed"}
}


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)


def _conflict(exc: service.InvalidTransition) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=exc.message)


@router.get("", response_model=IncidentPage)
def list_incidents(
    db: DbSession,
    priority: Priority | None = None,
    category: Category | None = None,
    state: IncidentState | None = None,
    triage_source: TriageSource | None = None,
    page: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> IncidentPage:
    """Untriaged first, resolved last, then priority rank, newest first."""
    filters = service.IncidentFilters(
        priority=priority, category=category, state=state, triage_source=triage_source
    )
    rows, total = service.list_incidents(db, filters, page=page, page_size=page_size)
    return IncidentPage(
        items=[IncidentListItem.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{incident_id}", response_model=IncidentDetail, responses=_ERRORS)
def get_incident(incident_id: int, db: DbSession) -> IncidentDetail:
    try:
        return IncidentDetail.model_validate(service.get_incident(db, incident_id))
    except service.IncidentNotFound:
        raise _not_found() from None


@router.patch(
    "/{incident_id}",
    response_model=IncidentDetail,
    responses={
        **_ERRORS,
        **_CSRF_ERRORS,
        409: {"description": "transition not allowed from the current state"},
    },
    dependencies=_CSRF,
)
def update_incident_state(
    incident_id: int, body: IncidentStateUpdate, db: DbSession
) -> IncidentDetail:
    """triaged/needs_review -> acknowledged/resolved; acknowledged -> resolved."""
    try:
        incident = service.change_state(db, incident_id, IncidentState(body.state))
    except service.IncidentNotFound:
        raise _not_found() from None
    except service.InvalidTransition as exc:
        raise _conflict(exc) from None
    return IncidentDetail.model_validate(incident)


@router.post(
    "/{incident_id}/retriage",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IncidentDetail,
    responses={**_ERRORS, **_CSRF_ERRORS, 409: {"description": "incident is resolved"}},
    dependencies=_CSRF,
)
def retriage_incident(
    incident_id: int, request: Request, db: DbSession, background: BackgroundTasks
) -> IncidentDetail:
    """Queue triage again. received/triaged/needs_review go back to ``received``;
    acknowledged keeps its state; resolved is refused (409)."""
    try:
        incident = service.prepare_retriage(db, incident_id)
    except service.IncidentNotFound:
        raise _not_found() from None
    except service.InvalidTransition as exc:
        raise _conflict(exc) from None
    # Submitted after the response, once this request's session is closed
    # (same pattern as the webhook).
    background.add_task(request.app.state.triage_runner.submit, incident.id)
    return IncidentDetail.model_validate(incident)
