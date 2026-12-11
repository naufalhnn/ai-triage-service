"""LLM access through WFLabs Router (PRD section 5 F3; contract confirmed in section 9).

OpenAI-compatible ``POST {LLM_BASE_URL}/chat/completions`` with
``Authorization: Bearer <LLM_API_KEY>``, always ``temperature: 0``,
``max_tokens: LLM_MAX_TOKENS`` and ``response_format: {"type": "json_object"}``.
The rest of the code only calls ``LLMClient.complete(messages)`` and handles
``LLMError``; provider details stay here.

Every failure maps to an ``LLMError`` subclass, which the triage orchestrator
turns into the rule-based fallback:

- ``LLMDisabled``    LLM_ENABLED=false or no API key (raised before any network I/O)
- ``LLMTimeout``     httpx timeout or per-attempt deadline (retried)
- ``LLMUnavailable`` connection error, HTTP 5xx or 429     (retried)
- ``LLMCircuitOpen`` an LLMUnavailable raised without network I/O while the
                     circuit breaker is open               (not retried)
- ``LLMAuthError``   HTTP 401/403, i.e. key misconfigured  (not retried)
- ``LLMBadResponse`` other 4xx, non-JSON or unusable body, body over
                     MAX_RESPONSE_BYTES, empty content, output cut by
                     length                                 (not retried)
- ``LLMClientClosed`` ``close()`` was called (app shutdown), before or during
                     the request                            (not retried, no
                     breaker effect; the orchestrator stores nothing)

Error messages and logs never contain the API key, the prompt, the response
body or the generated content.
"""

import email.utils
import json
import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import Settings
from app.services.log_context import current_incident_id, log_fields

logger = logging.getLogger(__name__)

BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 4.0
MAX_RETRY_AFTER_SECONDS = 5.0
# Connecting should be fast even when generation is slow.
CONNECT_TIMEOUT_SECONDS = 10.0
# A valid completion is a few KB; anything far larger is not a triage answer.
MAX_RESPONSE_BYTES = 256 * 1024


class LLMError(Exception):
    """Base for every LLM failure. ``status_code`` is set for HTTP errors."""

    retryable = False

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after: float | None = None  # from a 429/5xx Retry-After header


class LLMDisabled(LLMError):
    pass


class LLMTimeout(LLMError):
    retryable = True


class LLMUnavailable(LLMError):
    retryable = True


class LLMCircuitOpen(LLMUnavailable):
    """Raised without any network I/O while the circuit breaker is open."""

    retryable = False  # retrying inside the same call would only fail fast again


class LLMAuthError(LLMError):
    pass


class LLMBadResponse(LLMError):
    pass


class LLMClientClosed(LLMError):
    """The client was closed (app shutdown); not a provider failure."""


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    usage: dict[str, Any] | None
    latency_ms: int  # duration of the successful HTTP attempt
    attempts: int  # 1 + number of retries used


class CircuitBreaker:
    """Consecutive-failure breaker shared by all triage threads.

    closed    -> every call goes through; ``threshold`` consecutive retryable
                 attempt failures (timeout, 5xx, 429, connection) open it.
    open      -> calls raise ``LLMCircuitOpen`` at once, for ``cooldown`` seconds.
    half-open -> after the cooldown exactly one caller sends a probe; others
                 still fail fast. Probe success closes, retryable failure reopens.

    Any answer from the provider that is not a retryable failure (success, 4xx,
    malformed body) proves it is reachable and closes the circuit.
    """

    def __init__(self, threshold: int, cooldown: float, clock: Callable[[], float]) -> None:
        self._threshold = max(1, threshold)
        self._cooldown = cooldown
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._state = "closed"
        self._opened_at = 0.0
        self._probe_in_flight = False

    @property
    def state(self) -> str:
        return self._state

    def acquire(self) -> bool:
        """Permission for one attempt; True if it is the half-open probe."""
        with self._lock:
            if self._state == "closed":
                return False
            if self._state == "open":
                remaining = self._cooldown - (self._clock() - self._opened_at)
                if remaining > 0:
                    raise LLMCircuitOpen(f"LLM circuit open (retry in {remaining:.0f}s)")
                self._set_state("half-open")
            if self._probe_in_flight:
                raise LLMCircuitOpen("LLM circuit open (probe in flight)")
            self._probe_in_flight = True
            return True

    def record_failure(self, probe: bool) -> bool:
        """Count a retryable failure; True if the circuit is (now) open."""
        with self._lock:
            if probe:
                self._probe_in_flight = False
            self._failures += 1
            if probe or (self._state == "closed" and self._failures >= self._threshold):
                self._opened_at = self._clock()
                self._set_state("open")
            return self._state == "open"

    def record_success(self, probe: bool) -> None:
        with self._lock:
            if probe:
                self._probe_in_flight = False
            self._failures = 0
            if self._state != "closed":
                self._set_state("closed")

    def release(self, probe: bool) -> None:
        """Attempt ended without a verdict (unexpected error): let another probe run."""
        if probe:
            with self._lock:
                self._probe_in_flight = False

    def _set_state(self, state: str) -> None:  # lock held
        self._state = state
        level = logging.WARNING if state == "open" else logging.INFO
        verb = {"open": "opened", "half-open": "half-open", "closed": "closed"}[state]
        logger.log(
            level,
            "llm circuit %s consecutive_failures=%d cooldown_s=%g",
            verb,
            self._failures,
            self._cooldown,
            extra={"llm_circuit": state},
        )


