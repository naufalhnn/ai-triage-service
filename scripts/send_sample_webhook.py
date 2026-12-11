"""Send three signed sample incidents to the webhook (dev helper, not part of tests).

Usage (repo root):  make sample            # default http://localhost:8000
                    python3 scripts/send_sample_webhook.py --url http://host:8000

The secret is WEBHOOK_SECRET from the environment, else the backend Settings
(when the backend dependencies are installed), else the WEBHOOK_SECRET line of
the repo-root .env read with the standard library, else the backend default.
So plain ``python3`` works on a fresh clone without ``make install``. Requests
use only the standard library. Event ids are random, so every run creates new
incidents. The secret is never printed.

With the LLM disabled or unreachable, the rule-based fallback gives:
delivery_delay/high, payment_issue/high, cancellation/medium.
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBHOOK_PATH = "/api/webhooks/incidents"
# Same default as backend/app/config.py (APP_ENV=local without a .env).
DEFAULT_WEBHOOK_SECRET = "change-me"

# Fictional customers; phones are fake but valid Indonesian mobile numbers.
SAMPLES = [
    {
        # Angry delay without payment words, so the fallback shows delivery_delay/high.
        "order_id": 50001,
        "customer_phone": "081200000001",
        "status": "delayed",
        "previous_status": "shipped",
        "message": (
            "Sudah 6 hari pesanan saya belum sampai! Saya sangat kecewa, "
            "kalau besok belum datang saya laporkan ke YLKI."
        ),
    },
    {
        "order_id": 50002,
        "customer_phone": "+6281200000002",
        "status": "failed",
        "previous_status": "processing",
        "message": "Saya sudah transfer tapi status pesanan gagal. Mohon dicek.",
    },
    {
        "order_id": 50003,
        "customer_phone": "6281200000003",
        "status": "cancelled",
        "previous_status": "pending",
        "message": "Saya batalkan karena salah pilih ukuran.",
    },
]


def read_dotenv_value(path: Path, key: str) -> str | None:
    """Value of ``key`` in a KEY=VALUE file, standard library only; None if absent.

    Handles comments, ``export``, surrounding quotes and `` # comment`` after an
    unquoted value. The last assignment wins.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    value = None
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line.removeprefix("export ").lstrip()
        name, sep, raw = line.partition("=")
        if not sep or line.startswith("#") or name.strip() != key:
            continue
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
            value = raw[1:-1]
        else:
            value = raw.split(" #", 1)[0].rstrip()
    return value


def _settings_secret() -> str:
    """WEBHOOK_SECRET as the backend sees it (raises ImportError without its deps)."""
    os.chdir(ROOT)  # Settings reads .env relative to the cwd
    sys.path.insert(0, str(ROOT / "backend"))
    from app.config import Settings

    return Settings().webhook_secret


def webhook_secret(
    environ: Mapping[str, str] = os.environ,
    dotenv_path: Path = ROOT / ".env",
    load_settings: Callable[[], str] = _settings_secret,
) -> str:
    if secret := environ.get("WEBHOOK_SECRET"):
        return secret
    try:
        return load_settings()
    except ImportError:
        pass  # backend dependencies not installed: plain python3 on a fresh clone
    if secret := read_dotenv_value(dotenv_path, "WEBHOOK_SECRET"):
        return secret
    print(f"WEBHOOK_SECRET not set in the environment or {dotenv_path}; using the default")
    return DEFAULT_WEBHOOK_SECRET


def send(url: str, secret: str, sample: dict) -> tuple[int, str]:
    payload = {
        "event_id": str(uuid.uuid4()),
        "source": "sample-script",
        "occurred_at": datetime.now(UTC).isoformat(),
        **sample,
    }
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        url + WEBHOOK_PATH,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-Signature": signature},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("SAMPLE_URL", "http://localhost:8000"))
    url = parser.parse_args().url.rstrip("/")
    secret = webhook_secret()
    failed = 0
    for sample in SAMPLES:
        try:
            status, text = send(url, secret, sample)
        except urllib.error.URLError as exc:
            print(f"cannot reach {url}: {exc.reason}")
            return 1
        print(f"{sample['status']:<10} order={sample['order_id']} -> HTTP {status} {text}")
        failed += status >= 300
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
