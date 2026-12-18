import { useEffect, useRef, useState } from 'react'
import { Search, Pause, Play } from 'lucide-react'
import { base, streamEnabled, logs, setLevel, simulated } from '../api/client'
import { levels } from '../api/demo'
import { Freshness, time, label } from '../components/Common'

function useLogs(filter, text) {
  const [state, set] = useState({ items: [] })
  const level = simulated ? '' : filter
  const q = simulated ? '' : text.trim().slice(0, 100)
  useEffect(() => {
    const ctrl = new AbortController()
    let timer, source, connected = false
    const filters = {...(level ? {level} : {}), ...(q ? {q} : {})}
    set(prev => ({items: [], level: prev.level}))
    function fail(error) {
      if (!ctrl.signal.aborted) set(prev => ({...prev, error}))
    }
    function merge(a, b) {
      const entries = new Map()
      for (const item of [...a, ...b].filter(Boolean)) {
        entries.set(JSON.stringify([item.timestamp, item.level, item.source, item.message]), item)
      }
      return [...entries.values()].sort((x, y) => Date.parse(x.timestamp) - Date.parse(y.timestamp)).slice(-300)
    }
    async function poll() {
      try {
        const data = await logs(ctrl.signal, filters)
        if (!ctrl.signal.aborted) set(prev => ({
          items: connected ? merge(data.items, prev.items) : data.items.filter(Boolean).slice(-300),
          level: data.level ?? prev.level,
          transport: simulated ? 'Симулятор' : connected ? 'SSE + HTTP' : 'HTTP',
          updated: new Date().toISOString(),
        }))
      } catch(e) { fail(e.message) }
      if (!ctrl.signal.aborted) timer = setTimeout(poll, connected ? 3000 : 1500)
    }
    if (streamEnabled && window.EventSource) {
      source = new EventSource(base + '/logs/stream?' + new URLSearchParams(filters))
      source.onopen = () => {
        connected = true
        if (!ctrl.signal.aborted) set(p => ({...p, transport: 'SSE + HTTP'}))
      }
      source.onmessage = e => {
        try {
          if (ctrl.signal.aborted) return
          const item = JSON.parse(e.data)
          if (typeof item?.message !== 'string') throw new Error()
          set(p => ({...p, items: merge(p.items, [item]), error: '', updated: new Date().toISOString()}))
        } catch { fail('Неправильний запис SSE.') }
      }
      source.onerror = () => {
        connected = false
        // Continue HTTP snapshots; reconnect only on reopening the section.
        source.close()
      }
    }
    poll()
    return () => {
      ctrl.abort()
      clearTimeout(timer)
      source?.close()
    }
  }, [level, q])
  return state
}
export default function Logs() {
  const [auto, setAuto] = useState(true)
  const [text, setText] = useState('')
  const [filter, setFilter] = useState('')
  const state = useLogs(filter, text)
  const [choice, setChoice] = useState('')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)
  const output = useRef(null)
  const controller = useRef()
  useEffect(() => () => controller.current?.abort(), [])
  const shown = state.items.filter(
    (item) =>
      (!filter || filter.split(',').includes(item.level)) &&
      [item.source, item.message].join(' ').toLowerCase().includes(text.trim().toLowerCase()),
  )
  useEffect(() => {
    if (auto && output.current) output.current.scrollTop = output.current.scrollHeight
  }, [auto, state.items, text, filter])
  async function save() {
    const ctrl = new AbortController()
    controller.current = ctrl
    setBusy(true)
    setFeedback('')
    try {
      const result = await setLevel(choice, ctrl.signal)
      if (ctrl.signal.aborted) return
      setFeedback(
        result.level === choice ? 'Підтверджено рівень ' + choice : 'Зміну рівня не підтверджено.',
      )
    } catch (e) {
      if (!ctrl.signal.aborted) setFeedback(e.message)
    } finally {
      if (!ctrl.signal.aborted) setBusy(false)
    }
  }
  return (
    <>
      <h1 className="heading">Сервісні логи</h1>
      <Freshness state={state} />
      <p className="muted">
        {simulated
          ? 'Події локальної моделі. Запустіть генератор, щоб додати записи.'
          : 'Останні 300 повідомлень за серверним фільтром.'}
      </p>
      <div className="panel">
        <div className="row command">
          <label>
            {simulated ? 'Рівень симулятора' : 'Рівень сервера'}
            <select
              value={choice}
              onChange={(e) => {
                setChoice(e.target.value)
                setFeedback('')
              }}
            >
              <option value="">Вибрати рівень</option>
              {levels.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <button className="primary" disabled={busy || !choice} onClick={save}>
            Застосувати
          </button>
          <small role="status">{feedback || 'Поточний рівень · ' + label(state.level)}</small>
        </div>
      </div>
      <div className="panel">
        <div className="row command">
          <div className="search">
            <Search size={19} />
            <input
              type="search"
              placeholder="Повідомлення або джерело…"
              aria-label="Пошук у логах"
              maxLength={100}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </div>
          <select value={filter} aria-label="Фільтр рівня" onChange={(e) => setFilter(e.target.value)}>
            <option value="">Усі рівні</option>
            <option value="WARNING,ERROR">WARNING + ERROR</option>
            {levels.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
          <button aria-pressed={auto} onClick={() => setAuto(!auto)}>
            {auto ? <Pause size={16} /> : <Play size={16} />}Автопрокрутка
          </button>
        </div>
        <div className="row between">
          <small>
            Показано {shown.length} із {state.items.length}
          </small>
          <small>{state.transport}</small>
        </div>
        <div className="logbox" ref={output} tabIndex="0" aria-label="Повідомлення журналу">
          {shown.map((item, i) => (
            <div className="entry" key={i}>
              <time title={label(item.timestamp)}>{time(item.timestamp)}</time>
              <b className={label(item.level)}>{label(item.level)}</b>
              <span>{label(item.source)}</span>
              <span>{label(item.message)}</span>
            </div>
          ))}
          {!shown.length && (
            <p>
              {state.error
                ? 'Журнал недоступний.'
                : state.items.length
                  ? 'Збігів немає.'
                  : 'Очікуємо повідомлення…'}
            </p>
          )}
        </div>
      </div>
    </>
  )
}
