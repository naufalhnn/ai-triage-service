"""TriageResult (PRD section 5 F2), shared by the LLM parser and the rule-based fallback.

Validation is lenient where the meaning is unambiguous (enum case/whitespace,
confidence out of range, overlong text) and strict otherwise (unknown enum,
non-numeric confidence, non-boolean requires_human, empty text).

Text fields are made storable: control characters other than newline and tab
are removed (Postgres rejects NUL) and lone surrogates, which cannot be
encoded as UTF-8, are replaced.
"""

import math
import unicodedata
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator

from app.models.enums import Category, Priority, Sentiment

SUMMARY_MAX_LEN = 280
SUGGESTED_ACTION_MAX_LEN = 1000
_TEXT_LIMITS = {"summary": SUMMARY_MAX_LEN, "suggested_action": SUGGESTED_ACTION_MAX_LEN}


def clean_text(text: str) -> str:
    """Drop control chars except newline/tab; replace lone surrogates with ``?``."""
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")


def truncate(text: str, limit: int) -> str:
    """Cut ``text`` to at most ``limit`` characters, marking the cut with an ellipsis."""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


class TriageResult(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    category: Category
    priority: Priority
    sentiment: Sentiment
    summary: str
    suggested_action: str
    requires_human: bool
    confidence: float

    @field_validator("category", "priority", "sentiment", mode="before")
    @classmethod
    def _normalise_enum(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("summary", "suggested_action", mode="before")
    @classmethod
    def _text(cls, value: Any, info: ValidationInfo) -> str:
        if not isinstance(value, str):
            raise ValueError("must be a string")
        value = clean_text(value).strip()
        if not value:
            raise ValueError("must not be empty")
        return truncate(value, _TEXT_LIMITS[info.field_name])

    @field_validator("requires_human", mode="before")
    @classmethod
    def _boolean(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError("must be true or false")

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_confidence(cls, value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            raise ValueError("must be a number")
        try:
            number = float(value)
        except ValueError:
            raise ValueError("must be a number") from None
        except OverflowError:  # an integer literal too large for a float
            raise ValueError("must be a finite number") from None
        if not math.isfinite(number):
            raise ValueError("must be a finite number")
        return min(1.0, max(0.0, number))
