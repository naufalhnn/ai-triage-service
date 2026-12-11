// Filter state shared by App and the Filters component.
export const EMPTY_FILTERS = { priority: '', category: '', state: '', triage_source: '' }

export const hasActiveFilter = (filters) => Object.values(filters).some(Boolean)
