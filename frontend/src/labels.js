// Display labels (Bahasa Indonesia) for enum values in backend/app/models/enums.py.
// Object key order is the order used in filters and stats.

export const PRIORITY_LABELS = {
  critical: 'Kritis',
  high: 'Tinggi',
  medium: 'Sedang',
  low: 'Rendah',
}

export const CATEGORY_LABELS = {
  delivery_delay: 'Keterlambatan pengiriman',
  payment_issue: 'Masalah pembayaran',
  product_issue: 'Masalah produk',
  cancellation: 'Pembatalan',
  other: 'Lainnya',
}

export const STATE_LABELS = {
  received: 'Menunggu triage',
  triaged: 'Sudah ditriage',
  needs_review: 'Perlu ditinjau',
  acknowledged: 'Sedang ditangani',
  resolved: 'Selesai',
}

export const SOURCE_LABELS = {
  llm: 'AI',
  fallback: 'Fallback',
}

// Shown next to the source label in the detail panel (touch users get no tooltip).
export const SOURCE_EXPLANATIONS = {
  llm: 'triage oleh model bahasa (LLM).',
  fallback: 'triage berbasis aturan karena LLM gagal atau nonaktif; selalu perlu ditinjau agen.',
}

export const SENTIMENT_LABELS = {
  negative: 'Negatif',
  neutral: 'Netral',
  positive: 'Positif',
}

export const ORDER_STATUS_LABELS = {
  pending: 'Menunggu',
  processing: 'Diproses',
  shipped: 'Dikirim',
  delayed: 'Terlambat',
  delivered: 'Terkirim',
  cancelled: 'Dibatalkan',
  failed: 'Gagal',
}

export const label = (map, value) => (value == null ? '–' : (map[value] ?? value))

// Explicit fields: dateStyle/timeStyle cannot be combined with timeZoneName.
const absoluteFmt = new Intl.DateTimeFormat('id-ID', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  timeZoneName: 'short',
})
const relativeFmt = new Intl.RelativeTimeFormat('id-ID', { numeric: 'auto' })

export function formatDateTime(iso) {
  if (!iso) return '–'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : absoluteFmt.format(d)
}

// Relative to `now` (the fetch time). Anything under a minute old, or in the
// future because of clock skew between server and browser, is "baru saja".
export function formatRelative(iso, now) {
  if (!iso) return '–'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const ref = now ? new Date(now).getTime() : d.getTime()
  const ago = Math.round((ref - d.getTime()) / 1000)
  if (ago < 60) return 'baru saja'
  if (ago < 3600) return relativeFmt.format(-Math.floor(ago / 60), 'minute')
  if (ago < 86400) return relativeFmt.format(-Math.floor(ago / 3600), 'hour')
  if (ago < 86400 * 7) return relativeFmt.format(-Math.floor(ago / 86400), 'day')
  return absoluteFmt.format(d)
}

export function formatConfidence(value) {
  return value == null ? '–' : `${Math.round(value * 100)}%`
}
