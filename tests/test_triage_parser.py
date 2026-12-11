"""Parser for raw LLM output (PRD section 5 F4)."""

import json

import pytest
from app.models.enums import Category, Priority, Sentiment
from app.services.triage_parser import TriageParseError, parse_triage

VALID = {
    "category": "delivery_delay",
    "priority": "high",
    "sentiment": "negative",
    "summary": "Pesanan terlambat 5 hari, pelanggan kecewa.",
    "suggested_action": "Hubungi kurir dan beri estimasi baru ke pelanggan.",
    "requires_human": False,
    "confidence": 0.85,
}


def _json(**overrides):
    return json.dumps(VALID | overrides)


def test_bare_json_is_parsed():
    result = parse_triage(_json())

    assert result.category == "delivery_delay"
    assert result.priority == "high"
    assert result.sentiment == "negative"
    assert result.summary == VALID["summary"]
    assert result.suggested_action == VALID["suggested_action"]
    assert result.requires_human is False
    assert result.confidence == 0.85


@pytest.mark.parametrize(
    "wrapped",
    [
        "```json\n{body}\n```",
        "```\n{body}\n```",
        "```JSON\n{body}```",
        "  \n```json\n{body}\n```\n  ",
    ],
    ids=["json-fence", "plain-fence", "upper-no-newline", "padded"],
)
def test_fenced_json_is_parsed(wrapped):
    assert parse_triage(wrapped.replace("{body}", _json())).category == "delivery_delay"


def test_prose_around_json_is_ignored():
    text = f"Berikut hasilnya:\n{_json()}\nSemoga membantu! {{bukan json}}"

    assert parse_triage(text).priority == "high"


def test_prose_with_braces_before_the_object():
    text = "Format {kategori} sudah benar. " + _json()

    assert parse_triage(text).priority == "high"


def test_first_of_two_json_objects_is_used():
    second = _json(category="other", priority="low")

    result = parse_triage(_json() + "\n" + second)

    assert (result.category, result.priority) == ("delivery_delay", "high")


def test_fenced_answer_wins_over_an_object_quoted_in_prose_before_it():
    content = 'Contoh format: {"category": "..."}\n```json\n' + _json() + "\n```"

    assert parse_triage(content).category == "delivery_delay"


def test_nested_braces_inside_strings_do_not_confuse_extraction():
    content = _json(summary="Pelanggan menulis: {tolong} cepat }} {{", suggested_action="Cek {x}")

    result = parse_triage("Hasil: " + content + " selesai")

    assert result.summary == "Pelanggan menulis: {tolong} cepat }} {{"


def test_enums_are_trimmed_and_lowercased():
    result = parse_triage(
        _json(category="  Delivery_Delay ", priority="HIGH", sentiment="Negative")
    )

    assert (result.category, result.priority, result.sentiment) == (
        "delivery_delay",
        "high",
        "negative",
    )


@pytest.mark.parametrize(
    ("raw", "expected"), [(1.7, 1.0), (-0.3, 0.0), (1, 1.0), (0, 0.0), ("0.4", 0.4)]
)
def test_confidence_is_clamped_to_unit_interval(raw, expected):
    assert parse_triage(_json(confidence=raw)).confidence == expected


@pytest.mark.parametrize("raw", ["tinggi", None, True, [0.5], "nan"])
def test_non_numeric_confidence_is_rejected(raw):
    with pytest.raises(TriageParseError):
        parse_triage(_json(confidence=raw))


def test_long_summary_is_truncated_to_280_chars_with_ellipsis():
    result = parse_triage(_json(summary="a" * 500))

    assert len(result.summary) == 280
    assert result.summary == "a" * 279 + "…"


def test_summary_of_exactly_280_chars_is_kept_unchanged():
    assert parse_triage(_json(summary="a" * 280)).summary == "a" * 280


@pytest.mark.parametrize("literal", ["Infinity", "-Infinity", "NaN"])
def test_non_finite_json_confidence_is_rejected(literal):
    # Python's json module accepts these non-standard literals; the parser must not.
    content = _json(confidence=0.5).replace("0.5", literal)

    with pytest.raises(TriageParseError, match="confidence"):
        parse_triage(content)


def test_long_suggested_action_is_truncated():
    assert len(parse_triage(_json(suggested_action="b" * 5000)).suggested_action) == 1000


@pytest.mark.parametrize(("raw", "expected"), [(True, True), ("true", True), (" False ", False)])
def test_requires_human_accepts_bool_or_true_false_strings(raw, expected):
    assert parse_triage(_json(requires_human=raw)).requires_human is expected


@pytest.mark.parametrize("raw", ["yes", 1, None, "maybe"])
def test_requires_human_rejects_other_values(raw):
    with pytest.raises(TriageParseError):
        parse_triage(_json(requires_human=raw))


