import { useEffect, useRef, useState } from 'react'
import { getIncident, retriageIncident, updateIncidentState } from '../api.js'
import {
  CATEGORY_LABELS,
  ORDER_STATUS_LABELS,
  SENTIMENT_LABELS,
  SOURCE_EXPLANATIONS,
  SOURCE_LABELS,
  STATE_LABELS,
  formatConfidence,
  formatDateTime,
  label,
} from '../labels.js'
import { useApi } from '../useApi.js'
import { PriorityBadge, SourceLabel, StateBadge } from './Badges.jsx'
import { ErrorBox, LoadingBox } from './StatusBox.jsx'

// Triage runs in a background task on the server. While it is pending the panel
// refetches only its own incident every FAST_POLL_MS (paused while the tab is
// hidden), for at most FAST_POLL_MAX rounds; list and stats refresh once at the end.
const FAST_POLL_MS = 2500
const FAST_POLL_MAX = 24
const FAST_POLL_LIMIT_S = Math.round((FAST_POLL_MS * FAST_POLL_MAX) / 1000)

// Allowed transitions, mirroring backend/app/services/incidents.py (the server
// still decides; a 409 from a race is shown as an action error).
const CAN_ACKNOWLEDGE = ['triaged', 'needs_review']
const CAN_RESOLVE = ['triaged', 'needs_review', 'acknowledged']

const RESULT_FIELDS = [
  'priority',
  'category',
  'sentiment',
  'summary',
  'suggested_action',
  'requires_human',
  'confidence',
  'triage_source',
]
const resultOf = (inc) => JSON.stringify(RESULT_FIELDS.map((f) => inc?.[f] ?? null))

// Finished once `triage_runs` grows (counts fallbacks that keep the old result).
// Without it: state left `received`, or triaged_at/triage_error changed; FAST_POLL_MAX covers the rest.
function retriageFinished(inc, before) {
  if (typeof inc?.triage_runs === 'number' && typeof before.runs === 'number') return inc.triage_runs > before.runs
  if (before.resetToReceived) return inc?.state !== 'received'
  return inc?.triaged_at !== before.triagedAt || inc?.triage_error !== before.triageError
}

const FOCUSABLE = 'button:not([disabled]), [href], summary, select, input, textarea, [tabindex]:not([tabindex="-1"])'

