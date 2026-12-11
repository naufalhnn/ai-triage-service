// Summary cards from GET /api/stats. Missing keys count as 0.
const CARDS = [
  { id: 'total', label: 'Total insiden', get: (s) => s.total },
  { id: 'critical', label: 'Kritis', get: (s) => s.by_priority?.critical, tone: 'critical' },
  { id: 'high', label: 'Tinggi', get: (s) => s.by_priority?.high, tone: 'high' },
  { id: 'needs_review', label: 'Perlu ditinjau', get: (s) => s.by_state?.needs_review },
  { id: 'received', label: 'Menunggu triage', get: (s) => s.by_state?.received },
  { id: 'resolved', label: 'Selesai', get: (s) => s.by_state?.resolved },
  {
    id: 'source',
    label: 'AI / Fallback',
    get: (s) => `${s.by_triage_source?.llm ?? 0} / ${s.by_triage_source?.fallback ?? 0}`,
  },
]

export default function StatsCards({ stats, error }) {
  return (
    <section aria-label="Ringkasan insiden" className="stats">
      {error && !stats && (
        <p className="stats-error" role="alert">
          Ringkasan tidak dapat dimuat: {error.message}
        </p>
      )}
      {error && stats && (
        <p className="stats-stale" role="alert">
          Data lama: ringkasan gagal diperbarui ({error.message}).
        </p>
      )}
      <dl className="stats-grid">
        {CARDS.map((card) => {
          const value = stats ? (card.get(stats) ?? 0) : '–'
          const highlight = card.tone && typeof value === 'number' && value > 0
          return (
            <div key={card.id} className={`stat-card${highlight ? ` stat-${card.tone}` : ''}`}>
              <dt>{card.label}</dt>
              <dd>{value}</dd>
            </div>
          )
        })}
      </dl>
    </section>
  )
}
