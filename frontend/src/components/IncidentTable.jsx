import { CATEGORY_LABELS, ORDER_STATUS_LABELS, formatDateTime, formatRelative, label } from '../labels.js'
import { PriorityBadge, SourceLabel, StateBadge } from './Badges.jsx'

// Incident queue, in API order: untriaged first, resolved last, then priority and newest.
// Narrow layouts (hidden columns, card rows) are CSS container queries in index.css.
// `now` is the fetch time of `items`, so relative times are stable between polls.
export default function IncidentTable({ items, now, selectedId, onSelect }) {
  return (
    <div className="table-wrap">
      <table className="incidents">
        <thead>
          <tr>
            <th scope="col" className="col-priority">Prioritas</th>
            <th scope="col" className="col-order">Pesanan</th>
            <th scope="col" className="col-category">Kategori</th>
            <th scope="col" className="col-summary">Ringkasan</th>
            <th scope="col" className="col-source">Sumber</th>
            <th scope="col" className="col-state">Status insiden</th>
            <th scope="col" className="col-time">Masuk</th>
          </tr>
        </thead>
        <tbody>
          {items.map((it) => {
            const pending = it.state === 'received'
            const selected = it.id === selectedId
            // Fallback results always need an agent (state "Perlu ditinjau"), so the
            // flag only adds information on an AI result.
            const flagged = it.requires_human && it.triage_source === 'llm'
            const time = (
              <time dateTime={it.created_at} title={formatDateTime(it.created_at)}>
                {formatRelative(it.created_at, now)}
              </time>
            )
            return (
              <tr
                key={it.id}
                className={`row row-${it.priority ?? 'pending'}${selected ? ' row-selected' : ''}`}
                aria-current={selected ? 'true' : undefined}
                onClick={() => onSelect(it.id)}
              >
                <td className="col-priority">
                  <PriorityBadge priority={it.priority} />
                </td>
                <td className="col-order">
                  <button
                    type="button"
                    className="link-btn row-link"
                    data-incident-id={it.id}
                    aria-label={`Buka detail insiden ${it.id}, pesanan ${it.order_id}`}
                    onClick={(e) => {
                      e.stopPropagation()
                      onSelect(it.id)
                    }}
                  >
                    #{it.order_id}
                  </button>
                  <div className="sub">{label(ORDER_STATUS_LABELS, it.status)}</div>
                  <div className="sub alt-time">{time}</div>
                </td>
                <td className={`col-category${it.category ? '' : ' cell-empty'}`}>
                  {it.category ? label(CATEGORY_LABELS, it.category) : <span className="muted">–</span>}
                </td>
                <td className="col-summary">
                  {it.summary ? (
                    <span className="clamp">{it.summary}</span>
                  ) : (
                    <span className="clamp muted">
                      {pending ? 'Pesan pelanggan' : 'Tanpa ringkasan'}
                      {it.message ? `: "${it.message}"` : pending ? ': –' : ''}
                    </span>
                  )}
                  {it.category && <div className="sub alt-category">{label(CATEGORY_LABELS, it.category)}</div>}
                  {flagged && <span className="flag">Perlu agen</span>}
                </td>
                <td className={`col-source${it.triage_source ? '' : ' cell-empty'}`}>
                  <SourceLabel source={it.triage_source} />
                </td>
                <td className="col-state">
                  <StateBadge state={it.state} />
                  {it.triage_source && (
                    <div className="alt-source">
                      <SourceLabel source={it.triage_source} />
                    </div>
                  )}
                </td>
                <td className="col-time">{time}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
