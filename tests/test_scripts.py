"""scripts/send_sample_webhook.py works on a fresh clone."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "send_sample_webhook.py"
SENTINEL = "sentinel-secret-do-not-print"


@pytest.fixture(scope="module")
def sample_script():
    spec = importlib.util.spec_from_file_location("send_sample_webhook", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _no_settings():
    raise ImportError("No module named 'pydantic_settings'")


# Secret lookup without the backend dependencies


def test_secret_from_environment_wins(sample_script, tmp_path):
    secret = sample_script.webhook_secret(
        environ={"WEBHOOK_SECRET": "from-env"},
        dotenv_path=tmp_path / ".env",
        load_settings=_no_settings,
    )

    assert secret == "from-env"


def test_secret_from_backend_settings_when_available(sample_script, tmp_path):
    secret = sample_script.webhook_secret(
        environ={}, dotenv_path=tmp_path / ".env", load_settings=lambda: "from-settings"
    )

    assert secret == "from-settings"


def test_secret_read_from_dotenv_with_stdlib_when_settings_cannot_be_imported(
    sample_script, tmp_path
):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "# comment\n"
        "APP_ENV=local\n"
        "WEBHOOK_SECRET_OLD=nope\n"
        "export WEBHOOK_SECRET = 'quoted value'\n"
        "LLM_API_KEY=\n",
        encoding="utf-8",
    )

    secret = sample_script.webhook_secret(
        environ={}, dotenv_path=dotenv, load_settings=_no_settings
    )

    assert secret == "quoted value"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("WEBHOOK_SECRET=abc", "abc"),
        ('WEBHOOK_SECRET="a b#c"', "a b#c"),
        ("WEBHOOK_SECRET=abc # inline comment", "abc"),
        ("  WEBHOOK_SECRET=abc  ", "abc"),
    ],
)
def test_dotenv_value_parsing(sample_script, tmp_path, line, expected):
    dotenv = tmp_path / ".env"
    dotenv.write_text(line + "\n", encoding="utf-8")

    assert sample_script.read_dotenv_value(dotenv, "WEBHOOK_SECRET") == expected


def test_missing_dotenv_falls_back_to_the_backend_default(sample_script, tmp_path):
    secret = sample_script.webhook_secret(
        environ={}, dotenv_path=tmp_path / "missing.env", load_settings=_no_settings
    )

    assert secret == "change-me"  # what the backend uses without a .env


def test_main_never_prints_the_secret(sample_script, monkeypatch, capsys):
    monkeypatch.setattr(sample_script, "webhook_secret", lambda: SENTINEL)
    monkeypatch.setattr(sample_script, "send", lambda url, secret, sample: (202, "{}"))
    monkeypatch.setattr(sys, "argv", ["send_sample_webhook.py"])

    assert sample_script.main() == 0
    assert SENTINEL not in capsys.readouterr().out


def test_plain_python_without_backend_dependencies_gets_past_the_secret_lookup():
    """`python3 scripts/send_sample_webhook.py` on a fresh clone (no make install):
    -S hides site-packages, so importing the backend Settings fails."""
    env = {k: v for k, v in os.environ.items() if k != "WEBHOOK_SECRET"}

    result = subprocess.run(
        [sys.executable, "-S", str(SCRIPT), "--url", "http://127.0.0.1:9"],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=ROOT,
    )

    assert "make install" not in result.stdout + result.stderr
    assert "cannot reach" in result.stdout
    assert result.returncode == 1


# The samples demo the fallback rules


def test_samples_cover_delay_payment_and_cancellation_under_the_fallback(sample_script):
    from app.services.fallback import PAYMENT_KEYWORDS, rule_based_triage

    samples = sample_script.SAMPLES
    assert 3 <= len(samples) <= 4
    results = [rule_based_triage(s["status"], s["message"]) for s in samples]
    pairs = [(r.category.value, r.priority.value) for r in results]

    first = samples[0]["message"].lower()
    assert samples[0]["status"] == "delayed"
    assert not any(word in first for word in PAYMENT_KEYWORDS)
    assert pairs[0] == ("delivery_delay", "high")  # delayed + angry, not payment
    assert ("payment_issue", "high") in pairs
    assert ("cancellation", "medium") in pairs
