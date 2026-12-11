"""Manual smoke test of the real LLM provider (not part of the test suite).

Usage (from the repo root, with LLM_API_KEY in .env):  make llm-smoke
Builds the real triage prompt for a sample angry, delayed incident (no personal
data), calls the LLM once and parses the answer with the production parser.
Prints model, latency, attempts and the parsed result. Never prints the API key.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.config import Settings  # noqa: E402
from app.services.llm_client import LLMClient, LLMError  # noqa: E402
from app.services.triage_parser import TriageParseError, parse_triage  # noqa: E402
from app.services.triage_prompt import TriageInput, build_messages  # noqa: E402

SAMPLE = TriageInput(
    order_id="12345",
    status="delayed",
    previous_status="processing",
    message="Sudah 5 hari pesanan saya belum sampai! Saya sangat kecewa, mau saya laporkan.",
)


def main() -> int:
    settings = Settings()
    print(
        f"base_url={settings.llm_base_url} model={settings.llm_model} "
        f"timeout={settings.llm_timeout_seconds:g}s retries={settings.llm_max_retries} "
        f"key_set={bool((settings.llm_api_key or '').strip())}"
    )
    try:
        response = LLMClient(settings).complete(build_messages(SAMPLE))
    except LLMError as exc:
        print(f"FAILED {type(exc).__name__}: {exc}")
        return 1
    print(f"model={response.model} latency_ms={response.latency_ms} attempts={response.attempts}")
    print(f"usage={response.usage}")
    try:
        result = parse_triage(response.content)
    except TriageParseError as exc:
        print(f"PARSE FAILED: {exc}")
        print(f"raw content={response.content}")
        return 2
    print(f"parsed={result.model_dump_json(indent=2)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
