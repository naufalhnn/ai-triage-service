"""What is redacted where, and length caps after NFKC.

- Stored message (ingest): only Indonesian-phone-shaped numbers are redacted
  ("[nomor telepon disembunyikan]"); dates, tracking numbers and amounts stay,
  because the stored text is what CS agents read and it cannot be restored.
- LLM prompt: additionally every remaining run of >= 8 digits becomes the
  neutral "[angka disamarkan]" (it might still be personal data).
- Both are capped at MESSAGE_MAX_LEN after NFKC normalisation, which can expand
  a 2000-character message (U+FDFA becomes 18 characters).
"""

import pytest
from app.models import Incident
from app.models.incident import MESSAGE_MAX_LEN
from app.services.phone import NUMBER_REDACTED, PHONE_REDACTED

MIXED = "tgl 11/12/2026, resi JNE 0123456789012, hubungi 0812-3456-7890"
EXPANDING = "ﷺ" * MESSAGE_MAX_LEN  # NFKC: 18 characters each


def _prompt_text(message: str) -> str:
    from app.services.triage_prompt import TriageInput, build_messages

    user = build_messages(TriageInput("1", "delayed", None, message))[1]["content"]
    return user.split("<customer_message>\n", 1)[1].rsplit("\n</customer_message>", 1)[0]


def _stored(client, signed_post, make_webhook_payload, session_factory, message):
    response = signed_post(client, make_webhook_payload(message=message))
    assert response.status_code == 202, response.text
    with session_factory() as s:
        row = s.get(Incident, response.json()["incident_id"])
        return row.message, row.raw_payload["message"]


# Stored message keeps non-phone numbers


def test_stored_message_keeps_date_and_tracking_number_but_redacts_the_phone(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    message, raw = _stored(client, signed_post, make_webhook_payload, session_factory, MIXED)

    assert message == (f"tgl 11/12/2026, resi JNE 0123456789012, hubungi {PHONE_REDACTED}")
    assert raw == message


@pytest.mark.parametrize(
    "phone",
    [
        "081234567890",
        "+6281234567890",
        "6281234567890",
        "0812-3456-7890",
        "0812 3456 7890",
        "(0812) 3456-7890",
        "+62 (812) 3456 7890",
        "62.812.3456.7890",
        "０８１２３４５６７８９０",
        "812 3456 7890",
        "wa.me/6281234567890",
    ],
)
def test_ingest_redacts_indonesian_phone_shapes(phone):
    from app.services.phone import redact_phone_numbers

    text = redact_phone_numbers(f"hubungi {phone} ya")

    assert text == f"hubungi {PHONE_REDACTED} ya" or text.endswith(f"{PHONE_REDACTED} ya")
    assert "3456" not in text and "7890" not in text


@pytest.mark.parametrize(
    "kept",
    [
        "11/12/2026",
        "2026-12-11 09:30",
        "0123456789012",  # resi starting with 01
        "JP1234567890ID",
        "Rp 1.250.000",
        "12345678",
        "021-5551234",  # landline: not mobile-shaped
    ],
)
def test_ingest_keeps_numbers_that_are_not_phone_shaped(kept):
    from app.services.phone import redact_phone_numbers

    assert redact_phone_numbers(f"info {kept} ok") == f"info {kept} ok"


def test_digits_inside_a_longer_number_are_not_taken_for_a_phone():
    from app.services.phone import redact_phone_numbers

    text = "resi 12081234567890123"

    assert redact_phone_numbers(text) == text


# Prompt hides every long number


def test_prompt_redacts_date_tracking_number_and_phone_with_the_right_placeholders():
    text = _prompt_text(MIXED)

    assert text == (f"tgl {NUMBER_REDACTED}, resi JNE {NUMBER_REDACTED}, hubungi {PHONE_REDACTED}")


def test_prompt_of_an_already_redacted_stored_message_keeps_the_phone_placeholder(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    message, _ = _stored(client, signed_post, make_webhook_payload, session_factory, MIXED)

    text = _prompt_text(message)

    assert text.count(PHONE_REDACTED) == 1
    assert text.count(NUMBER_REDACTED) == 2
    assert not any(ch.isdigit() for ch in text.replace("JNE", ""))


# Length caps after NFKC


def test_nfkc_expansion_cannot_exceed_the_stored_message_limit(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    message, raw = _stored(client, signed_post, make_webhook_payload, session_factory, EXPANDING)

    assert len(message) == MESSAGE_MAX_LEN
    assert message.endswith("…")
    assert raw == message


def test_prompt_customer_text_is_capped_even_for_an_expanded_message():
    text = _prompt_text(EXPANDING)

    assert len(text) <= MESSAGE_MAX_LEN
    assert text.endswith("…")


def test_message_at_the_limit_without_expansion_is_stored_unchanged(
    client, signed_post, make_webhook_payload, session_factory, triage_calls
):
    original = "a" * MESSAGE_MAX_LEN

    message, _ = _stored(client, signed_post, make_webhook_payload, session_factory, original)

    assert message == original
