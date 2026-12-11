import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from app import db
from app.api import incidents, stats, webhooks
from app.config import get_settings
from app.services import triage_runner
from app.services.llm_client import LLMClient
from app.services.triage_runner import TriageRunner

__all__ = ["app", "configure_logging", "create_app"]

LOG_FORMAT = "%(asctime)s level=%(levelname)s logger=%(name)s %(message)s"


def configure_logging(level: str = "INFO") -> None:
    """Send ``app.*`` logs to stderr at ``level`` (uvicorn only configures its own loggers).

    Idempotent: one handler, however many apps are created.
    """
    app_logger = logging.getLogger("app")
    app_logger.setLevel(level.upper())
    if not any(getattr(h, "_triage_handler", False) for h in app_logger.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        handler._triage_handler = True  # type: ignore[attr-defined]
        app_logger.addHandler(handler)


def create_app(
    engine: Engine | None = None,
    *,
    llm_client: LLMClient | None = None,
    triage_workers: int | None = None,
) -> FastAPI:
    """Build the app. Pass ``engine`` to run against another database (tests).

    ``llm_client`` overrides the client built from Settings (tests inject one on
    an httpx.MockTransport). ``triage_workers`` overrides ``TRIAGE_WORKERS``;
    0 runs triage inline after the response (tests).

    ``app.state.engine`` and ``app.state.session_factory`` are the single source
    of database access: ``db.get_db`` (requests) and background triage both use
    the session factory. An engine created here is disposed on shutdown; a
    passed-in engine belongs to the caller.
    """
    settings = get_settings()
    configure_logging(settings.log_level)
    owns_engine = engine is None
    if engine is None:
        engine = db.make_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            hide_parameters=not settings.is_local,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db.init_db(app.state.engine)
        # Re-queue incidents a previous process accepted but never triaged, now
        # and every TRIAGE_SWEEP_INTERVAL_SECONDS.
        stale_after = triage_runner.stale_received_after(settings)
        runner = app.state.triage_runner
        runner.resubmit_stale(stale_after)
        runner.start_sweeper(settings.triage_sweep_interval_seconds, stale_after)
        yield
        # Order matters: stop triage (bounded wait) before closing the LLM client
        # and engine it uses; a triage still running then stores nothing.
        runner.shutdown(wait=False, timeout=triage_runner.SHUTDOWN_WAIT_SECONDS)
        close_llm = getattr(app.state.llm_client, "close", None)
        if callable(close_llm):
            close_llm()
        if owns_engine:
            app.state.engine.dispose()

    app = FastAPI(title="AI Triage Service", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = db.make_session_factory(engine)
    app.state.llm_client = llm_client if llm_client is not None else LLMClient(settings)
    app.state.triage_runner = TriageRunner(
        app.state.session_factory,
        app.state.llm_client,
        workers=settings.triage_workers if triage_workers is None else triage_workers,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(webhooks.router)
    app.include_router(incidents.router)
    app.include_router(stats.router)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
