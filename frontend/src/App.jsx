import { useCallback, useEffect, useRef, useState } from 'react'
import { getStats, listIncidents } from './api.js'
import DetailPanel from './components/DetailPanel.jsx'
import Filters from './components/Filters.jsx'
import IncidentTable from './components/IncidentTable.jsx'
import StatsCards from './components/StatsCards.jsx'
import { EmptyBox, ErrorBox, LoadingBox } from './components/StatusBox.jsx'
import { EMPTY_FILTERS, hasActiveFilter } from './filters.js'
import { useApi, useMediaQuery, usePollingTick } from './useApi.js'

const POLL_MS = 10_000
const PAGE_SIZE = 20
// Must match the overlay breakpoint of .detail in index.css.
const OVERLAY_QUERY = '(max-width: 1099px)'

const timeFmt = new Intl.DateTimeFormat('id-ID', { timeStyle: 'medium' })

export default function App() {
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  const [page, setPage] = useState(1)
  const [selectedId, setSelectedId] = useState(null)
  // Tick value of the last manual refresh, to announce its result once.
  const [manualTick, setManualTick] = useState(null)
  const [tick, refresh] = usePollingTick(POLL_MS)
  const overlay = useMediaQuery(OVERLAY_QUERY)
  const returnFocusTo = useRef(null)

  const query = { ...filters, page, page_size: PAGE_SIZE }
  const queryKey = JSON.stringify(query)
  const list = useApi((signal) => listIncidents(query, signal), `${queryKey}#${tick}`, queryKey)
  const stats = useApi((signal) => getStats(signal), `stats#${tick}`)

  const data = list.data
  const items = Array.isArray(data?.items) ? data.items : []
  const total = data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / (data?.page_size || PAGE_SIZE)))
  const filtered = hasActiveFilter(filters)

  // The result set shrank under the current page (e.g. rows resolved elsewhere):
  // move to the last page that exists. Adjusting state during render is React's
  // recommended pattern for state derived from fetched data.
  const pageGone = Boolean(data) && total > 0 && page > pageCount
  if (pageGone && !list.loading) setPage(pageCount)

  function changeFilters(next) {
    setFilters(next)
    setPage(1)
  }

  const closeDetail = useCallback(() => {
    setSelectedId((id) => {
      returnFocusTo.current = id
      return null
    })
  }, [])

  // After the panel closes, focus the row button that opened it (if still listed).
  useEffect(() => {
    if (selectedId !== null || returnFocusTo.current === null) return
    const id = returnFocusTo.current
    returnFocusTo.current = null
    document.querySelector(`button[data-incident-id="${id}"]`)?.focus()
  }, [selectedId])

  let body
  if (!data && list.loading) {
    body = <LoadingBox>Memuat insiden…</LoadingBox>
  } else if (!data && list.error) {
    body = <ErrorBox title="Insiden tidak dapat dimuat" error={list.error} onRetry={refresh} />
  } else if (pageGone) {
    body = <LoadingBox>Memuat halaman terakhir…</LoadingBox>
  } else if (total === 0) {
    body = filtered ? (
      <EmptyBox title="Tidak ada insiden yang cocok dengan filter.">
        <button type="button" className="btn" onClick={() => changeFilters(EMPTY_FILTERS)}>
          Hapus filter
        </button>
      </EmptyBox>
    ) : (
      <EmptyBox title="Belum ada insiden.">Insiden baru muncul otomatis saat webhook dari aplikasi pesanan diterima.</EmptyBox>
    )
  } else {
    body = <IncidentTable items={items} now={list.at} selectedId={selectedId} onSelect={setSelectedId} />
  }

  const modal = overlay && selectedId !== null
  const announce = manualTick === tick && !list.loading && list.at ? `Daftar diperbarui pukul ${timeFmt.format(list.at)}` : ''

  return (
    <div className={`layout${selectedId !== null ? ' has-detail' : ''}`}>
      {/* While the panel is a modal overlay, everything behind it is inert. */}
      <header className="topbar" inert={modal}>
        <h1>Dasbor Triage Insiden</h1>
        <div className="topbar-meta">
          <span className="muted">
            {list.loading && data ? 'Memperbarui…' : list.at ? `Diperbarui ${timeFmt.format(list.at)}` : ''}
          </span>
          <span role="status" className="visually-hidden">
            {announce}
          </span>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => {
              setManualTick(tick + 1)
              refresh()
            }}
          >
            Muat ulang
          </button>
        </div>
      </header>

      <main className="main" inert={modal}>
        <StatsCards stats={stats.data} error={stats.error} />
        <Filters filters={filters} onChange={changeFilters} />

        {data && list.error && (
          <p className="inline-error" role="alert">
            Gagal memperbarui daftar: {list.error.message}. Menampilkan data terakhir.
          </p>
        )}

        <section aria-label="Daftar insiden" aria-busy={list.loading}>
          {body}
        </section>

        {data && total > 0 && !pageGone && (
          <nav className="pager" aria-label="Paginasi">
            <button type="button" className="btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              Sebelumnya
            </button>
            <span>
              Hal. {page} dari {pageCount} · {total} insiden
            </span>
            <button type="button" className="btn" disabled={page >= pageCount} onClick={() => setPage((p) => p + 1)}>
              Berikutnya
            </button>
          </nav>
        )}
      </main>

      {modal && <div className="backdrop" aria-hidden="true" onClick={closeDetail} />}

      {selectedId !== null && (
        <DetailPanel
          key={selectedId}
          incidentId={selectedId}
          tick={tick}
          modal={modal}
          onClose={closeDetail}
          onChanged={refresh}
        />
      )}
    </div>
  )
}
