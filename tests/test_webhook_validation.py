"""POST /api/webhooks/incidents (PRD section 5 F1): signature, validation, idempotency."""

import json
import logging
from datetime import UTC, datetime

import pytest
from app.models.enums import OrderStatus
from sqlalchemy import func, select

FULL_PHONE_DIGITS = "81234567890"  # national part of the fixture phone
MASKED = "+62812****7890"


def _incidents(session_factory):
    from app.models import Incident

    with session_factory() as s:
        return s.scalars(select(Incident)).all()


def _count(session_factory) -> int:
    from app.models import Incident

    with session_factory() as s:
        return s.scalar(select(func.count()).select_from(Incident))


# 202 valid


def test_valid_event_returns_202_with_incident_id_and_received_state(
    client, signed_post, triage_calls
):
    response = signed_post(client)

    assert response.status_code == 202
    body = response.json()
    assert body == {"incident_id": body["incident_id"], "state": "received"}
    assert isinstance(body["incident_id"], int)


def test_valid_event_stores_row_with_masked_phone_only(
    client, signed_post, session_factory, triage_calls
):
    signed_post(client)

    [row] = _incidents(session_factory)
    assert row.event_id == "7f1c2e4a-1b2c-4d5e-9f00-123456789abc"
    assert row.source == "laravel-order-service"
    assert row.order_id == "12345"
    assert row.customer_phone_masked == MASKED
    assert row.status == "delayed"
    assert row.previous_status == "processing"
    assert row.message == "Pesanan saya belum sampai sudah 5 hari"
    assert row.state == "received"
    assert row.occurred_at == datetime(2026, 12, 11, 2, 30, tzinfo=UTC)
    assert row.raw_payload["customer_phone"] == MASKED
    assert row.raw_payload["order_id"] == "12345"  # string, like the column
    stored = json.dumps(row.raw_payload) + " ".join(
        str(getattr(row, c.key)) for c in row.__table__.columns
    )
    assert FULL_PHONE_DIGITS not in stored


def test_valid_event_schedules_triage_for_the_new_incident(client, signed_post, triage_calls):
    response = signed_post(client)

    assert triage_calls == [response.json()["incident_id"]]


@pytest.mark.parametrize(
    "phone",
    ["+6281234567890", "6281234567890", "081234567890", " +6281234567890 "],
)
def test_phone_formats_are_normalised_then_masked(
    client, signed_post, make_webhook_payload, session_factory, triage_calls, phone
):
    response = signed_post(client, make_webhook_payload(customer_phone=phone))

    assert response.status_code == 202
    [row] = _incidents(session_factory)
    assert row.customer_phone_masked == MASKED


@pytest.mark.parametrize("order_id", [12345, "12345", "ORD-2026-0001"])
def test_order_id_int_or_string_is_stored_as_string(
    client, signed_post, make_webhook_payload, session_factory, triage_calls, order_id
):
    assert signed_post(client, make_webhook_payload(order_id=order_id)).status_code == 202

    [row] = _incidents(session_factory)
    assert row.order_id == str(order_id)


