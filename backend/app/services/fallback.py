"""Deterministic rule-based triage (PRD section 5 F5). No network, no LLM.

Rules are checked in this order; the first match wins:

1. message mentions payment ("bayar", "transfer", "refund") -> payment_issue / high
2. status failed                                            -> other / high
3. status delayed -> delivery_delay / medium, high if the message is angry
   ("kecewa", "refund", "lapor", "parah")
4. status cancelled                                         -> cancellation / medium
5. anything else                                            -> other / low

Keywords match case-insensitively as substrings ("pembayaran" contains "bayar").
Results always have requires_human=True and confidence=0.0. The summary is
built from the status only, never from the customer's text (it may contain PII).
"""

from app.models.enums import Category, OrderStatus, Priority, Sentiment
from app.schemas.triage import TriageResult

PAYMENT_KEYWORDS = ("bayar", "transfer", "refund")
ANGRY_KEYWORDS = ("kecewa", "refund", "lapor", "parah")

STATUS_LABELS_ID = {
    OrderStatus.PENDING: "menunggu",
    OrderStatus.PROCESSING: "sedang diproses",
    OrderStatus.SHIPPED: "dalam pengiriman",
    OrderStatus.DELAYED: "terlambat",
    OrderStatus.DELIVERED: "sudah diterima",
    OrderStatus.CANCELLED: "dibatalkan",
    OrderStatus.FAILED: "gagal",
}

_ACTIONS = {
    "payment": (
        "Cek status pembayaran/refund pesanan ini di sistem pembayaran, lalu tindak lanjuti "
        "dengan informasi yang sudah terverifikasi."
    ),
    "failed": (
        "Periksa penyebab kegagalan pesanan di sistem dan tentukan apakah pesanan perlu "
        "diproses ulang atau dibatalkan dengan refund."
    ),
    "delayed": (
        "Cek status terbaru ke kurir dan siapkan estimasi pengiriman baru untuk pelanggan."
    ),
    "cancelled": (
        "Konfirmasi alasan pembatalan dan pastikan pengembalian dana diproses bila pesanan "
        "sudah dibayar."
    ),
    "other": "Tinjau pesan pelanggan dan tentukan tindak lanjut yang sesuai.",
}
_ANGRY_SUFFIX = " Prioritaskan: pelanggan tampak kecewa."


def _has_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(word in text for word in keywords)


def rule_based_triage(status: str, message: str | None) -> TriageResult:
    status_key = status.strip().lower()
    text = (message or "").lower()
    angry = _has_any(text, ANGRY_KEYWORDS)
    payment = _has_any(text, PAYMENT_KEYWORDS)

    if payment:
        category, priority, action = Category.PAYMENT_ISSUE, Priority.HIGH, "payment"
    elif status_key == OrderStatus.FAILED:
        category, priority, action = Category.OTHER, Priority.HIGH, "failed"
    elif status_key == OrderStatus.DELAYED:
        category, action = Category.DELIVERY_DELAY, "delayed"
        priority = Priority.HIGH if angry else Priority.MEDIUM
    elif status_key == OrderStatus.CANCELLED:
        category, priority, action = Category.CANCELLATION, Priority.MEDIUM, "cancelled"
    else:
        category, priority, action = Category.OTHER, Priority.LOW, "other"

    label = STATUS_LABELS_ID.get(status_key, status_key or "tidak diketahui")
    notes = []
    if payment:
        notes.append("pelanggan menyebut pembayaran/refund")
    if angry:
        notes.append("pelanggan tampak kecewa")
    summary = f"Pesanan berstatus {label}"
    summary += f" ({', '.join(notes)})." if notes else "."
    summary += " Triage otomatis (aturan), perlu ditinjau agen."

    suggested = _ACTIONS[action] + (_ANGRY_SUFFIX if angry else "")

    return TriageResult(
        category=category,
        priority=priority,
        sentiment=Sentiment.NEGATIVE if angry else Sentiment.NEUTRAL,
        summary=summary,
        suggested_action=suggested,
        requires_human=True,
        confidence=0.0,
    )
