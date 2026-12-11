// Shared loading / empty / error block for any panel.
export function LoadingBox({ children = 'Memuat…' }) {
  return (
    <div className="status-box" role="status">
      <span className="spinner" aria-hidden="true" />
      {children}
    </div>
  )
}

export function ErrorBox({ title, error, onRetry }) {
  return (
    <div className="status-box status-error" role="alert">
      <div>
        <strong>{title}</strong>
        <div className="status-detail">{error?.message ?? String(error)}</div>
      </div>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Coba lagi
        </button>
      )}
    </div>
  )
}

export function EmptyBox({ title, children }) {
  return (
    <div className="status-box status-empty" role="status">
      <div>
        <strong>{title}</strong>
        {children && <div className="status-detail">{children}</div>}
      </div>
    </div>
  )
}