// Mount with key={incidentId} so local state resets when the selection changes.
// `modal`: the panel is a full-screen overlay (narrow screens); App makes the
// rest of the page inert, this component traps Tab inside the panel.
export default function DetailPanel({ incidentId, tick, modal, onClose, onChanged }) {
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState(null)
  const [actionError, setActionError] = useState(null)
  const [notice, setNotice] = useState(null)
  // Snapshot taken when a retriage was accepted; null = none in this panel.
  const [retriage, setRetriage] = useState(null)
  const [fastPolls, setFastPolls] = useState(0)
  const panelRef = useRef(null)
  const headingRef = useRef(null)
  const busyRef = useRef(false)
  const refocusRef = useRef(false)
  const onCloseRef = useRef(onClose)
  const wasWaitingRef = useRef(false)

  const detail = useApi((signal) => getIncident(incidentId, signal), `${incidentId}:${tick}:${reload}`, incidentId)
  const inc = detail.data
  const mutateDetail = detail.mutate

  const pending = inc?.state === 'received'
  const timedOut = fastPolls >= FAST_POLL_MAX
  const retriageDone = Boolean(retriage && inc && retriageFinished(inc, retriage))
  const retriageRunning = Boolean(retriage) && !retriageDone && !timedOut
  const waiting = (pending || (Boolean(retriage) && !retriageDone)) && !timedOut

  useEffect(() => {
    onCloseRef.current = onClose
  })

  // Focus the heading on open; Escape closes from anywhere while mounted.
  useEffect(() => {
    headingRef.current?.focus()
    const onKey = (e) => {
      if (e.key === 'Escape') onCloseRef.current()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  // An action can disable the button that had focus; keep focus in the panel.
  useEffect(() => {
    if (!refocusRef.current || busy !== null) return
    refocusRef.current = false
    const active = document.activeElement
    if (!active || active === document.body || active.disabled) headingRef.current?.focus()
  })

  // Fast refresh of this incident only while triage is pending.
  useEffect(() => {
    if (!waiting) return undefined
    const id = setInterval(() => {
      if (document.hidden) return
      setFastPolls((n) => n + 1)
      setReload((r) => r + 1)
    }, FAST_POLL_MS)
    return () => clearInterval(id)
  }, [waiting])

  // When waiting ends (result written or limit reached), refresh list and stats once.
  useEffect(() => {
    if (wasWaitingRef.current && !waiting) onChanged()
    wasWaitingRef.current = waiting
  }, [waiting, onChanged])

  async function run(kind, action) {
    if (busyRef.current) return // no double submit while a request is in flight
    busyRef.current = true
    refocusRef.current = true
    setBusy(kind)
    setActionError(null)
    setNotice(null)
    try {
      const before = inc
      const updated = await action()
      mutateDetail(updated) // show the server's answer at once; buttons follow the new state
      if (kind === 'retriage') {
        setRetriage({
          runs: before?.triage_runs,
          triagedAt: before?.triaged_at ?? null,
          triageError: before?.triage_error ?? null,
          resetToReceived: updated.state === 'received',
          result: resultOf(before),
        })
        setFastPolls(0)
      } else {
        setRetriage(null)
        setNotice(`Status insiden diubah menjadi "${label(STATE_LABELS, updated.state)}".`)
      }
    } catch (err) {
      setActionError(err)
    } finally {
      busyRef.current = false
      setBusy(null)
      onChanged() // list and stats; after a 409 this also reloads the current state
    }
  }

  // Keep Tab inside the panel while it is a modal overlay.
  function trapTab(e) {
    if (!modal || e.key !== 'Tab' || !panelRef.current) return
    const nodes = [...panelRef.current.querySelectorAll(FOCUSABLE)].filter((n) => n.offsetParent !== null)
    if (nodes.length === 0) return
    const first = nodes[0]
    const last = nodes[nodes.length - 1]
    if (e.shiftKey && (document.activeElement === first || document.activeElement === headingRef.current)) {
      e.preventDefault()
      last.focus()
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault()
      first.focus()
    }
  }

  const state = inc?.state
  const hasResult = Boolean(inc?.triaged_at)
  let actionHint = null
  if (state === 'received') actionHint = 'Tandai ditangani/selesai tersedia setelah triage selesai.'
  else if (state === 'resolved') actionHint = 'Insiden sudah selesai; status tidak dapat diubah dan tidak dapat ditriage ulang.'

  let retriageNotice = null
  if (retriage) {
    if (retriageDone) {
      retriageNotice =
        resultOf(inc) === retriage.result
          ? 'Triage ulang selesai; hasil tidak berubah.'
          : 'Triage ulang selesai. Hasil di bawah sudah diperbarui.'
    } else if (timedOut) {
      retriageNotice = `Triage ulang belum selesai setelah ${FAST_POLL_LIMIT_S} detik. Panel tetap diperbarui setiap 10 detik; Anda dapat mencoba lagi.`
    } else {
      retriageNotice = 'Triage ulang sedang berjalan. Panel diperbarui otomatis.'
    }
  }

  // While busy, buttons are aria-disabled (not disabled) so the clicked one keeps focus.
  const busyProps = busy !== null ? { 'aria-disabled': true } : {}

  return (
    <aside
      ref={panelRef}
      className="detail"
      aria-labelledby="detail-title"
      role={modal ? 'dialog' : undefined}
      aria-modal={modal ? true : undefined}
      onKeyDown={trapTab}
    >
      <header className="detail-head">
        <h2 id="detail-title" ref={headingRef} tabIndex={-1}>
          Insiden #{incidentId}
          {inc && <span className="detail-order"> · Pesanan #{inc.order_id}</span>}
        </h2>
        <button type="button" className="btn btn-ghost" onClick={onClose}>
          Tutup
        </button>
      </header>

      {!inc && detail.loading && <LoadingBox>Memuat detail…</LoadingBox>}
      {!inc && !detail.loading && detail.error && (
        <ErrorBox title="Detail tidak dapat dimuat" error={detail.error} onRetry={() => setReload((r) => r + 1)} />
      )}

      {inc && (
        <div className="detail-body">
          {detail.error && (
            <p className="inline-error" role="alert">
              Gagal memperbarui detail: {detail.error.message}
            </p>
          )}

          <div className="detail-badges">
            {inc.priority && <PriorityBadge priority={inc.priority} />}
            <StateBadge state={inc.state} />
            {inc.triage_source && <SourceLabel source={inc.triage_source} />}
            {inc.requires_human && inc.triage_source === 'llm' && <span className="flag">Perlu agen</span>}
          </div>

          <div className="actions" role="group" aria-label="Tindakan">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!CAN_ACKNOWLEDGE.includes(state)}
              {...busyProps}
              onClick={() => run('acknowledged', () => updateIncidentState(inc.id, 'acknowledged'))}
            >
              {busy === 'acknowledged' ? 'Menyimpan…' : 'Tandai ditangani'}
            </button>
            <button
              type="button"
              className="btn"
              disabled={!CAN_RESOLVE.includes(state)}
              {...busyProps}
              onClick={() => run('resolved', () => updateIncidentState(inc.id, 'resolved'))}
            >
              {busy === 'resolved' ? 'Menyimpan…' : 'Tandai selesai'}
            </button>
            <button
              type="button"
              className="btn"
              disabled={state === 'resolved' || retriageRunning}
              {...busyProps}
              onClick={() => run('retriage', () => retriageIncident(inc.id))}
            >
              {busy === 'retriage' ? 'Memproses…' : 'Triage ulang'}
            </button>
          </div>
          {actionHint && <p className="hint">{actionHint}</p>}
          {actionError && (
            <p className="inline-error" role="alert">
              Tindakan gagal: {actionError.message}
            </p>
          )}
          {(retriageNotice || notice) && (
            <p className="inline-notice" role="status">
              {retriageNotice ?? notice}
            </p>
          )}

          {pending && (
            <p className="pending-note">
              {hasResult
                ? 'Triage baru sedang berjalan. Hasil di bawah adalah hasil triage sebelumnya.'
                : 'Hasil triage belum tersedia; panel ini diperbarui otomatis.'}
            </p>
          )}

          {hasResult && (
            <div className={`result-group${pending ? ' stale' : ''}`}>
              <section className="detail-section">
                <h3>Ringkasan</h3>
                <p>{inc.summary || '–'}</p>
              </section>
              <section className="detail-section">
                <h3>Saran tindakan</h3>
                <p>{inc.suggested_action || '–'}</p>
                <p className="hint">Saran untuk agen CS, tidak dikirim ke pelanggan.</p>
              </section>
              <dl className="kv">
                <dt>Kategori</dt>
                <dd>{label(CATEGORY_LABELS, inc.category)}</dd>
                <dt>Sentimen</dt>
                <dd>{label(SENTIMENT_LABELS, inc.sentiment)}</dd>
                <dt>Tingkat keyakinan</dt>
                <dd>{formatConfidence(inc.confidence)}</dd>
                <dt>Sumber triage</dt>
                <dd>
                  {label(SOURCE_LABELS, inc.triage_source)}
                  {SOURCE_EXPLANATIONS[inc.triage_source] && (
                    <span className="muted">: {SOURCE_EXPLANATIONS[inc.triage_source]}</span>
                  )}
                </dd>
                <dt>Ditriage</dt>
                <dd>{formatDateTime(inc.triaged_at)}</dd>
              </dl>
            </div>
          )}

          {inc.triage_error && (
            <section className="triage-error" aria-labelledby="triage-error-title">
              <h3 id="triage-error-title">Kesalahan triage</h3>
              <pre>{inc.triage_error}</pre>
            </section>
          )}

          <section className="detail-section">
            <h3>Data pesanan</h3>
            <dl className="kv">
              <dt>Status pesanan</dt>
              <dd>
                {inc.previous_status ? `${label(ORDER_STATUS_LABELS, inc.previous_status)} → ` : ''}
                {label(ORDER_STATUS_LABELS, inc.status)}
              </dd>
              <dt>Pesan pelanggan</dt>
              <dd>{inc.message || '–'}</dd>
              <dt>Telepon</dt>
              <dd className="mono">{inc.customer_phone_masked}</dd>
              <dt>Sumber event</dt>
              <dd>{inc.source}</dd>
              <dt>ID event</dt>
              <dd className="mono break">{inc.event_id}</dd>
              <dt>Terjadi</dt>
              <dd>{formatDateTime(inc.occurred_at)}</dd>
              <dt>Diterima</dt>
              <dd>{formatDateTime(inc.created_at)}</dd>
            </dl>
          </section>

          {inc.raw_payload && (
            <details className="raw">
              <summary>Payload mentah</summary>
              <pre>{JSON.stringify(inc.raw_payload, null, 2)}</pre>
            </details>
          )}
        </div>
      )}
    </aside>
  )
}
