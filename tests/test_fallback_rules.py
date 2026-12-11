"""Rule-based fallback (PRD section 5 F5), precedence:
payment keywords > failed > delayed (angry -> high) > cancelled > other."""

import pytest
from app.services.fallback import rule_based_triage


@pytest.mark.parametrize(
    ("status", "message", "category", "priority"),
    [
        # (a) payment keywords win over every status
        ("delayed", "Saya sudah transfer tapi belum diproses", "payment_issue", "high"),
        ("failed", "Pembayaran gagal terus", "payment_issue", "high"),
        ("cancelled", "Minta REFUND sekarang", "payment_issue", "high"),
        ("pending", "sudah bayar kok", "payment_issue", "high"),
        # (b) failed
        ("failed", "Pesanan tidak bisa diproses", "other", "high"),
        ("failed", None, "other", "high"),
        # (c) delayed, high when angry
        ("delayed", "Belum sampai", "delivery_delay", "medium"),
        ("delayed", None, "delivery_delay", "medium"),
        ("delayed", "Saya KECEWA sekali", "delivery_delay", "high"),
        ("delayed", "akan saya laporkan", "delivery_delay", "high"),
        ("delayed", "pelayanan parah", "delivery_delay", "high"),
        # (d) cancelled
        ("cancelled", "Kenapa dibatalkan?", "cancellation", "medium"),
        ("cancelled", "saya kecewa", "cancellation", "medium"),
        # (e) everything else
        ("shipped", "Kapan sampai?", "other", "low"),
        ("delivered", None, "other", "low"),
        ("processing", "", "other", "low"),
        ("pending", "halo", "other", "low"),
    ],
)
def test_precedence_table(status, message, category, priority):
    result = rule_based_triage(status, message)

    assert (result.category, result.priority) == (category, priority)


@pytest.mark.parametrize("status", ["delayed", "failed", "shipped", "cancelled"])
def test_fallback_always_requires_human_with_zero_confidence(status):
    result = rule_based_triage(status, "apa saja")

    assert result.requires_human is True
    assert result.confidence == 0.0


@pytest.mark.parametrize(
    ("message", "sentiment"),
    [
        ("Saya kecewa", "negative"),
        ("minta refund", "negative"),
        ("Kapan sampai ya?", "neutral"),
        (None, "neutral"),
    ],
)
def test_sentiment_negative_only_with_angry_keywords(message, sentiment):
    assert rule_based_triage("shipped", message).sentiment == sentiment


def test_status_is_case_insensitive_and_trimmed():
    assert rule_based_triage(" DELAYED ", "belum sampai").category == "delivery_delay"


def test_summary_and_action_are_indonesian_non_empty_and_bounded():
    result = rule_based_triage("delayed", "x" * 3000)

    assert 0 < len(result.summary) <= 280
    assert "terlambat" in result.summary
    assert result.suggested_action
    assert len(result.suggested_action) <= 1000


def test_summary_does_not_copy_the_customer_message():
    result = rule_based_triage("delayed", "hubungi saya di 081234567890 SENTINEL")

    assert "SENTINEL" not in result.summary
    assert "081234567890" not in result.summary


def test_fallback_works_with_the_network_unavailable(monkeypatch):
    # PRD F5: no network. It is what runs when the LLM is unreachable.
    import socket

    def no_network(*args, **kwargs):
        raise AssertionError("fallback opened a socket")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)

    result = rule_based_triage("delayed", "Saya kecewa")

    assert (result.category, result.priority, result.sentiment) == (
        "delivery_delay",
        "high",
        "negative",
    )
