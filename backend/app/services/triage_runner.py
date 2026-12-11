"""Runs triage off the request path on a dedicated, bounded thread pool.

Triage can hold a thread for the whole LLM budget (see ``stale_received_after``).
Running it in FastAPI/AnyIO's shared threadpool (BackgroundTasks) would starve
sync request handlers, so the webhook only *submits* here; at most ``workers``
triages run at once and the rest queue.

The queue lives in memory. On shutdown, work still queued is cancelled (the
count is logged) and running triages get up to SHUTDOWN_WAIT_SECONDS to finish
before the app closes the LLM client and the engine; a running triage that
ends in the fallback while stopping stores nothing. Those rows stay
``received``. A stale sweep re-queues ``received`` rows older than
``stale_received_after`` at startup and every ``TRIAGE_SWEEP_INTERVAL_SECONDS``
(an acknowledged retriage is not covered, see ``triage``).

The runner tracks which incident ids are queued or running in this process:
the sweep never re-queues those, and submitting an id that is already queued
(not yet started) is a no-op. An id that is *running* can be queued again
(a retriage requested mid-triage must see the reset state).

Multi-replica: each process sweeps independently, so two replicas may both
re-queue the same stale row (harmless duplicate LLM call). A DB lease would be
needed to prevent that; out of scope for a single backend container.

``workers=0`` runs triage inline in the caller's thread (tests: deterministic,
and safe with the single shared in-memory SQLite connection).
"""

import logging
import threading
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from datetime import timedelta

from sqlalchemy import select

from app.config import Settings
from app.db import utcnow
from app.models import Incident
from app.models.enums import IncidentState
from app.services import triage
from app.services.llm_client import CONNECT_TIMEOUT_SECONDS, MAX_RETRY_AFTER_SECONDS
from app.services.triage import CompletesChat, SessionFactory

logger = logging.getLogger(__name__)

# How long app shutdown waits for running triages before closing the LLM client
# and the engine. Below Docker's default 10 s stop grace period.
SHUTDOWN_WAIT_SECONDS = 8.0


def stale_received_after(settings: Settings) -> timedelta:
    """Age after which a ``received`` incident is considered lost (2x the LLM budget).

    Per attempt: connect (httpx, capped at 10 s) + the LLM_TIMEOUT_SECONDS
    wall-clock deadline; plus the longest wait between retries.
    """
    retries = max(0, settings.llm_max_retries)
    timeout = settings.llm_timeout_seconds
    per_attempt = timeout + min(CONNECT_TIMEOUT_SECONDS, timeout)
    budget = per_attempt * (1 + retries) + retries * MAX_RETRY_AFTER_SECONDS
    return timedelta(seconds=2 * budget)


