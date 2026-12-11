"""HMAC-SHA256 webhook signatures (PRD section 5 F1).

Header format: ``X-Signature: sha256=<hex>``, computed over the raw request
body bytes with ``WEBHOOK_SECRET``. Verify before parsing the body.
"""

import hashlib
import hmac

PREFIX = "sha256="


def compute_signature(body: bytes, secret: str) -> str:
    """Header value for ``body``, e.g. for the sample sender and tests."""
    return PREFIX + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, header: str | None, secret: str) -> bool:
    """True only if ``header`` is a valid ``sha256=<hex>`` HMAC of ``body``.

    Missing or malformed headers return False instead of raising. An empty
    secret rejects everything (an empty HMAC key is computable by anyone).
    The comparison is constant-time (``hmac.compare_digest``).
    """
    if not secret or not header:
        return False
    value = header.strip()
    if not value.startswith(PREFIX):
        return False
    provided = value[len(PREFIX) :].lower()
    expected = compute_signature(body, secret)[len(PREFIX) :]
    # Compare bytes: compare_digest raises TypeError on non-ASCII str input.
    return hmac.compare_digest(expected.encode(), provided.encode("utf-8", "replace"))
