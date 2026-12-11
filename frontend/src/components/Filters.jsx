import { EMPTY_FILTERS, hasActiveFilter } from '../filters.js'
import { CATEGORY_LABELS, PRIORITY_LABELS, SOURCE_LABELS, STATE_LABELS } from '../labels.js'

const FIELDS = [
  { name: 'priority', label: 'Prioritas', options: PRIORITY_LABELS },
  { name: 'category', label: 'Kategori', options: CATEGORY_LABELS },
  { name: 'state', label: 'Status insiden', options: STATE_LABELS },
  { name: 'triage_source', label: 'Sumber triage', options: SOURCE_LABELS },
]

export default function Filters({ filters, onChange }) {
  return (
    <form className="filters" aria-label="Filter insiden" onSubmit={(e) => e.preventDefault()}>
      {FIELDS.map((field) => (
        <label key={field.name} className="filter">
          <span>{field.label}</span>
          <select
            value={filters[field.name]}
            onChange={(e) => onChange({ ...filters, [field.name]: e.target.value })}
          >
            <option value="">Semua</option>
            {Object.entries(field.options).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        </label>
      ))}
      <button
        type="button"
        className="btn btn-ghost"
        onClick={() => onChange(EMPTY_FILTERS)}
        disabled={!hasActiveFilter(filters)}
      >
        Hapus filter
      </button>
    </form>
  )
}
