"""CSRF guard for the state-changing dashboard endpoints (PRD section 5 F6).

The dashboard has no login, so a page on another site could otherwise make the
agent's browser PATCH or retriage incidents with a plain form or a "simple"
fetch. Two checks, both needed to pass:

1. ``X-Requested-With: XMLHttpRequest``. A cross-site page cannot add a custom
   header without a CORS preflight, and the preflight only succeeds for
   CORS_ORIGINS.
2. ``Origin``, when the browser sends one, is in CORS_ORIGINS or is the
   request's own host (same origin, e.g. the dashboard behind the nginx proxy).
   ``Origin: null`` (sandboxed frames, file://) is refused.

Clients without an ``Origin`` (curl, scripts) only need the header. The
webhook is not covered: it is authenticated by its HMAC signature.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

XHR_HEADER = "X-Requested-With"
XHR_VALUE = "XMLHttpRequest"
MISSING_HEADER = "missing X-Requested-With header"
ORIGIN_NOT_ALLOWED = "origin not allowed"


def _same_host(origin: str, host: str | None) -> bool:
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc or not host:
        return False
    return parts.netloc.lower() == host.strip().lower()


def origin_allowed(origin: str | None, host: str | None, allowed: Iterable[str]) -> bool:
    """True if there is no Origin, or it is in ``allowed``, or it matches ``host``."""
    if origin is None:
        return True
    origin = origin.strip()
    if origin.lower() in {o.lower().rstrip("/") for o in allowed}:
        return True
    return _same_host(origin, host)


def csrf_rejection(
    requested_with: str | None, origin: str | None, host: str | None, allowed: Iterable[str]
) -> str | None:
    """Why the request must be refused (403 detail), or None if it may proceed."""
    if (requested_with or "").strip().lower() != XHR_VALUE.lower():
        return MISSING_HEADER
    if not origin_allowed(origin, host, allowed):
        return ORIGIN_NOT_ALLOWED
    return None