def test_extra_keys_are_ignored():
    assert parse_triage(_json(reasoning="...", tags=["a"])).category == "delivery_delay"


@pytest.mark.parametrize(
    ("field", "value"),
    [("category", c.value) for c in Category]
    + [("priority", p.value) for p in Priority]
    + [("sentiment", s.value) for s in Sentiment],
)
def test_every_prd_enum_value_is_accepted(field, value):
    assert getattr(parse_triage(_json(**{field: value})), field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("category", "order_delay"),
        ("category", "customer_service"),
        ("priority", "urgent"),
        ("sentiment", "angry"),
        ("category", 3),
    ],
)
def test_invalid_enum_raises_parse_error(field, value):
    with pytest.raises(TriageParseError, match=field):
        parse_triage(_json(**{field: value}))


@pytest.mark.parametrize("field", list(VALID))
def test_missing_field_raises_parse_error(field):
    data = dict(VALID)
    del data[field]

    with pytest.raises(TriageParseError, match=field):
        parse_triage(json.dumps(data))


@pytest.mark.parametrize("field", ["summary", "suggested_action"])
@pytest.mark.parametrize("value", ["", "   ", None, 42])
def test_empty_or_non_string_text_fields_raise(field, value):
    with pytest.raises(TriageParseError):
        parse_triage(_json(**{field: value}))


@pytest.mark.parametrize(
    "content",
    [
        "Maaf, saya tidak bisa membantu.",
        "",
        "   ",
        "{not json at all}",
        '{"category": "other",',
        "```json\n```",
        json.dumps([VALID]),
        json.dumps("a string"),
        "null",
    ],
    ids=[
        "prose",
        "empty",
        "blank",
        "braces-not-json",
        "truncated",
        "empty-fence",
        "json-array",
        "json-string",
        "json-null",
    ],
)
def test_non_object_output_raises_parse_error(content):
    with pytest.raises(TriageParseError):
        parse_triage(content)


def test_parse_error_message_is_short_and_does_not_echo_content():
    secret_text = "SENTINEL-" + "x" * 500

    with pytest.raises(TriageParseError) as exc:
        parse_triage(secret_text)
    with pytest.raises(TriageParseError) as exc2:
        parse_triage(_json(category="SENTINEL-category"))

    for err in (exc.value, exc2.value):
        assert "SENTINEL" not in str(err)
        assert len(str(err)) <= 300


# Storable text, pathological JSON, fences, size cap


@pytest.mark.parametrize("field", ["summary", "suggested_action"])
def test_nul_and_control_chars_are_stripped_from_text_fields(field):
    # Postgres rejects NUL in text (DataError); other C0 controls are noise.
    raw = json.dumps(VALID | {field: "Pesanan\u0000 terlambat\u0007\r\nbaris dua\tok"})

    value = getattr(parse_triage(raw), field)

    assert value == "Pesanan terlambat\nbaris dua\tok"


@pytest.mark.parametrize("field", ["summary", "suggested_action"])
def test_lone_surrogates_are_replaced_in_text_fields(field):
    raw = json.dumps(VALID).replace(json.dumps(VALID[field]), '"ok \\ud800 selesai"')

    value = getattr(parse_triage(raw), field)

    value.encode("utf-8")  # must be storable as UTF-8
    assert value.startswith("ok ") and value.endswith(" selesai")


def test_text_of_only_control_chars_is_rejected():
    with pytest.raises(TriageParseError):
        parse_triage(_json(summary="\u0000\u0001 \u0002"))


@pytest.mark.parametrize("prefix", ["", "Hasil: "], ids=["bare", "after-prose"])
def test_deeply_nested_output_raises_parse_error(prefix):
    # Depth 3000 exceeds the recursion limit but stays under the length cap.
    content = prefix + '{"a":' * 3000 + "1" + "}" * 3000

    with pytest.raises(TriageParseError):
        parse_triage(content)


def test_huge_integer_confidence_raises_parse_error():
    content = _json(confidence=0.5).replace("0.5", "1" + "0" * 400)

    with pytest.raises(TriageParseError, match="confidence"):
        parse_triage(content)


def test_bare_json_whose_text_contains_a_fence_is_parsed_whole():
    content = _json(summary="Pelanggan menempel ```kode``` di pesan")

    assert parse_triage(content).summary == "Pelanggan menempel ```kode``` di pesan"


def test_first_fence_not_json_uses_the_next_fence():
    content = "```\ncatatan saja\n```\nHasil:\n```json\n" + _json() + "\n```"

    assert parse_triage(content).category == "delivery_delay"


def test_oversized_output_is_rejected_before_parsing():
    from app.services.triage_parser import MAX_CONTENT_CHARS

    content = _json(summary="a" * (MAX_CONTENT_CHARS + 1))

    with pytest.raises(TriageParseError, match="too long"):
        parse_triage(content)