class LLMClient:
    """Synchronous client; runs on the triage worker threads.

    ``transport`` lets tests inject ``httpx.MockTransport``; ``sleep`` and
    ``clock`` let them skip real backoff waits and drive deadlines/cooldowns.
    One ``httpx.Client`` (connection pool, thread-safe) is created lazily and
    shared by all calls until ``close()`` (app shutdown). After ``close()``
    every call raises ``LLMClientClosed`` without network I/O, and a request
    that was in flight when the pool closed raises it too.

    Each attempt has a wall-clock deadline of ``LLM_TIMEOUT_SECONDS`` from its
    start: the body is streamed and the deadline checked after the headers and
    after every chunk, so a server dripping bytes cannot hold a worker. httpx's
    own per-phase timeouts still bound connect (10 s) and each single read, so
    the worst case per attempt is about connect + LLM_TIMEOUT_SECONDS.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self.model = settings.llm_model
        self.breaker = CircuitBreaker(
            settings.llm_breaker_threshold, settings.llm_breaker_cooldown_seconds, clock
        )
        self._http: httpx.Client | None = None
        self._http_lock = threading.Lock()
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def _client(self, api_key: str) -> httpx.Client:
        with self._http_lock:
            if self._closed:
                raise LLMClientClosed("LLM client closed (shutting down)")
            if self._http is None:
                self._http = httpx.Client(
                    base_url=self._settings.llm_base_url.rstrip("/") + "/",
                    headers={"Authorization": f"Bearer {api_key}"},
                    transport=self._transport,
                    follow_redirects=False,
                )
            return self._http

    def close(self) -> None:
        """Close the shared connection pool for good (idempotent)."""
        with self._http_lock:
            self._closed = True
            http, self._http = self._http, None
        if http is not None:
            http.close()

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        """Send chat ``messages`` and return the assistant's JSON text."""
        settings = self._settings
        api_key = (settings.llm_api_key or "").strip()
        if not settings.llm_enabled:
            raise LLMDisabled("LLM disabled (LLM_ENABLED=false)")
        if not api_key:
            raise LLMDisabled("LLM_API_KEY is not set")

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": settings.llm_max_tokens,
            "response_format": {"type": "json_object"},
        }
        max_attempts = 1 + max(0, settings.llm_max_retries)
        http = self._client(api_key)

        for attempt in range(1, max_attempts + 1):
            if self._closed:
                raise LLMClientClosed("LLM client closed (shutting down)")
            try:
                probe = self.breaker.acquire()
            except LLMCircuitOpen:
                self._log(attempt, 0, "circuit_open")
                raise
            started = self._clock()
            try:
                result = self._attempt(http, payload, started)
            except Exception as exc:
                if self._closed:  # pool closed under the request: shutdown, not an outage
                    self.breaker.release(probe)
                    self._log(attempt, _ms_since(started, self._clock), "client_closed")
                    raise LLMClientClosed("LLM client closed during the request") from None
                if not isinstance(exc, LLMError):
                    self.breaker.release(probe)
                    raise
                latency_ms = _ms_since(started, self._clock)
                self._log(attempt, latency_ms, _outcome(exc))
                if exc.retryable:
                    circuit_open = self.breaker.record_failure(probe)
                else:
                    self.breaker.record_success(probe)  # provider answered
                    circuit_open = False
                if not exc.retryable or attempt == max_attempts or circuit_open:
                    raise
                self._sleep(self._delay(attempt, exc.retry_after))
                continue
            except BaseException:
                self.breaker.release(probe)
                raise
            self.breaker.record_success(probe)
            latency_ms = _ms_since(started, self._clock)
            self._log(attempt, latency_ms, "ok")
            return LLMResponse(
                content=result[0],
                model=result[1],
                usage=result[2],
                latency_ms=latency_ms,
                attempts=attempt,
            )
        raise AssertionError("unreachable")  # pragma: no cover

    def _timeout_error(self, detail: str) -> LLMTimeout:
        return LLMTimeout(
            f"LLM request timed out after {self._settings.llm_timeout_seconds:g}s ({detail})"
        )

    def _attempt(
        self, http: httpx.Client, payload: dict[str, Any], started: float
    ) -> tuple[str, str, dict[str, Any] | None]:
        timeout_s = self._settings.llm_timeout_seconds
        deadline = started + timeout_s
        timeout = httpx.Timeout(timeout_s, connect=min(CONNECT_TIMEOUT_SECONDS, timeout_s))
        try:
            with http.stream("POST", "chat/completions", json=payload, timeout=timeout) as response:
                self._check_status(response)
                body = self._read_body(response, deadline)
                code = response.status_code
        except httpx.TimeoutException as exc:
            raise self._timeout_error(type(exc).__name__) from None
        except httpx.RequestError as exc:
            raise LLMUnavailable(f"LLM connection failed ({type(exc).__name__})") from None
        return self._parse(code, body)

    def _check_status(self, response: httpx.Response) -> None:
        code = response.status_code
        error: LLMError | None = None
        if code == 429 or code >= 500:
            error = LLMUnavailable(f"LLM HTTP {code}", status_code=code)
            error.retry_after = _retry_after_seconds(response)
        elif code in (401, 403):
            error = LLMAuthError(f"LLM HTTP {code}: check LLM_API_KEY", status_code=code)
        elif not 200 <= code < 300:
            error = LLMBadResponse(f"LLM HTTP {code}", status_code=code)
        if error is not None:
            raise error

    def _read_body(self, response: httpx.Response, deadline: float) -> bytes:
        code = response.status_code
        too_large = LLMBadResponse(
            f"LLM response too large (> {MAX_RESPONSE_BYTES} bytes)", status_code=code
        )
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise too_large
        if self._clock() > deadline:
            raise self._timeout_error("deadline")
        body = bytearray()
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > MAX_RESPONSE_BYTES:
                raise too_large
            if self._clock() > deadline:
                raise self._timeout_error("deadline")
        return bytes(body)

    def _parse(self, code: int, body: bytes) -> tuple[str, str, dict[str, Any] | None]:
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise LLMBadResponse("LLM response body is not JSON", status_code=code) from None
        if not isinstance(data, dict):
            raise LLMBadResponse("LLM response is not a JSON object", status_code=code)

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMBadResponse("LLM response has no choices", status_code=code)
        choice = choices[0]
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if choice.get("finish_reason") == "length":
            raise LLMBadResponse("LLM output truncated (finish_reason=length)", status_code=code)
        if not isinstance(content, str) or not content.strip():
            raise LLMBadResponse("LLM response content is empty", status_code=code)

        model = data.get("model")
        usage = data.get("usage")
        return (
            content,
            model if isinstance(model, str) and model else self.model,
            usage if isinstance(usage, dict) else None,
        )

    def _delay(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, MAX_RETRY_AFTER_SECONDS)
        return min(BACKOFF_BASE_SECONDS * 2 ** (attempt - 1), BACKOFF_MAX_SECONDS)

    def _log(self, attempt: int, latency_ms: int, outcome: str) -> None:
        level = logging.INFO if outcome == "ok" else logging.WARNING
        logger.log(
            level,
            "llm call incident_id=%s model=%s attempt=%d outcome=%s latency_ms=%d",
            current_incident_id(),
            self.model,
            attempt,
            outcome,
            latency_ms,
            extra={
                **log_fields(),
                "llm_model": self.model,
                "llm_attempt": attempt,
                "llm_outcome": outcome,
                "llm_latency_ms": latency_ms,
            },
        )


def _ms_since(started: float, clock: Callable[[], float]) -> int:
    return max(0, int((clock() - started) * 1000))


def _outcome(exc: LLMError) -> str:
    if exc.status_code is not None and not 200 <= exc.status_code < 300:
        return f"http_{exc.status_code}"
    return {
        LLMTimeout: "timeout",
        LLMUnavailable: "connection_error",
        LLMCircuitOpen: "circuit_open",
        LLMBadResponse: "bad_response",
        LLMClientClosed: "client_closed",
    }.get(type(exc), type(exc).__name__)


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Seconds from a numeric ``Retry-After`` header; None if absent/unusable.

    HTTP-date values are accepted only if they lie in the future.
    """
    value = response.headers.get("retry-after")
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if not math.isfinite(seconds) or seconds <= 0:  # NaN/inf or not in the future
        return None
    return seconds