def test_optional_fields_may_be_omitted_or_null(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    first = make_webhook_payload(event_id="a", drop=("previous_status", "message"))
    second = make_webhook_payload(event_id="b", previous_status=None, message=None)

    assert signed_post(client, first).status_code == 202
    assert signed_post(client, second).status_code == 202
    for row in _incidents(session_factory):
        assert row.previous_status is None
        assert row.message is None


def test_unknown_extra_fields_are_ignored_and_not_stored(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    payload = make_webhook_payload(customer_name="Budi", alt_phone="+6289999999999")

    assert signed_post(client, payload).status_code == 202
    [row] = _incidents(session_factory)
    assert "customer_name" not in row.raw_payload
    assert "alt_phone" not in row.raw_payload


def test_message_may_contain_newlines_and_tabs(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    payload = make_webhook_payload(message="baris 1\r\nbaris 2\tkolom")

    assert signed_post(client, payload).status_code == 202
    [row] = _incidents(session_factory)
    assert row.message == "baris 1\r\nbaris 2\tkolom"


@pytest.mark.parametrize(
    "event_id", ["evt_2026.12:abc-DEF", "7f1c2e4a-1b2c-4d5e-9f00-123456789abc"]
)
def test_event_id_charset_is_accepted(
    client, signed_post, make_webhook_payload, triage_calls, event_id
):
    assert signed_post(client, make_webhook_payload(event_id=event_id)).status_code == 202


def test_boundary_lengths_are_accepted(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    payload = make_webhook_payload(
        event_id="e" * 64, source="s" * 255, order_id="o" * 255, message="m" * 2000
    )

    assert signed_post(client, payload).status_code == 202


@pytest.mark.parametrize("status", [s.value for s in OrderStatus])
def test_every_prd_order_status_is_accepted(
    client, signed_post, make_webhook_payload, session_factory, triage_calls, status
):
    payload = make_webhook_payload(status=status, previous_status=status)

    assert signed_post(client, payload).status_code == 202
    [row] = _incidents(session_factory)
    assert (row.status, row.previous_status) == (status, status)


def test_occurred_at_with_z_suffix_is_accepted_and_stored_as_utc(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    payload = make_webhook_payload(occurred_at="2026-12-11T02:30:00Z")

    assert signed_post(client, payload).status_code == 202
    [row] = _incidents(session_factory)
    assert row.occurred_at == datetime(2026, 12, 11, 2, 30, tzinfo=UTC)


# 200 duplicate


def test_duplicate_event_returns_200_with_existing_incident_and_one_row(
    client, signed_post, session_factory, triage_calls
):
    first = signed_post(client)
    second = signed_post(client)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json() == {
        "incident_id": first.json()["incident_id"],
        "state": "received",
        "duplicate": True,
    }
    assert _count(session_factory) == 1
    assert triage_calls == [first.json()["incident_id"]]  # not processed again


def test_duplicate_returns_current_state_and_keeps_original_data(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    from app.models import Incident

    signed_post(client)
    with session_factory() as s:
        s.scalars(select(Incident)).one().state = "triaged"
        s.commit()

    resend = make_webhook_payload(message="changed text", status="failed")
    response = signed_post(client, resend)

    assert response.status_code == 200
    assert response.json()["state"] == "triaged"
    [row] = _incidents(session_factory)
    assert row.message == "Pesanan saya belum sampai sudah 5 hari"
    assert row.status == "delayed"


def test_duplicate_event_with_invalid_signature_returns_401_not_the_existing_incident(
    client, signed_post, triage_calls
):
    """Signature is checked before idempotency: a forged replay learns nothing."""
    signed_post(client)

    response = signed_post(client, secret="not-the-secret")

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid signature"}
    assert len(triage_calls) == 1


# 422 invalid payload

INVALID_CASES = [
    # event_id charset, control characters / NUL (Postgres rejects NUL -> would be a 500)
    ("NUL in event_id", {"event_id": "abc\u0000def"}, "event_id"),
    ("space in event_id", {"event_id": "abc def"}, "event_id"),
    ("slash in event_id", {"event_id": "abc/def"}, "event_id"),
    ("unicode in event_id", {"event_id": "évènement"}, "event_id"),
    ("NUL in source", {"source": "laravel\u0000"}, "source"),
    ("control char in source", {"source": "lara\u0007vel"}, "source"),
    ("NUL in order_id", {"order_id": "12\u000034"}, "order_id"),
    ("NUL in message", {"message": "halo\u0000"}, "message"),
    ("bell in message", {"message": "halo\u0007"}, "message"),
    ("escape in message", {"message": "halo\u001b[31m"}, "message"),
    # occurred_at bounds and format
    ("occurred_at year 1", {"occurred_at": "0001-01-01T00:00:00+07:00"}, "occurred_at"),
    ("occurred_at year 9999", {"occurred_at": "9999-12-31T23:59:59-07:00"}, "occurred_at"),
    ("occurred_at before 2000", {"occurred_at": "1999-12-31T23:59:59+00:00"}, "occurred_at"),
    ("occurred_at far future", {"occurred_at": "2100-01-01T00:00:00+00:00"}, "occurred_at"),
    ("occurred_at numeric string", {"occurred_at": "1765420200"}, "occurred_at"),
    ("occurred_at date only", {"occurred_at": "2026-12-11"}, "occurred_at"),
    # missing required fields
    ("missing event_id", {"drop": ("event_id",)}, "event_id"),
    ("missing source", {"drop": ("source",)}, "source"),
    ("missing order_id", {"drop": ("order_id",)}, "order_id"),
    ("missing customer_phone", {"drop": ("customer_phone",)}, "customer_phone"),
    ("missing status", {"drop": ("status",)}, "status"),
    ("missing occurred_at", {"drop": ("occurred_at",)}, "occurred_at"),
    # enums
    ("unknown status", {"status": "lost"}, "status"),
    ("status wrong case", {"status": "Delayed"}, "status"),
    ("null status", {"status": None}, "status"),
    ("unknown previous_status", {"previous_status": "teleported"}, "previous_status"),
    # phone
    ("phone too short", {"customer_phone": "+62812345"}, "customer_phone"),
    ("phone too long", {"customer_phone": "+62812345678901234"}, "customer_phone"),
    ("phone foreign country", {"customer_phone": "+15551234567"}, "customer_phone"),
    ("phone with separators", {"customer_phone": "0812-3456-7890"}, "customer_phone"),
    ("phone letters", {"customer_phone": "08123abc7890"}, "customer_phone"),
    ("phone national too short", {"customer_phone": "081234567"}, "customer_phone"),
    ("phone as number", {"customer_phone": 6281234567890}, "customer_phone"),
    # occurred_at timezone and type
    ("naive occurred_at", {"occurred_at": "2026-12-11T09:30:00"}, "occurred_at"),
    ("occurred_at not a date", {"occurred_at": "yesterday"}, "occurred_at"),
    ("occurred_at unix timestamp", {"occurred_at": 1765420200}, "occurred_at"),
    # lengths
    ("empty event_id", {"event_id": ""}, "event_id"),
    ("oversize event_id", {"event_id": "e" * 65}, "event_id"),
    ("empty source", {"source": ""}, "source"),
    ("oversize source", {"source": "s" * 256}, "source"),
    ("blank order_id", {"order_id": "   "}, "order_id"),
    ("oversize order_id", {"order_id": "o" * 256}, "order_id"),
    ("oversize message", {"message": "m" * 2001}, "message"),
    # wrong types
    ("event_id as number", {"event_id": 123}, "event_id"),
    ("order_id zero", {"order_id": 0}, "order_id"),
    ("order_id negative", {"order_id": -5}, "order_id"),
    ("order_id float", {"order_id": 1.5}, "order_id"),
    ("order_id bool", {"order_id": True}, "order_id"),
    ("order_id list", {"order_id": [1]}, "order_id"),
    ("order_id beyond bigint", {"order_id": 2**64}, "order_id"),
    ("message as object", {"message": {"text": "x"}}, "message"),
    ("source as list", {"source": ["a"]}, "source"),
]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [pytest.param(o, f, id=name) for name, o, f in INVALID_CASES],
)
def test_invalid_field_returns_422_naming_the_field(
    client, signed_post, make_webhook_payload, session_factory, triage_calls, overrides, field
):
    response = signed_post(client, make_webhook_payload(**overrides))

    assert response.status_code == 422
    locs = [tuple(err["loc"]) for err in response.json()["detail"]]
    assert any(loc[:2] == ("body", field) for loc in locs), locs
    assert _count(session_factory) == 0
    assert triage_calls == []


@pytest.mark.parametrize(
    "body",
    [b"not json at all", b"", b"[]", b'"a string"', b'{"event_id": "x",'],
    ids=["text", "empty", "array", "string", "truncated"],
)
def test_non_object_or_non_json_body_with_valid_signature_returns_422(
    client, signed_post, session_factory, body
):
    response = signed_post(client, body=body)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert _count(session_factory) == 0


def test_422_response_does_not_echo_input_values(client, signed_post, make_webhook_payload):
    response = signed_post(client, make_webhook_payload(customer_phone="+628123456789012345"))

    assert response.status_code == 422
    assert "8123456789012345" not in response.text
    for err in response.json()["detail"]:
        assert set(err) == {"type", "loc", "msg"}


# 401 signature


def test_missing_signature_header_returns_401(client, signed_post, session_factory):
    response = signed_post(client, omit_signature=True)

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid signature"}
    assert _count(session_factory) == 0


def test_wrong_secret_returns_401(client, signed_post, session_factory, triage_calls):
    response = signed_post(client, secret="not-the-secret")

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid signature"}
    assert _count(session_factory) == 0
    assert triage_calls == []


@pytest.mark.parametrize(
    "header",
    [
        "",
        "garbage",
        "sha256=",
        "sha256=zz",
        "sha1=0123456789abcdef0123456789abcdef01234567",
        "0" * 64,  # hex without the sha256= prefix
        "sha256=ünïcode".encode("latin-1"),  # non-ASCII header bytes
    ],
    ids=["empty", "garbage", "no-hex", "non-hex", "sha1", "no-prefix", "non-ascii"],
)
def test_malformed_signature_header_returns_401(client, signed_post, header):
    response = signed_post(client, signature=header)

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid signature"}


def test_body_tampered_after_signing_returns_401(client, signed_post, make_webhook_payload):
    original = json.dumps(make_webhook_payload()).encode()
    tampered = json.dumps(make_webhook_payload(status="cancelled")).encode()

    response = signed_post(client, body=tampered, signed_body=original)

    assert response.status_code == 401


def test_signature_over_reserialised_json_is_rejected(client, signed_post, make_webhook_payload):
    """The HMAC covers the raw bytes; same JSON with other whitespace must not pass."""
    payload = make_webhook_payload()
    sent = json.dumps(payload, separators=(",", ":")).encode()
    signed = json.dumps(payload, indent=2).encode()

    assert signed_post(client, body=sent, signed_body=signed).status_code == 401


def test_bad_signature_with_invalid_body_returns_401_not_422(client, signed_post):
    response = signed_post(client, body=b"not json", signature="sha256=" + "0" * 64)

    assert response.status_code == 401


def test_uppercase_hex_signature_is_accepted(
    client, signed_post, make_webhook_payload, triage_calls
):
    import hashlib
    import hmac

    from conftest import TEST_WEBHOOK_SECRET

    secret = TEST_WEBHOOK_SECRET.encode()
    body = json.dumps(make_webhook_payload()).encode()
    digest = hmac.new(secret, body, hashlib.sha256).hexdigest().upper()

    assert signed_post(client, body=body, signature=f"sha256={digest}").status_code == 202


# logging


def test_full_phone_never_appears_in_logs(
    client, signed_post, make_webhook_payload, caplog, triage_calls
):
    caplog.set_level(logging.DEBUG)

    signed_post(client)  # 202
    signed_post(client)  # 200 duplicate
    signed_post(client, make_webhook_payload(event_id="x", status="lost"))  # 422

    assert FULL_PHONE_DIGITS not in caplog.text
    assert any("7f1c2e4a" in r.getMessage() for r in caplog.records)


# body size cap


def test_oversized_body_returns_413_before_signature_check(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    from app.api.webhooks import MAX_BODY_BYTES

    payload = make_webhook_payload(padding="x" * (MAX_BODY_BYTES + 1))

    response = signed_post(client, payload)  # validly signed, still too large

    assert response.status_code == 413
    assert _count(session_factory) == 0
    assert triage_calls == []


def test_oversized_chunked_body_without_content_length_returns_413(client, session_factory):
    from app.api.webhooks import MAX_BODY_BYTES

    def chunks():
        for _ in range(MAX_BODY_BYTES // 1024 + 2):
            yield b"x" * 1024

    response = client.post(
        "/api/webhooks/incidents",
        content=chunks(),
        headers={"X-Signature": "sha256=" + "0" * 64},
    )

    assert response.status_code == 413
    assert _count(session_factory) == 0


def test_non_numeric_content_length_returns_400(client, session_factory):
    response = client.post(
        "/api/webhooks/incidents",
        content=b"{}",
        headers={"Content-Length": "abc", "X-Signature": "sha256=" + "0" * 64},
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "bad content-length"}
    assert _count(session_factory) == 0


def test_body_just_under_cap_is_processed(client, signed_post, make_webhook_payload, triage_calls):
    from app.api.webhooks import MAX_BODY_BYTES

    base = len(json.dumps(make_webhook_payload(padding="")).encode())
    payload = make_webhook_payload(padding="x" * (MAX_BODY_BYTES - base))

    assert len(json.dumps(payload).encode()) == MAX_BODY_BYTES
    assert signed_post(client, payload).status_code == 202


# OpenAPI


def test_openapi_documents_the_webhook_request_body(client):
    spec = client.get("/openapi.json").json()

    body = spec["paths"]["/api/webhooks/incidents"]["post"]["requestBody"]
    schema = body["content"]["application/json"]["schema"]
    assert set(schema["required"]) >= {
        "event_id",
        "source",
        "order_id",
        "customer_phone",
        "status",
        "occurred_at",
    }
    assert "delayed" in json.dumps(schema)
    assert "$defs" not in json.dumps(schema)


def test_phone_number_typed_in_message_is_redacted_before_storage(
    client, signed_post, make_webhook_payload, session_factory
):
    from app.models import Incident

    payload = make_webhook_payload(message="Tolong hubungi saya di 0812-9999-1234 ya, kecewa")
    response = signed_post(client, payload)
    assert response.status_code == 202

    with session_factory() as s:
        row = s.get(Incident, response.json()["incident_id"])
        assert "9999" not in row.message
        assert "9999" not in str(row.raw_payload)
        assert "kecewa" in row.message


def test_signature_uses_the_app_settings_secret_not_the_global_cache(
    engine, signed_post, make_webhook_payload, triage_calls
):
    """The secret comes from the app's own settings, like the rest of the handler."""
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient

    app = create_app(engine=engine, triage_workers=0)
    app.state.settings = Settings(_env_file=None, webhook_secret="per-app-secret")

    with TestClient(app) as client:
        wrong = signed_post(client, make_webhook_payload(event_id="evt-a"))  # global secret
        right = signed_post(client, make_webhook_payload(event_id="evt-b"), secret="per-app-secret")

    assert wrong.status_code == 401
    assert right.status_code == 202