class TriageRunner:
    def __init__(
        self, session_factory: SessionFactory, llm_client: CompletesChat | None, workers: int
    ) -> None:
        self.session_factory = session_factory
        self.llm_client = llm_client
        self.workers = max(0, workers)
        self._executor = (
            ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="triage")
            if self.workers
            else None
        )
        self._lock = threading.Lock()
        self._queued: dict[int, Future[None]] = {}
        self._running: Counter[int] = Counter()
        self._futures: set[Future[None]] = set()
        self._stop = threading.Event()
        # Set by shutdown(wait=False): fallbacks are no longer stored.
        self._stopping = threading.Event()
        self._sweeper: threading.Thread | None = None

    def _run(self, incident_id: int) -> None:
        with self._lock:
            self._queued.pop(incident_id, None)
            self._running[incident_id] += 1
        try:
            # Looked up at call time so tests can monkeypatch triage.run_triage.
            triage.run_triage(
                self.session_factory, incident_id, self.llm_client, stopping=self.stopping
            )
        finally:
            with self._lock:
                self._running[incident_id] -= 1
                if self._running[incident_id] <= 0:
                    del self._running[incident_id]

    def submit(self, incident_id: int) -> Future[None]:
        """Queue triage for ``incident_id``; returns immediately (unless inline).

        Already queued here and not started: returns the queued future.
        """
        if self._executor is None:
            future: Future[None] = Future()
            self._run(incident_id)
            future.set_result(None)
            return future
        with self._lock:
            queued = self._queued.get(incident_id)
            if queued is not None:
                return queued
            future = self._executor.submit(self._run, incident_id)
            if not future.done():
                self._queued[incident_id] = future
                self._futures.add(future)
        future.add_done_callback(self._forget)
        return future

    def _forget(self, future: Future[None]) -> None:
        with self._lock:
            self._futures.discard(future)

    def stopping(self) -> bool:
        """True once shutdown(wait=False) began: triage must not store fallbacks."""
        return self._stopping.is_set()

    def in_flight(self) -> set[int]:
        """Incident ids queued or running in this process."""
        with self._lock:
            return set(self._queued) | set(self._running)

    def resubmit_stale(self, older_than: timedelta) -> list[int]:
        """Re-queue incidents still ``received`` after ``older_than`` (lost on restart).

        Ids already queued or running in this process are skipped.
        """
        cutoff = utcnow() - older_than
        with self.session_factory() as session:
            ids = list(
                session.scalars(
                    select(Incident.id)
                    .where(
                        Incident.state == IncidentState.RECEIVED.value,
                        Incident.created_at < cutoff,
                    )
                    .order_by(Incident.id)
                )
            )
        busy = self.in_flight()
        ids = [incident_id for incident_id in ids if incident_id not in busy]
        for incident_id in ids:
            self.submit(incident_id)
        if ids:
            logger.info(
                "triage: re-queued %d stale received incidents",
                len(ids),
                extra={"requeued": len(ids)},
            )
        return ids

    def start_sweeper(self, interval: float, older_than: timedelta) -> None:
        """Run ``resubmit_stale(older_than)`` every ``interval`` seconds until shutdown."""
        if interval <= 0 or self._sweeper is not None:
            return

        def loop() -> None:
            while not self._stop.wait(interval):
                try:
                    self.resubmit_stale(older_than)
                except Exception:  # keep sweeping; the DB may be back next time
                    logger.exception("triage: stale sweep failed")

        self._sweeper = threading.Thread(target=loop, name="triage-sweeper", daemon=True)
        self._sweeper.start()

    @property
    def sweeper_alive(self) -> bool:
        return self._sweeper is not None and self._sweeper.is_alive()

    def shutdown(self, wait: bool = False, timeout: float = SHUTDOWN_WAIT_SECONDS) -> None:
        """Stop the sweeper and the pool.

        ``wait=False`` (app shutdown): mark the runner as stopping, cancel queued
        triages, then wait at most ``timeout`` seconds for the running ones, so
        the caller can close the LLM client and the engine afterwards. A
        running triage that ends in the fallback stores nothing (its row stays
        ``received`` for the next process's sweep); an LLM result is stored.
        ``wait=True`` runs everything already queued to completion (tests).
        """
        if not wait:
            self._stopping.set()
        self._stop.set()
        if self._sweeper is not None:
            self._sweeper.join(timeout=5)
        if self._executor is None:
            return
        with self._lock:
            queued = list(self._queued.items())
        self._executor.shutdown(wait=wait, cancel_futures=not wait)
        cancelled = sorted(incident_id for incident_id, f in queued if f.cancelled())
        if cancelled:
            with self._lock:
                for incident_id in cancelled:
                    self._queued.pop(incident_id, None)
            logger.warning(
                "triage: shutdown cancelled %d queued triages incident_ids=%s; "
                "they stay received until the next stale sweep",
                len(cancelled),
                cancelled,
                extra={"cancelled": len(cancelled)},
            )
        if wait:
            return
        with self._lock:
            running = [f for f in self._futures if not f.done()]
        _, still_running = wait_for(running, timeout)
        if still_running:
            logger.warning(
                "triage: shutdown stopped waiting after %gs with %d triages still running; "
                "their results are dropped unless they finish first",
                timeout,
                len(still_running),
                extra={"still_running": len(still_running)},
            )
