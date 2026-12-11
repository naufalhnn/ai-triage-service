"""LLM client (PRD section 5 F3, contract in section 9) against httpx.MockTransport."""

import json
import logging

import httpx
import pytest

API_KEY = "sk-test-SECRET-key-123"
BASE_URL = "https://llm.example.test/v1"
MODEL = "wf/test-model"
MESSAGES = [
    {"role": "system", "content": "Reply with JSON. category: delivery_delay|other"},
    {"role": "user", "content": "PROMPT-SENTINEL pesanan terlambat"},
]


def _settings(**overrides):
    from app.config import Settings

    values = {
        "llm_enabled": True,
        "llm_api_key": API_KEY,
        "llm_base_url": BASE_URL,
        "llm_model": MODEL,
        "llm_timeout_seconds": 7.5,
        "llm_max_retries": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _completion(content='{"category": "other"}', finish_reason="stop", **extra):
    body = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
    }
    body.update(extra)
    return body


class Recorder:
    """MockTransport handler replaying a script of responses/exceptions."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(request)
        return step


def _client(recorder, sleeps=None, **settings):
    from app.services.llm_client import LLMClient

    sleeps = [] if sleeps is None else sleeps
    return LLMClient(
        _settings(**settings), transport=httpx.MockTransport(recorder), sleep=sleeps.append
    )


def ok(**kw):
    return httpx.Response(200, json=_completion(**kw))


def timeout_exc():
    return httpx.ReadTimeout("timed out")


# success


def test_success_returns_content_model_usage_latency():
    rec = Recorder(ok())

    result = _client(rec).complete(MESSAGES)

    assert result.content == '{"category": "other"}'
    assert result.model == MODEL
    assert result.usage == {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52}
    assert isinstance(result.latency_ms, int) and result.latency_ms >= 0
    assert result.attempts == 1


def test_request_matches_wflabs_contract():
    rec = Recorder(ok())

    _client(rec).complete(MESSAGES)

    [req] = rec.requests
    assert req.method == "POST"
    assert str(req.url) == f"{BASE_URL}/chat/completions"
    assert req.headers["authorization"] == f"Bearer {API_KEY}"
    assert req.headers["content-type"] == "application/json"
    body = json.loads(req.content)
    assert body == {
        "model": MODEL,
        "messages": MESSAGES,
        "temperature": 0,
        "max_tokens": 600,
        "response_format": {"type": "json_object"},
    }


def test_max_tokens_comes_from_settings():
    rec = Recorder(ok())

    _client(rec, llm_max_tokens=321).complete(MESSAGES)

    assert json.loads(rec.requests[0].content)["max_tokens"] == 321


def test_base_url_trailing_slash_is_tolerated():
    rec = Recorder(ok())

    _client(rec, llm_base_url=BASE_URL + "/").complete(MESSAGES)

    assert str(rec.requests[0].url) == f"{BASE_URL}/chat/completions"


def test_configured_timeout_is_applied_to_the_request():
    rec = Recorder(ok())

    _client(rec, llm_timeout_seconds=12.5).complete(MESSAGES)

    timeouts = rec.requests[0].extensions["timeout"]
    assert timeouts["read"] == 12.5
    assert timeouts["connect"] <= 12.5


def test_missing_usage_and_model_fall_back_gracefully():
    body = _completion()
    del body["usage"], body["model"]
    rec = Recorder(httpx.Response(200, json=body))

    result = _client(rec).complete(MESSAGES)

    assert result.usage is None
    assert result.model == MODEL


# timeout


def test_timeout_is_retried_then_raises_llm_timeout():
    from app.services.llm_client import LLMTimeout

    rec = Recorder(timeout_exc())
    sleeps = []

    with pytest.raises(LLMTimeout):
        _client(rec, sleeps, llm_max_retries=2).complete(MESSAGES)

    assert len(rec.requests) == 3
    assert len(sleeps) == 2
    assert all(0 < s <= 5 for s in sleeps)


def test_timeout_then_success_returns_result_on_retry():
    rec = Recorder(timeout_exc(), ok())

    result = _client(rec).complete(MESSAGES)

    assert result.attempts == 2
    assert len(rec.requests) == 2


def test_zero_retries_means_a_single_attempt():
    from app.services.llm_client import LLMTimeout

    rec = Recorder(timeout_exc())
    sleeps = []

    with pytest.raises(LLMTimeout):
        _client(rec, sleeps, llm_max_retries=0).complete(MESSAGES)

    assert len(rec.requests) == 1
    assert sleeps == []


# 5xx / connection


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_5xx_is_retried_then_raises_llm_unavailable(status):
    from app.services.llm_client import LLMUnavailable

    rec = Recorder(httpx.Response(status, text="upstream down"))

    with pytest.raises(LLMUnavailable) as exc:
        _client(rec).complete(MESSAGES)

    assert len(rec.requests) == 2
    assert exc.value.status_code == status


def test_500_then_200_succeeds_on_retry():
    rec = Recorder(httpx.Response(500), ok(content='{"ok": true}'))

    result = _client(rec).complete(MESSAGES)

    assert result.content == '{"ok": true}'
    assert result.attempts == 2


def test_connection_error_is_retried_then_raises_llm_unavailable():
    from app.services.llm_client import LLMUnavailable

    rec = Recorder(httpx.ConnectError("connection refused"))

    with pytest.raises(LLMUnavailable):
        _client(rec).complete(MESSAGES)

    assert len(rec.requests) == 2


def test_backoff_grows_between_attempts():
    from app.services.llm_client import LLMUnavailable

    rec = Recorder(httpx.Response(503))
    sleeps = []

    with pytest.raises(LLMUnavailable):
        _client(rec, sleeps, llm_max_retries=3).complete(MESSAGES)

    assert sleeps == sorted(sleeps)
    assert sleeps[0] < sleeps[-1]


# 429


def test_429_is_retried_honouring_retry_after():
    rec = Recorder(httpx.Response(429, headers={"Retry-After": "2"}), ok())
    sleeps = []

    result = _client(rec, sleeps).complete(MESSAGES)

    assert result.attempts == 2
    assert sleeps == [2.0]


def test_429_retry_after_is_capped():
    from app.services.llm_client import MAX_RETRY_AFTER_SECONDS

    rec = Recorder(httpx.Response(429, headers={"Retry-After": "120"}), ok())
    sleeps = []

    _client(rec, sleeps).complete(MESSAGES)

    # The server asked for 120 s; the worker thread waits at most 5 s.
    assert sleeps == [MAX_RETRY_AFTER_SECONDS]
    assert sleeps[0] <= 5.0


@pytest.mark.parametrize("value", ["soon", "-3", "Wed, 21 Oct 2015 07:28:00 GMT"])
def test_429_with_unusable_retry_after_uses_backoff(value):
    rec = Recorder(httpx.Response(429, headers={"Retry-After": value}), ok())
    sleeps = []

    _client(rec, sleeps).complete(MESSAGES)

    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 5


def test_429_exhausted_raises_llm_unavailable():
    from app.services.llm_client import LLMUnavailable

    rec = Recorder(httpx.Response(429))

    with pytest.raises(LLMUnavailable) as exc:
        _client(rec).complete(MESSAGES)

    assert exc.value.status_code == 429


# malformed / unusable body (never retried)

BAD_BODIES = {
    "not json": httpx.Response(200, text="<html>gateway</html>"),
    "json array": httpx.Response(200, json=[1, 2]),
    "missing choices": httpx.Response(200, json={"error": {"message": "x"}}),
    "empty choices": httpx.Response(200, json=_completion() | {"choices": []}),
    "choice not object": httpx.Response(200, json=_completion() | {"choices": ["x"]}),
    "missing message": httpx.Response(
        200, json=_completion() | {"choices": [{"finish_reason": "stop"}]}
    ),
    "null content": httpx.Response(200, json=_completion(content=None)),
    "empty content": httpx.Response(200, json=_completion(content="")),
    "whitespace content": httpx.Response(200, json=_completion(content="   \n")),
    "non-string content": httpx.Response(200, json=_completion(content={"a": 1})),
    "truncated by length": httpx.Response(200, json=_completion(finish_reason="length")),
}


@pytest.mark.parametrize("response", BAD_BODIES.values(), ids=BAD_BODIES.keys())
def test_malformed_body_raises_llm_bad_response_without_retry(response):
    from app.services.llm_client import LLMBadResponse

    rec = Recorder(response)
    sleeps = []

    with pytest.raises(LLMBadResponse):
        _client(rec, sleeps).complete(MESSAGES)

    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.parametrize("status", [400, 404, 422])
def test_other_4xx_raise_llm_bad_response_without_retry(status):
    from app.services.llm_client import LLMBadResponse

    rec = Recorder(httpx.Response(status, json={"error": {"message": "bad request"}}))

    with pytest.raises(LLMBadResponse) as exc:
        _client(rec).complete(MESSAGES)

    assert len(rec.requests) == 1
    assert exc.value.status_code == status


@pytest.mark.parametrize("status", [401, 403])
def test_auth_errors_raise_llm_auth_error_without_retry(status):
    from app.services.llm_client import LLMAuthError

    rec = Recorder(httpx.Response(status, json={"error": {"message": "invalid key"}}))

    with pytest.raises(LLMAuthError) as exc:
        _client(rec).complete(MESSAGES)

    assert len(rec.requests) == 1
    assert exc.value.status_code == status


# disabled


@pytest.mark.parametrize(
    "settings",
    [
        {"llm_enabled": False},
        {"llm_api_key": None},
        {"llm_api_key": ""},
        {"llm_api_key": "   "},
    ],
    ids=["disabled", "key-none", "key-empty", "key-blank"],
)
def test_disabled_or_missing_key_raises_before_any_network_call(settings):
    from app.services.llm_client import LLMDisabled

    def must_not_be_called(request):
        raise AssertionError("network call made while LLM disabled")

    with pytest.raises(LLMDisabled):
        _client(must_not_be_called, **settings).complete(MESSAGES)


# hierarchy, secrets, logging


ALL_FAILURES = {
    "timeout": timeout_exc(),
    "connect": httpx.ConnectError("refused"),
    "503": httpx.Response(503),
    "429": httpx.Response(429),
    "401": httpx.Response(401),
    "400": httpx.Response(400),
    "bad-body": httpx.Response(200, text="<html>"),
}


@pytest.mark.parametrize("step", ALL_FAILURES.values(), ids=ALL_FAILURES.keys())
def test_every_failure_is_caught_by_the_llm_error_base(step):
    # The orchestrator relies on `except LLMError` catching every client failure.
    from app.services.llm_client import LLMError

    rec = Recorder(step)

    try:
        _client(rec).complete(MESSAGES)
    except LLMError as exc:
        assert str(exc)
    else:
        pytest.fail("no LLMError raised")


@pytest.mark.parametrize(
    "step",
    [
        httpx.Response(401, json={"error": f"bad key {API_KEY}"}),
        httpx.Response(400, text=f"echo: PROMPT-SENTINEL {API_KEY}"),
        httpx.Response(500, text=f"PROMPT-SENTINEL {API_KEY}"),
        httpx.Response(200, text=f"not json PROMPT-SENTINEL {API_KEY}"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("refused"),
    ],
    ids=["401", "400-echo", "500-echo", "bad-json-echo", "timeout", "connect"],
)
def test_key_and_prompt_never_in_errors_or_logs(step, caplog):
    from app.services.llm_client import LLMError

    caplog.set_level(logging.DEBUG)
    rec = Recorder(step)

    with pytest.raises(LLMError) as exc:
        _client(rec).complete(MESSAGES)

    text = str(exc.value) + repr(exc.value) + caplog.text
    assert API_KEY not in text
    assert "PROMPT-SENTINEL" not in text


def test_success_logs_model_latency_attempt_outcome_without_content(caplog):
    caplog.set_level(logging.INFO, logger="app.services.llm_client")
    rec = Recorder(ok(content='{"summary": "CONTENT-SENTINEL"}'))

    _client(rec).complete(MESSAGES)

    [record] = [r for r in caplog.records if r.name == "app.services.llm_client"]
    assert record.llm_model == MODEL
    assert record.llm_attempt == 1
    assert record.llm_outcome == "ok"
    assert isinstance(record.llm_latency_ms, int)
    assert "CONTENT-SENTINEL" not in caplog.text
    assert "PROMPT-SENTINEL" not in caplog.text
    assert API_KEY not in caplog.text


def test_failed_attempts_are_logged_with_outcome(caplog):
    from app.services.llm_client import LLMUnavailable

    caplog.set_level(logging.INFO, logger="app.services.llm_client")
    rec = Recorder(httpx.Response(503))

    with pytest.raises(LLMUnavailable):
        _client(rec).complete(MESSAGES)

    outcomes = [
        (r.llm_attempt, r.llm_outcome)
        for r in caplog.records
        if r.name == "app.services.llm_client"
    ]
    assert outcomes == [(1, "http_503"), (2, "http_503")]


# Wall-clock deadline and response size cap


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _clocked_client(recorder, clock, **settings):
    from app.services.llm_client import LLMClient

    return LLMClient(
        _settings(**settings),
        transport=httpx.MockTransport(recorder),
        sleep=lambda s: clock.advance(s),
        clock=clock,
    )


def test_slow_drip_body_is_cut_at_the_wall_clock_deadline():
    """A server sending one byte per second must not keep a 2 s call alive for 8 s."""
    from app.services.llm_client import LLMTimeout

    clock = FakeClock()
    sent = []

    def drip(request):
        def body():
            for _ in range(8):
                clock.advance(1.0)
                sent.append(1)
                yield b" "
            yield json.dumps(_completion()).encode()

        return httpx.Response(200, content=body(), headers={"content-type": "application/json"})

    with pytest.raises(LLMTimeout):
        _clocked_client(drip, clock, llm_timeout_seconds=2, llm_max_retries=0).complete(MESSAGES)

    assert len(sent) <= 3  # stopped right after the deadline, not after 8 chunks


def test_deadline_timeout_is_retried_like_any_timeout():
    clock = FakeClock()
    calls = []

    def first_slow_then_fast(request):
        calls.append(1)
        if len(calls) == 1:

            def body():
                for _ in range(5):
                    clock.advance(1.0)
                    yield b" "

            return httpx.Response(200, content=body())
        return ok()

    result = _clocked_client(first_slow_then_fast, clock, llm_timeout_seconds=2).complete(MESSAGES)

    assert result.attempts == 2


def test_oversized_response_body_is_rejected_without_retry():
    from app.services.llm_client import MAX_RESPONSE_BYTES, LLMBadResponse

    chunks = []

    def huge(request):
        def body():
            while True:  # endless stream: the client must stop reading
                chunks.append(1)
                yield b" " * 65536

        return httpx.Response(200, content=body())

    rec = Recorder(huge)

    with pytest.raises(LLMBadResponse, match="too large"):
        _client(rec).complete(MESSAGES)

    assert len(rec.requests) == 1
    assert len(chunks) * 65536 <= MAX_RESPONSE_BYTES + 65536


def test_declared_oversized_content_length_is_rejected():
    from app.services.llm_client import MAX_RESPONSE_BYTES, LLMBadResponse

    def declared(request):
        return httpx.Response(
            200, content=b"{}", headers={"content-length": str(MAX_RESPONSE_BYTES + 1)}
        )

    with pytest.raises(LLMBadResponse, match="too large"):
        _client(Recorder(declared)).complete(MESSAGES)


# circuit breaker


def test_breaker_opens_after_consecutive_retryable_failures():
    from app.services.llm_client import LLMUnavailable

    clock = FakeClock()
    rec = Recorder(httpx.Response(503))
    client = _clocked_client(
        rec, clock, llm_max_retries=1, llm_breaker_threshold=3, llm_breaker_cooldown_seconds=60
    )

    with pytest.raises(LLMUnavailable):
        client.complete(MESSAGES)  # attempts 1-2
    with pytest.raises(LLMUnavailable):
        client.complete(MESSAGES)  # attempt 3 opens the circuit, no retry after that
    assert len(rec.requests) == 3

    with pytest.raises(LLMUnavailable, match="circuit open"):
        client.complete(MESSAGES)
    assert len(rec.requests) == 3  # failed fast, no network call


def test_breaker_half_open_probe_success_closes_the_circuit(caplog):
    from app.services.llm_client import LLMUnavailable

    caplog.set_level(logging.INFO, logger="app.services.llm_client")
    clock = FakeClock()
    rec = Recorder(httpx.Response(503), httpx.Response(503), httpx.Response(503), ok())
    client = _clocked_client(
        rec, clock, llm_max_retries=0, llm_breaker_threshold=3, llm_breaker_cooldown_seconds=60
    )
    for _ in range(3):
        with pytest.raises(LLMUnavailable):
            client.complete(MESSAGES)

    clock.advance(59)
    with pytest.raises(LLMUnavailable, match="circuit open"):
        client.complete(MESSAGES)
    clock.advance(2)

    assert client.complete(MESSAGES).content  # probe succeeds
    assert client.complete(MESSAGES).content  # closed again
    assert len(rec.requests) == 5
    messages = [r.getMessage() for r in caplog.records]
    assert any("circuit opened" in m for m in messages)
    assert any("circuit half-open" in m for m in messages)
    assert any("circuit closed" in m for m in messages)


def test_breaker_failed_probe_reopens_for_another_cooldown():
    from app.services.llm_client import LLMUnavailable

    clock = FakeClock()
    rec = Recorder(httpx.Response(503))
    client = _clocked_client(
        rec, clock, llm_max_retries=2, llm_breaker_threshold=3, llm_breaker_cooldown_seconds=60
    )
    with pytest.raises(LLMUnavailable):
        client.complete(MESSAGES)
    assert len(rec.requests) == 3

    clock.advance(61)
    with pytest.raises(LLMUnavailable):
        client.complete(MESSAGES)  # one probe, no retries while half-open
    assert len(rec.requests) == 4

    clock.advance(30)
    with pytest.raises(LLMUnavailable, match="circuit open"):
        client.complete(MESSAGES)
    assert len(rec.requests) == 4


def test_breaker_allows_a_single_probe_at_a_time():
    import threading

    from app.services.llm_client import LLMUnavailable

    clock = FakeClock()
    release = threading.Event()
    probing = threading.Event()
    state = {"down": True}

    def handler(request):
        if state["down"]:
            return httpx.Response(503)
        probing.set()
        release.wait(5)
        return ok()

    client = _clocked_client(
        handler, clock, llm_max_retries=0, llm_breaker_threshold=1, llm_breaker_cooldown_seconds=10
    )
    with pytest.raises(LLMUnavailable):
        client.complete(MESSAGES)
    state["down"] = False
    clock.advance(11)

    results = []
    probe = threading.Thread(target=lambda: results.append(client.complete(MESSAGES)))
    probe.start()
    assert probing.wait(5)
    with pytest.raises(LLMUnavailable, match="circuit open"):
        client.complete(MESSAGES)  # second caller does not probe concurrently
    release.set()
    probe.join(5)

    assert len(results) == 1
    assert client.complete(MESSAGES).content  # closed after the probe succeeded


def test_success_resets_the_failure_count():
    from app.services.llm_client import LLMUnavailable

    clock = FakeClock()
    rec = Recorder(
        httpx.Response(503),
        httpx.Response(503),
        ok(),
        httpx.Response(503),
        httpx.Response(503),
        ok(),
    )
    client = _clocked_client(rec, clock, llm_max_retries=0, llm_breaker_threshold=3)

    for _ in range(2):
        for _ in range(2):
            with pytest.raises(LLMUnavailable):
                client.complete(MESSAGES)
        assert client.complete(MESSAGES).content  # never "circuit open"

    assert len(rec.requests) == 6


def test_non_retryable_errors_do_not_open_the_breaker():
    from app.services.llm_client import LLMBadResponse

    clock = FakeClock()
    rec = Recorder(httpx.Response(400))
    client = _clocked_client(rec, clock, llm_breaker_threshold=2)

    for _ in range(4):
        with pytest.raises(LLMBadResponse):
            client.complete(MESSAGES)

    assert len(rec.requests) == 4


# shared HTTP client


class CountingTransport(httpx.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.closed = 0

    def close(self):
        self.closed += 1


def test_http_client_is_reused_across_calls_and_closed_once():
    from app.services.llm_client import LLMClient

    transport = CountingTransport(Recorder(ok()))
    client = LLMClient(_settings(), transport=transport, sleep=lambda s: None)

    client.complete(MESSAGES)
    client.complete(MESSAGES)
    assert transport.closed == 0  # connection pool kept between calls

    client.close()
    client.close()  # idempotent
    assert transport.closed == 1


def test_app_shutdown_closes_the_llm_client(engine):
    from app.main import create_app
    from app.services.llm_client import LLMClient
    from fastapi.testclient import TestClient

    transport = CountingTransport(Recorder(ok()))
    llm = LLMClient(_settings(), transport=transport, sleep=lambda s: None)
    llm.complete(MESSAGES)

    with TestClient(create_app(engine=engine, llm_client=llm, triage_workers=0)):
        assert transport.closed == 0

    assert transport.closed == 1
