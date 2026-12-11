// Single fetch wrapper for the dashboard API (PRD §5 F6). Relative base so the
// same build works behind the Vite dev proxy and behind nginx in Docker.
import { STATE_LABELS, label } from './labels.js'

const BASE = '/api'

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

// FastAPI returns `detail` as a string, or as a list of validation errors.
function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((e) => {
        const loc = Array.isArray(e?.loc) ? e.loc.filter((p) => p !== 'body' && p !== 'query').join('.') : ''
        const msg = e?.msg ?? JSON.stringify(e)
        return loc ? `${loc}: ${msg}` : msg
      })
      .join('; ')
  }
  return JSON.stringify(detail)
}

const NETWORK_ERROR = 'Tidak dapat terhubung ke server'

const stateName = (value) => `"${label(STATE_LABELS, value)}"`

// Known 403/404/409 details from the backend (api/incidents.py, services/incidents.py,
// services/csrf.py) mixed English and raw enum values. Anything not matched here is
// shown as the server sent it.
const KNOWN_DETAILS = [
  [409, /^incident belum ditriage/, () => 'Insiden belum selesai ditriage; tunggu hasil triage sebelum mengubah status.'],
  [409, /^incident sudah berstatus (\w+)$/, (m) => `Status insiden sudah ${stateName(m[1])}.`],
  [409, /^incident sudah resolved; state tidak dapat diubah/, () => 'Insiden sudah selesai; status tidak dapat diubah lagi.'],
  [409, /^incident sudah resolved; tidak dapat ditriage ulang/, () => 'Insiden sudah selesai; tidak dapat ditriage ulang.'],
  [409, /^state tidak dapat diubah dari (\w+) ke (\w+)$/, (m) => `Status insiden tidak dapat diubah dari ${stateName(m[1])} ke ${stateName(m[2])}.`],
  [404, /^incident not found$/, () => 'Insiden tidak ditemukan.'],
  [403, /^missing X-Requested-With header$/, () => 'Permintaan ditolak server (403): header keamanan tidak ada.'],
  [403, /^origin not allowed$/, () => 'Permintaan ditolak server (403): asal halaman tidak diizinkan.'],
]

function userMessage(status, detail) {
  for (const [code, pattern, text] of KNOWN_DETAILS) {
    const m = status === code ? pattern.exec(detail) : null
    if (m) return text(m)
  }
  return detail
}

// `validate(data)` returns true when a 2xx body has the expected shape.
export async function request(path, { method = 'GET', body, signal, validate } = {}) {
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  // State-changing calls carry this header; the backend refuses them without it (CSRF guard).
  if (method !== 'GET') headers['X-Requested-With'] = 'XMLHttpRequest'

  let res
  let text
  try {
    res = await fetch(BASE + path, {
      method,
      signal,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    text = await res.text()
  } catch (err) {
    if (err?.name === 'AbortError') throw err
    throw new ApiError(NETWORK_ERROR, res?.status ?? 0)
  }

  let data = null
  let parsed = false
  if (text) {
    try {
      data = JSON.parse(text)
      parsed = true
    } catch {
      data = null
    }
  }

  if (!res.ok) {
    const detail = formatDetail(data?.detail)
    // 502/503/504 without a JSON body come from the proxy (Vite or nginx) when the backend is down.
    const fallback = [502, 503, 504].includes(res.status)
      ? `Backend tidak dapat dihubungi (HTTP ${res.status})`
      : `Server mengembalikan HTTP ${res.status}`
    throw new ApiError(detail ? userMessage(res.status, detail) : fallback, res.status)
  }
  // A 2xx that is not the API's JSON (e.g. the SPA's index.html when /api is not proxied).
  if (!parsed || (validate && !validate(data))) {
    throw new ApiError(`Respons server tidak valid (HTTP ${res.status}, bukan data API)`, res.status)
  }
  return data
}

function toQuery(params) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== '' && value !== null && value !== undefined) qs.set(key, String(value))
  }
  const s = qs.toString()
  return s ? `?${s}` : ''
}

const isObject = (d) => d !== null && typeof d === 'object' && !Array.isArray(d)
const isPage = (d) => isObject(d) && Array.isArray(d.items) && Number.isInteger(d.total)
const isIncident = (d) => isObject(d) && Number.isInteger(d.id) && typeof d.state === 'string'
const isStats = (d) => isObject(d) && Number.isInteger(d.total) && isObject(d.by_priority)

export const listIncidents = (params, signal) =>
  request(`/incidents${toQuery(params)}`, { signal, validate: isPage })
export const getIncident = (id, signal) => request(`/incidents/${id}`, { signal, validate: isIncident })
export const updateIncidentState = (id, state) =>
  request(`/incidents/${id}`, { method: 'PATCH', body: { state }, validate: isIncident })
export const retriageIncident = (id) =>
  request(`/incidents/${id}/retriage`, { method: 'POST', validate: isIncident })
export const getStats = (signal) => request('/stats', { signal, validate: isStats })
