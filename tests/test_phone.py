import pytest
from app.services.phone import InvalidPhoneError, mask_phone, normalize_phone


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+6281234567890", "+6281234567890"),
        ("6281234567890", "+6281234567890"),
        ("081234567890", "+6281234567890"),
        ("  081234567890\n", "+6281234567890"),
        ("+6212345678", "+6212345678"),  # shortest +62 form: 8 digits
        ("0123456789", "+62123456789"),  # shortest 0 form: 9 digits after 0
        ("+62" + "1" * 13, "+62" + "1" * 13),
        ("0" + "1" * 13, "+62" + "1" * 13),
    ],
)
def test_normalize_phone_accepts_prd_formats(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "+621234567",  # 7 digits after 62
        "+62" + "1" * 14,
        "012345678",  # 8 digits after 0
        "0" + "1" * 14,
        "+15551234567",
        "0812-3456-7890",
        "0812 3456 7890",
        "+62 812 3456 7890",
        "62812345678a",
        "++6281234567890",
        "٠٨١٢٣٤٥٦٧٨٩٠",  # non-ASCII digits must not pass \\d
    ],
)
def test_normalize_phone_rejects_other_formats(raw):
    with pytest.raises(InvalidPhoneError):
        normalize_phone(raw)


def test_invalid_phone_error_does_not_contain_the_number():
    with pytest.raises(InvalidPhoneError) as exc:
        normalize_phone("+15551234567")

    assert "5551234567" not in str(exc.value)
    assert isinstance(exc.value, ValueError)


@pytest.mark.parametrize(
    ("normalized", "masked"),
    [
        ("+6281234567890", "+62812****7890"),  # 11 national digits: 3 + 4 shown
        ("+62" + "9" * 13, "+62999****9999"),
        ("+6212345678", "+62****5678"),  # 8 digits: only the last 4 shown
        ("+62123456789", "+62****6789"),  # 9
        ("+621234567890", "+62****7890"),  # 10
    ],
)
def test_mask_phone_keeps_prefix_and_last_four(normalized, masked):
    assert mask_phone(normalized) == masked


@pytest.mark.parametrize("value", ["081234567890", "6281234567890", "+15551234567", ""])
def test_mask_phone_requires_normalized_input(value):
    with pytest.raises(InvalidPhoneError):
        mask_phone(value)


@pytest.mark.parametrize("national_len", range(8, 14))
def test_mask_always_hides_at_least_four_digits(national_len):
    digits = "123456789012345"[:national_len]
    masked = mask_phone("+62" + digits)

    shown = sum(ch.isdigit() for ch in masked) - 2  # minus the "62" prefix
    assert national_len - shown >= 4
