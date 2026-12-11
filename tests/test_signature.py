import hashlib
import hmac

import pytest
from app.services.signature import compute_signature, verify_signature

SECRET = "s3cret"
BODY = b'{"event_id":"abc"}'


def _expected(body: bytes = BODY, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_compute_signature_is_hmac_sha256_hex_with_prefix():
    assert compute_signature(BODY, SECRET) == _expected()


def test_verify_accepts_valid_signature():
    assert verify_signature(BODY, _expected(), SECRET) is True


def test_verify_accepts_uppercase_hex_and_surrounding_whitespace():
    sig = _expected()
    assert verify_signature(BODY, "sha256=" + sig[7:].upper(), SECRET)
    assert verify_signature(BODY, f"  {sig} ", SECRET)


@pytest.mark.parametrize(
    "header",
    [None, "", "sha256=", "sha256=xyz", "md5=abc", "ünïcode", "sha256=" + "0" * 64],
)
def test_verify_rejects_missing_or_malformed_header(header):
    assert verify_signature(BODY, header, SECRET) is False


def test_verify_rejects_wrong_secret_and_changed_body():
    assert verify_signature(BODY, _expected(secret="other"), SECRET) is False
    assert verify_signature(BODY + b" ", _expected(), SECRET) is False


def test_verify_rejects_everything_when_secret_is_empty():
    # HMAC with an empty key is computable by anyone; treat as misconfiguration.
    assert verify_signature(BODY, _expected(secret=""), "") is False


def test_verify_uses_constant_time_compare(monkeypatch):
    import app.services.signature as signature

    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(signature.hmac, "compare_digest", spy)
    verify_signature(BODY, _expected(), SECRET)

    assert len(calls) == 1
