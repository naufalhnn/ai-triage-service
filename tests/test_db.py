import threading
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

WIB = timezone(timedelta(hours=7))


def _incident(**overrides):
    from app.models import Incident

    fields = {
        "event_id": "7f1c2e4a-1b2c-4d5e-9f00-123456789abc",
        "source": "laravel-order-service",
        "order_id": "12345",
        "customer_phone_masked": "+62812****7890",
        "status": "delayed",
        "previous_status": "processing",
        "message": "Pesanan saya belum sampai sudah 5 hari",
        "occurred_at": datetime(2026, 12, 11, 9, 30, tzinfo=WIB),
        "raw_payload": {
            "event_id": "7f1c2e4a-1b2c-4d5e-9f00-123456789abc",
            "order_id": 12345,
            "customer_phone": "+62812****7890",
            "status": "delayed",
        },
    }
    fields.update(overrides)
    return Incident(**fields)


def test_incident_is_created_and_read_back_on_sqlite(session_factory):
    from app.models import Incident

    with session_factory() as s:
        s.add(_incident())
        s.commit()

    with session_factory() as s:
        got = s.scalars(select(Incident)).one()

    assert got.id is not None
    assert got.event_id == "7f1c2e4a-1b2c-4d5e-9f00-123456789abc"
    assert got.source == "laravel-order-service"
    assert got.order_id == "12345"
    assert got.customer_phone_masked == "+62812****7890"
    assert got.status == "delayed"
    assert got.previous_status == "processing"
    assert got.message == "Pesanan saya belum sampai sudah 5 hari"
    assert got.raw_payload["order_id"] == 12345


def test_new_incident_defaults_to_received_and_untriaged(db_session):
    db_session.add(_incident())
    db_session.commit()
    db_session.expire_all()

    from app.models import Incident

    got = db_session.scalars(select(Incident)).one()
    assert got.state == "received"
    assert got.requires_human is False
    assert got.created_at is not None
    for column in (
        "category",
        "priority",
        "sentiment",
        "summary",
        "suggested_action",
        "confidence",
        "triage_source",
        "triage_error",
        "triaged_at",
    ):
        assert getattr(got, column) is None, column


def test_triage_fields_round_trip(session_factory):
    from app.models import Incident

    triaged_at = datetime(2026, 12, 11, 3, 0, 5, tzinfo=UTC)
    with session_factory() as s:
        s.add(
            _incident(
                state="needs_review",
                category="delivery_delay",
                priority="high",
                sentiment="negative",
                summary="Pelanggan menunggu 5 hari.",
                suggested_action="Hubungi kurir dan beri estimasi baru.",
                requires_human=True,
                confidence=0.0,
                triage_source="fallback",
                triage_error="LLMTimeout: read timed out",
                triaged_at=triaged_at,
            )
        )
        s.commit()

    with session_factory() as s:
        got = s.scalars(select(Incident)).one()

    assert got.state == "needs_review"
    assert got.category == "delivery_delay"
    assert got.priority == "high"
    assert got.sentiment == "negative"
    assert got.requires_human is True
    assert got.confidence == 0.0
    assert got.triage_source == "fallback"
    assert got.triage_error == "LLMTimeout: read timed out"
    assert got.triaged_at == triaged_at


def test_timestamps_read_back_timezone_aware_in_utc(session_factory):
    from app.models import Incident

    occurred = datetime(2026, 12, 11, 9, 30, tzinfo=WIB)
    with session_factory() as s:
        s.add(_incident(occurred_at=occurred))
        s.commit()

    with session_factory() as s:
        got = s.scalars(select(Incident)).one()

    assert got.occurred_at == occurred  # same instant
    assert got.occurred_at.utcoffset() == timedelta(0)
    assert got.created_at.utcoffset() == timedelta(0)


def test_naive_datetime_is_rejected(db_session):
    db_session.add(_incident(occurred_at=datetime(2026, 12, 11, 9, 30)))

    with pytest.raises(Exception, match="timezone-aware"):
        db_session.commit()


