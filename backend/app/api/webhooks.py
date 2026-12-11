"""POST /api/webhooks/incidents (PRD section 5 F1)."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.db import DbSession, utcnow
from app.models.enums import IncidentState
from app.schemas.webhook import (
    IncidentWebhook,
    WebhookAccepted,
    WebhookDuplicate,
    WebhookValidationError,
)
from app.services.incident_ingest import ingest_incident
from app.services.signature import verify_signature
from app.services.triage_runner import stale_received_after

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


# Largest accepted body. A valid payload is at most a few KB (message <= 2000
# chars); the cap stops unauthenticated clients from making us buffer huge bodies.
MAX_BODY_BYTES = 64 * 1024


def _too_large() -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="payload too large")


async def raw_body(request: Request) -> bytes:
    """Raw request bytes (the HMAC covers these), read with a size cap.

    Rejected with 413 before the signature check: by Content-Length when sent,
    and while streaming for chunked bodies without one.
    """
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_BODY_BYTES:
                raise _too_large()
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="bad content-length") from None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise _too_large()
        chunks.append(chunk)
    return b"".join(chunks)


def _inline_refs(node: Any, defs: dict[str, Any]) -> Any:
    """Inline Pydantic ``$defs`` refs so the schema is valid inside openapi_extra."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            return _inline_refs(defs[ref.removeprefix("#/$defs/")], defs)
        return {k: _inline_refs(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(v, defs) for v in node]
    return node


def _request_body_schema() -> dict[str, Any]:
    schema = IncidentWebhook.model_json_schema()
    return _inline_refs(schema, schema.get("$defs", {}))


@router.post(
    "/incidents",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookAccepted,
    responses={
        200: {"model": WebhookDuplicate, "description": "event_id already received"},
        401: {"description": "invalid signature"},
        413: {"description": f"body larger than {MAX_BODY_BYTES} bytes"},
        422: {"model": WebhookValidationError, "description": "invalid payload"},
    },
    # The body is read raw (HMAC first), so FastAPI cannot infer it; document it here.
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _request_body_schema()}},
        }
    },
)
def receive_incident(
    body: Annotated[bytes, Depends(raw_body)],
    request: Request,
    db: DbSession,
    background: BackgroundTasks,
    x_signature: Annotated[str | None, Header()] = None,
) -> WebhookAccepted | JSONResponse:
    settings = request.app.state.settings
    # Signature first, over raw bytes: a bad signature is 401 even if the body is invalid.
    if not verify_signature(body, x_signature, settings.webhook_secret):
        logger.warning("webhook rejected: invalid signature")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

    # Validate. Errors carry type/loc/msg only, never the input (phone is PII).
    try:
        payload = IncidentWebhook.model_validate_json(body)
    except ValidationError as exc:
        errors = [
            {"type": e["type"], "loc": ["body", *e["loc"]], "msg": e["msg"]}
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        logger.info(
            "webhook rejected: invalid payload",
            extra={"error_fields": [".".join(map(str, e["loc"][1:])) for e in errors]},
        )
        return JSONResponse(status_code=422, content={"detail": errors})

    incident, created = ingest_incident(db, payload)
    runner = request.app.state.triage_runner
    if not created:
        # A redelivery of an event whose triage was lost (still received after
        # the stale threshold) queues it again; nothing else is reprocessed.
        lost = (
            incident.state == IncidentState.RECEIVED
            and incident.created_at < utcnow() - stale_received_after(settings)
            and incident.id not in runner.in_flight()
        )
        if lost:
            background.add_task(runner.submit, incident.id)
        logger.info(
            "webhook duplicate event_id=%s incident_id=%s requeued=%s",
            payload.event_id,
            incident.id,
            lost,
        )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=WebhookDuplicate(incident_id=incident.id, state=incident.state).model_dump(
                mode="json"
            ),
        )

    # After the response (DbSession already closed), hand the incident to the
    # dedicated triage pool; this request's thread is not held by the LLM call.
    background.add_task(runner.submit, incident.id)
    logger.info("webhook accepted event_id=%s incident_id=%s", payload.event_id, incident.id)
    return WebhookAccepted(incident_id=incident.id, state=incident.state)
