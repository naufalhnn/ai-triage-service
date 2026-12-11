"""Parse raw LLM output into a TriageResult (PRD section 5 F4).

Candidates are tried in order and the first JSON object wins:

1. the whole output as bare JSON (so ``` inside a JSON string is harmless);
   valid JSON that is not an object (array, string, null) is rejected;
2. each ``` / ```json fenced block, in order;
3. a scan of the whole output for the first ``{`` that decodes to an object
   (JSON surrounded by prose).

Output longer than ``MAX_CONTENT_CHARS`` is rejected before any parsing (bounds
the scan). Anything unusable, including pathological JSON (nesting deeper than
the recursion limit), raises TriageParseError, which the orchestrator turns into
the rule-based fallback.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

from pydantic import ValidationError

from app.schemas.triage import TriageResult

# A valid answer is well under 2 KB; 20 KB leaves room for chatty models.
MAX_CONTENT_CHARS = 20_000
_FENCE = re.compile(r"```[a-zA-Z]*[ \t]*\n?(.*?)```", re.DOTALL)
_MAX_ERROR_LEN = 300


class TriageParseError(ValueError):
    """LLM output unusable. Messages describe the problem, never echo the content."""


def _loads(text: str) -> Any:
    """``json.loads`` that maps every decoding failure to ValueError."""
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None


def _candidates(content: str) -> Iterator[str]:
    yield content.strip()
    for match in _FENCE.finditer(content):
        yield match.group(1).strip()


def _scan(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            obj, _ = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict):
            return obj
    return None


def extract_json_object(content: str) -> dict[str, Any]:
    """Return the JSON object in ``content`` (see module docstring)."""
    if not content.strip():
        raise TriageParseError(f"LLM output is empty (length {len(content)})")
    if len(content) > MAX_CONTENT_CHARS:
        raise TriageParseError(
            f"LLM output too long ({len(content)} chars, max {MAX_CONTENT_CHARS})"
        )

    for index, text in enumerate(_candidates(content)):
        if not text:
            continue
        try:
            whole = _loads(text)
        except ValueError:
            continue
        if isinstance(whole, dict):
            return whole
        if index == 0:  # the whole answer is valid JSON, just not an object
            raise TriageParseError(f"LLM output is JSON {type(whole).__name__}, not an object")

    found = _scan(content)
    if found is not None:
        return found
    raise TriageParseError(f"no JSON object found in LLM output (length {len(content)})")


def parse_triage(content: str) -> TriageResult:
    data = extract_json_object(content)
    try:
        return TriageResult.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        )
        message = f"invalid triage output: {problems}"
        if len(message) > _MAX_ERROR_LEN:
            message = message[: _MAX_ERROR_LEN - 1] + "…"
        raise TriageParseError(message) from None
    except RecursionError:
        raise TriageParseError("invalid triage output: nested too deeply") from None