def test_event_id_is_unique(db_session):
    db_session.add(_incident())
    db_session.commit()

    db_session.add(_incident())
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_raw_payload_nested_json_round_trips(session_factory):
    from app.models import Incident

    payload = {"a": [1, 2, {"b": None}], "message": "kecewa sekali", "ok": True}
    with session_factory() as s:
        s.add(_incident(raw_payload=payload))
        s.commit()

    with session_factory() as s:
        assert s.scalars(select(Incident)).one().raw_payload == payload


def test_sqlite_connection_usable_from_another_thread(engine):
    # FastAPI runs sync endpoints in a threadpool; SQLite must not refuse that.
    errors = []
    with engine.connect() as conn:

        def use_connection():
            try:
                conn.execute(text("select 1"))
            except Exception as exc:  # pragma: no cover - only on failure
                errors.append(exc)

        t = threading.Thread(target=use_connection)
        t.start()
        t.join()

    assert errors == []


def test_in_memory_sqlite_engine_shares_one_database():
    from app.db import init_db, make_engine

    eng = make_engine("sqlite://")
    init_db(eng)

    with eng.connect() as other:
        assert "incidents" in inspect(other).get_table_names()
    eng.dispose()


def test_app_startup_creates_tables():
    from app.db import make_engine
    from app.main import create_app

    eng = make_engine("sqlite://")
    assert "incidents" not in inspect(eng).get_table_names()

    with TestClient(create_app(engine=eng)):
        pass

    assert "incidents" in inspect(eng).get_table_names()
    eng.dispose()


def test_get_db_yields_from_app_state_session_factory_and_closes():
    from app.db import get_db

    opened = []

    def factory():
        session = Session()
        opened.append(session)
        return session

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=factory)))
    gen = get_db(request)
    session = next(gen)
    assert opened == [session]

    with pytest.raises(StopIteration):
        next(gen)
    assert not session.in_transaction()


def test_db_session_dependency_is_bound_to_the_app_engine(client, session_factory):
    from app.db import DbSession
    from app.models import Incident

    with session_factory() as s:
        s.add(_incident())
        s.commit()

    @client.app.get("/_probe")
    def probe(db: DbSession) -> dict:
        return {"count": len(db.scalars(select(Incident)).all())}

    assert client.get("/_probe").json() == {"count": 1}


def test_request_session_is_closed_before_background_task_runs(client):
    """Webhook schedules a 30-60 s LLM call; its request session must not be held."""
    from app.db import DbSession

    seen = {}

    def background_job(db: Session) -> None:
        seen["request_session_still_open"] = db.in_transaction()
        # Background work opens its own short session from the shared factory.
        with client.app.state.session_factory() as own:
            seen["own_session_works"] = own.execute(text("select 1")).scalar() == 1

    @client.app.post("/_bg")
    def schedule(db: DbSession, background: BackgroundTasks) -> dict:
        db.execute(text("select 1"))  # begins a transaction, holds a connection
        background.add_task(background_job, db)
        return {}

    assert client.post("/_bg").status_code == 200
    assert seen == {"request_session_still_open": False, "own_session_works": True}


def test_make_engine_applies_pool_settings_to_postgres():
    from app.db import make_engine

    eng = make_engine(
        "postgresql+psycopg://u:p@localhost:5432/db", pool_size=3, max_overflow=7, pool_timeout=9
    )

    assert eng.pool.size() == 3
    assert eng.pool._max_overflow == 7
    assert eng.pool.timeout() == 9
    eng.dispose()


def test_make_engine_ignores_pool_settings_for_sqlite():
    from app.db import make_engine

    eng = make_engine("sqlite://", pool_size=3, max_overflow=7, pool_timeout=9)

    with eng.connect() as conn:
        assert conn.execute(text("select 1")).scalar() == 1
    eng.dispose()


def test_create_app_without_engine_uses_settings_pool(monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("DB_POOL_SIZE", "4")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "2")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "5")
    get_settings.cache_clear()
    try:
        app = create_app()
        pool = app.state.engine.pool
        assert (pool.size(), pool._max_overflow, pool.timeout()) == (4, 2, 5)
        assert app.state.session_factory.kw["bind"] is app.state.engine
    finally:
        get_settings.cache_clear()


