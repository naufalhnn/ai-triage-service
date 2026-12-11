import { PRIORITY_LABELS, SOURCE_EXPLANATIONS, SOURCE_LABELS, STATE_LABELS } from '../labels.js'

// Untriaged incidents (state "received") have no priority yet; the state badge
// already says "Menunggu triage", so the priority cell stays neutral.
export function PriorityBadge({ priority }) {
  if (!priority) {
    return (
      <span className="priority-none">
        <span aria-hidden="true">–</span>
        <span className="visually-hidden">Prioritas belum ada</span>
      </span>
    )
  }
  return <span className={`badge priority-${priority}`}>{PRIORITY_LABELS[priority] ?? priority}</span>
}

export function SourceLabel({ source }) {
  if (!source) return <span className="source source-none">–</span>
  return (
    <span
      className={`source source-${source}`}
      title={SOURCE_EXPLANATIONS[source] && `${SOURCE_LABELS[source]}: ${SOURCE_EXPLANATIONS[source]}`}
    >
      {SOURCE_LABELS[source] ?? source}
    </span>
  )
}

export function StateBadge({ state }) {
  return <span className={`state state-${state}`}>{STATE_LABELS[state] ?? state}</span>
}
