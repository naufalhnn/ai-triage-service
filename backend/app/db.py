"""Database plumbing: engine/session factories, declarative Base, get_db.

There is no module-level engine. ``create_app`` builds one engine and one
session factory and stores them on ``app.state``; requests and background work
both use ``app.state.session_factory``, so tests that pass their own engine to
``create_app(engine=...)`` cover every path.

Session lifecycle rules (the LLM call can take 30-60 s):

- Request handlers take ``DbSession``. Its scope is ``"function"``, so the
  session is closed when the handler returns, *before* the response is sent and
  before background tasks run. Never pass the request session to a background
  task.
- Background work (triage) receives the session factory and an incident id. It
  opens a short session to load what it needs, closes it, calls the LLM with no
  session open, then opens a new short session to write the result. A
  connection is never held across the LLM call.
"""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import DateTime, Engine, create_engine
from sqlalchemy.engine import Dialect, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """timestamptz that always round-trips as an aware UTC datetime.

    Postgres keeps the offset natively; SQLite drops it, so values are
    normalised to UTC on write and tagged as UTC on read. Naive datetimes are
    rejected because their meaning (server local time? UTC?) is ambiguous.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"datetime must be timezone-aware, got naive {value!r}")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def make_engine(
    url: str,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_timeout: float | None = None,
    hide_parameters: bool = False,
) -> Engine:
    """Create an engine.

    SQLite gets the settings needed under FastAPI and ignores the pool
    arguments; other backends (Postgres) get the given pool sizing.
    """
    parsed = make_url(url)
    # hide_parameters: keep bound values (customer messages) out of error text/logs.
    kwargs: dict[str, Any] = {"pool_pre_ping": True, "hide_parameters": hide_parameters}
    if parsed.get_backend_name() == "sqlite":
        # Sync endpoints and background tasks run in a threadpool.
        kwargs["connect_args"] = {"check_same_thread": False}
        if parsed.database in (None, "", ":memory:"):
            # One shared connection, otherwise every connection sees its own empty DB.
            kwargs["poolclass"] = StaticPool
    else:
        if pool_size is not None:
            kwargs["pool_size"] = pool_size
        if max_overflow is not None:
            kwargs["max_overflow"] = max_overflow
        if pool_timeout is not None:
            kwargs["pool_timeout"] = pool_timeout
    return create_engine(url, **kwargs)


def make_session_factory(bind: Engine) -> sessionmaker[Session]:
    """Session factory shared by requests (via ``get_db``) and background work."""
    return sessionmaker(bind=bind, autoflush=False, expire_on_commit=False)


def init_db(bind: Engine) -> None:
    """Create all tables (PRD section 6: create_all on startup, no Alembic yet)."""
    import app.models  # noqa: F401  (registers models on Base.metadata)

    Base.metadata.create_all(bind)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request from ``app.state.session_factory``."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


# scope="function": close the session when the handler returns, before the
# response is sent and before background tasks (LLM triage) start.
DbSession = Annotated[Session, Depends(get_db, scope="function")]


_PG_UNIQUE_VIOLATION = "23505"
_SQLITE_UNIQUE_ERRORS = {"SQLITE_CONSTRAINT_UNIQUE", "SQLITE_CONSTRAINT_PRIMARYKEY"}


def is_unique_violation(exc: IntegrityError) -> bool:
    """True if ``exc`` is a unique/primary-key violation (Postgres or SQLite).

    Use it to detect a duplicate ``event_id`` insert racing another request.
    The caller must ``session.rollback()`` before re-selecting the existing row.
    """
    orig = exc.orig
    if getattr(orig, "sqlstate", None) == _PG_UNIQUE_VIOLATION:  # psycopg 3
        return True
    if isinstance(orig, sqlite3.IntegrityError):
        if getattr(orig, "sqlite_errorname", None) in _SQLITE_UNIQUE_ERRORS:
            return True
        return str(orig).startswith("UNIQUE constraint failed")
    return False