def test_is_unique_violation_on_sqlite(db_session):
    from app.db import is_unique_violation

    db_session.add(_incident())
    db_session.commit()

    db_session.add(_incident())
    with pytest.raises(IntegrityError) as dup:
        db_session.commit()
    db_session.rollback()
    assert is_unique_violation(dup.value)

    db_session.add(_incident(event_id="other", source=None))
    with pytest.raises(IntegrityError) as not_null:
        db_session.commit()
    db_session.rollback()
    assert not is_unique_violation(not_null.value)


def test_is_unique_violation_on_postgres_sqlstate():
    from app.db import is_unique_violation

    class FakePgError(Exception):
        def __init__(self, sqlstate):
            super().__init__("boom")
            self.sqlstate = sqlstate

    assert is_unique_violation(IntegrityError("INSERT", {}, FakePgError("23505")))
    assert not is_unique_violation(IntegrityError("INSERT", {}, FakePgError("23502")))


def test_priority_rank_orders_critical_first_and_null_last(db_session):
    from app.models import Incident
    from app.models.enums import priority_rank

    for i, prio in enumerate(["low", None, "critical", "medium", "high"]):
        db_session.add(_incident(event_id=f"e{i}", priority=prio))
    db_session.commit()

    rows = db_session.scalars(
        select(Incident.priority).order_by(priority_rank(Incident.priority).desc())
    ).all()
    assert rows == ["critical", "high", "medium", "low", None]


def test_length_limits_are_exported_and_match_columns():
    from app.models.incident import (
        EVENT_ID_MAX_LEN,
        MESSAGE_MAX_LEN,
        ORDER_ID_MAX_LEN,
        SOURCE_MAX_LEN,
        Incident,
    )

    cols = Incident.__table__.c
    assert (EVENT_ID_MAX_LEN, SOURCE_MAX_LEN, ORDER_ID_MAX_LEN) == (64, 255, 255)
    assert MESSAGE_MAX_LEN == 2000
    assert cols.event_id.type.length == EVENT_ID_MAX_LEN
    assert cols.source.type.length == SOURCE_MAX_LEN
    assert cols.order_id.type.length == ORDER_ID_MAX_LEN


def test_raw_payload_is_jsonb_on_postgres_json_elsewhere():
    from app.models import Incident
    from sqlalchemy.dialects import postgresql, sqlite

    col_type = Incident.__table__.c.raw_payload.type
    assert col_type.compile(dialect=postgresql.dialect()) == "JSONB"
    assert col_type.compile(dialect=sqlite.dialect()) == "JSON"


def test_module_level_app_database_is_unusable_in_tests():
    """Code that bypasses the per-test engine (app.main.app) must fail loudly."""
    from app.main import app

    with pytest.raises(RuntimeError, match="per-test"):
        app.state.session_factory()
    with pytest.raises(RuntimeError, match="per-test"):
        with TestClient(app):
            pass


def test_enum_values_match_prd():
    from app.models.enums import (
        Category,
        IncidentState,
        OrderStatus,
        Priority,
        Sentiment,
        TriageSource,
    )

    assert [s.value for s in IncidentState] == [
        "received",
        "triaged",
        "needs_review",
        "acknowledged",
        "resolved",
    ]
    assert [p.value for p in Priority] == ["low", "medium", "high", "critical"]
    assert {c.value for c in Category} == {
        "delivery_delay",
        "payment_issue",
        "product_issue",
        "cancellation",
        "other",
    }
    assert {s.value for s in Sentiment} == {"negative", "neutral", "positive"}
    assert {t.value for t in TriageSource} == {"llm", "fallback"}
    assert {o.value for o in OrderStatus} == {
        "pending",
        "processing",
        "shipped",
        "delayed",
        "delivered",
        "cancelled",
        "failed",
    }
    # StrEnum members compare equal to their raw string, so columns can stay varchar.
    assert IncidentState.RECEIVED == "received"
