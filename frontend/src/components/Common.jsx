import { useEffect, useRef, useState, Component } from 'react'
import { AlertCircle, ImageOff, X } from 'lucide-react'
import { safeUrl } from '../api/catalog.js'

export const fmt = (value) =>
  Number.isFinite(value) ? value.toLocaleString('uk-UA', { maximumFractionDigits: 2 }) : '—'
export const time = (value) =>
  value && !isNaN(Date.parse(value)) ? new Date(value).toLocaleTimeString('uk-UA') : '—'
export const label = (value) =>
  typeof value === 'string' || Number.isFinite(value) ? String(value) : '—'

export function usePoll(read, delay = 1000) {
  const [state, setState] = useState({})
  useEffect(() => {
    let timer
    const controller = new AbortController()
    async function refresh() {
      try {
        const data = await read(controller.signal)
        if (!controller.signal.aborted) setState({ data, updated: new Date().toISOString() })
      } catch (e) {
        if (!controller.signal.aborted) setState((s) => ({ ...s, error: e.message }))
      }
      if (!controller.signal.aborted) timer = setTimeout(refresh, delay)
    }
    refresh()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [read, delay])
  return state
}
export function Notice({ children, retry }) {
  return (
    <div className="notice" role="status">
      <AlertCircle size={18} />
      <div>{children}</div>
      {retry && <button onClick={retry}>Повторити</button>}
    </div>
  )
}
export function Freshness({ state }) {
  return (
    <>
      {state.error && (
        <Notice>
          {state.error} {state.updated ? 'Показано останні відомі дані.' : ''} Повторюємо автоматично.
        </Notice>
      )}
      {state.updated && (
        <small>
          Оновлено о {time(state.updated)}
          {state.error ? ' · застарілі дані' : ''}
        </small>
      )}
      {!state.updated && !state.error && <small role="status">Завантаження…</small>}
      {state.data?.partial && <Notice>Частина даних недоступна.</Notice>}
      {Array.isArray(state.data?.warnings) &&
        state.data.warnings.map((w, i) => <Notice key={i}>{label(w)}</Notice>)}
    </>
  )
}
export function Picture({ art }) {
  const [failed, setFailed] = useState(false)
  const url = safeUrl(art.image_url)
  return url && !failed ? (
    <img
      src={url}
      style={{ objectPosition: 'center ' + (art.focus || 'center') }}
      alt={art.title}
      onError={() => setFailed(true)}
    />
  ) : (
    <span className="no-picture">
      <ImageOff size={29} strokeWidth={1.4} />
      Без зображення
    </span>
  )
}
export function Dialog({ title, onClose, children, wide = false }) {
  const ref = useRef(null)
  useEffect(() => {
    const el = ref.current
    el.showModal()
    return () => el.close()
  }, [])
  return (
    <dialog
      className={wide ? 'wide' : ''}
      ref={ref}
      aria-label={title}
      onCancel={onClose}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="dialog-body">
        <div className="row between">
          <h2>{title}</h2>
          <button className="icon" aria-label="Закрити" onClick={onClose}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
export class Boundary extends Component {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    if (this.state.failed)
      return (
        <Notice retry={() => this.setState({ failed: false })}>
          Цей розділ не вдалося показати. Перевірте формат даних.
        </Notice>
      )
    return this.props.children
  }
}
