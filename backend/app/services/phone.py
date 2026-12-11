"""Indonesian phone numbers: normalise to +62 form and mask (PRD section 5 F1, section 6).

Only the masked form may be stored, logged, returned, or sent to the LLM.
Error messages never include the number itself.
"""

import re
import unicodedata

# PRD F1: ^\+?62\d{8,13}$ or ^0\d{9,13}$. ASCII digits only (re.ASCII), and
# fullmatch so a trailing newline cannot slip past "$".
_INTL = re.compile(r"\+?62(\d{8,13})", re.ASCII)
_NATIONAL = re.compile(r"0(\d{9,13})", re.ASCII)
_NORMALIZED = re.compile(r"\+62(\d{8,13})", re.ASCII)

MASK = "****"


class InvalidPhoneError(ValueError):
    """Phone number is not an accepted Indonesian format (number not included)."""


def normalize_phone(raw: str) -> str:
    """Return the number as ``+62`` followed by the national digits.

    Accepts ``+62…``, ``62…`` and ``0…`` (surrounding whitespace ignored).
    Separators such as spaces or dashes are rejected, as in the PRD regex.
    """
    value = raw.strip()
    if m := _INTL.fullmatch(value):
        return "+62" + m.group(1)
    if m := _NATIONAL.fullmatch(value):
        return "+62" + m.group(1)
    raise InvalidPhoneError("invalid Indonesian phone number (expected +62…, 62… or 0…)")


# Show the 3 leading national digits only when at least 4 digits stay hidden.
_SHOW_LEADING_MIN_DIGITS = 11


def mask_phone(normalized: str) -> str:
    """Mask a normalized number so that at least four digits are always hidden.

    ``+6281234567890`` (11+ national digits) -> ``+62812****7890``;
    shorter numbers keep only the last four: ``+6212345678`` -> ``+62****5678``.
    The mask is always four characters, so it does not reveal the hidden length.
    """
    m = _NORMALIZED.fullmatch(normalized)
    if m is None:
        raise InvalidPhoneError("mask_phone expects a normalized +62 number")
    digits = m.group(1)
    leading = digits[:3] if len(digits) >= _SHOW_LEADING_MIN_DIGITS else ""
    return f"+62{leading}{MASK}{digits[-4:]}"


# Numbers typed into free text. Separators: up to 3 non-alphanumeric characters
# between digits ("0812 - 3456 - 7890", "(0812) 3456-7890", "62.812.3456.7890").
_SEP = r"(?:[^\w]|_){0,3}"

# Indonesian mobile shape, used on the stored message: optional +62 / 62 / 0
# prefix, then a national number that starts with 8 and has 9-13 digits.
# Not inside a longer number or word, so dates, tracking numbers (resi) and
# amounts survive for the CS agent.
PHONE_REDACTED = "[nomor telepon disembunyikan]"
_ID_PHONE = re.compile(rf"(?<![\w+])(?:(?:\+?62|0){_SEP})?8(?:{_SEP}\d){{8,12}}(?!\d)")

# Any run of >= 8 digits, used on the LLM prompt only: whatever it is, the model
# does not need it to classify the incident.
NUMBER_REDACTED = "[angka disamarkan]"
_LONG_NUMBER = re.compile(rf"\+?\d(?:{_SEP}\d){{7,}}")


def redact_phone_numbers(text: str) -> str:
    """NFKC-normalise ``text`` and replace Indonesian phone numbers with PHONE_REDACTED.

    NFKC folds fullwidth digits (０８１２) to ASCII so they are caught too. Used
    at ingest: the stored message keeps other numbers (dates, resi, amounts).
    Landlines (021-...) are not mobile-shaped and are kept.
    """
    return _ID_PHONE.sub(PHONE_REDACTED, unicodedata.normalize("NFKC", text))


def redact_long_numbers(text: str) -> str:
    """NFKC-normalise ``text`` and replace every run of >= 8 digits with NUMBER_REDACTED.

    For the LLM prompt, after ``redact_phone_numbers`` (so phones keep their
    own placeholder): PII safety wins over keeping dates or tracking numbers.
    """
    return _LONG_NUMBER.sub(NUMBER_REDACTED, unicodedata.normalize("NFKC", text))
