import { useEffect, useState, useRef } from 'react'
import { Play, Square, Activity, Database, Server, Layers } from 'lucide-react'
import { stats, command, minRate, maxRate, status, simulated } from '../api/client'
import { usePoll, Freshness, Notice, fmt, label, Boundary } from '../components/Common'

function Metric({ title, value, unit }) {
  return (
    <div className="metric">
      <small>{title}</small>
      <strong>
        {fmt(value)} {Number.isFinite(value) && <small>{unit}</small>}
      </strong>
    </div>
  )
}
function Generator({ state, onRate, target = 'generator' }) {
  const reader = target === 'reader'
  const s = state.data
  const [value, setValue] = useState(null)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [failure, setFailure] = useState('')
  const request = useRef()
  useEffect(() => () => request.current?.abort(), [])
  const min = reader ? 1 : (s?.generator_min_rate ?? minRate)
  const max = reader ? 500 : (s?.generator_max_rate ?? maxRate)
  const rate =
    value === null
      ? (reader ? (s?.reader_rate ?? 10) : (s?.configured_rate ?? s?.generator_rate ?? Math.min(max, Math.max(min, 100))))
      : value
  const running = s?.[target + '_running']
  const unit = reader ? 'зап/с' : 'док/с'
  const ready = s && !state.error && !busy && typeof running === 'boolean'
  async function send(action) {
    if (!ready) return
    setBusy(true)
    setFeedback('')
    setFailure('')
    const ctrl = new AbortController()
    request.current = ctrl
    try {
      const result = await command(action, Number(rate), ctrl.signal, target)
      if (ctrl.signal.aborted) return
      if (action === 'rate') {
        setValue(String(result.rate))
        onRate?.(result.rate)
        setFeedback('Підтверджено ' + fmt(result.rate) + ' ' + unit)
      } else setFeedback(result.running ? 'Запуск підтверджено' : 'Зупинку підтверджено')
    } catch (e) {
      if (!ctrl.signal.aborted) setFailure(e.message)
    } finally {
      if (!ctrl.signal.aborted) setBusy(false)
    }
  }
  return (
    <div className="panel">
      <div className="row between">
        <h2>{reader ? 'Фоновий читач' : 'Генератор'}</h2>
        <span className={'tag ' + (!state.error && running ? 'green' : '')}>
          {!s || state.error ? 'Стан невідомий' : running ? 'Працює' : 'Зупинено'}
        </span>
      </div>
      <form
        className="rate"
        onSubmit={(e) => {
          e.preventDefault()
          send('rate')
        }}
      >
        <label>
          Швидкість, {unit}
          <input
            type="number"
            required
            min={min}
            max={max}
            value={rate}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <div>
          <input
            aria-label={reader ? 'Регулятор швидкості читача' : 'Регулятор швидкості'}
            type="range"
            min={min}
            max={max}
            value={rate || min}
            onChange={(e) => setValue(e.target.value)}
          />
          <div className="row between">
            <small>{min}</small>
            <small>{max}</small>
          </div>
        </div>
        <button disabled={!ready}>Застосувати</button>
        <button
          type="button"
          className="primary"
          disabled={!ready || running}
          onClick={() => send('start')}
        >
          <Play size={16} />
          Запустити
        </button>
        <button type="button" disabled={!ready || !running} onClick={() => send('stop')}>
          <Square size={15} />
          Зупинити
        </button>
      </form>
      {failure && <Notice>{failure}</Notice>}
      <small role="status">{busy ? 'Передаємо команду…' : feedback}</small>
    </div>
  )
}
function Graph({ points, field, name, unit }) {
  const valid = points.map((p) => p[field]).filter(Number.isFinite)
  const max = Math.max(1, ...valid)
  let path = ''
  points.forEach((p, i) => {
    if (!Number.isFinite(p[field])) return
    const x = 10 + 480 * (points.length === 1 ? 1 : i / (points.length - 1))
    const y = 132 - (p[field] / max) * 119
    path += (Number.isFinite(points[i - 1]?.[field]) ? 'L' : 'M') + x + ' ' + y + ' '
  })
  return (
    <div className="panel">
      <h3>{name}</h3>
      <strong>
        {fmt(points.at(-1)?.[field])} {unit}
      </strong>
      {valid.length ? (
        <>
          <svg viewBox="0 0 500 148" className="graph" role="img" aria-label={name}>
            {[13, 53, 93, 132].map((y) => (
              <path key={y} d={'M10 ' + y + 'H490'} stroke="#dedfd8" strokeDasharray="5 4" />
            ))}
            <path d={path} stroke="currentColor" strokeWidth="3" fill="none" strokeLinejoin="round" />
            {Number.isFinite(points.at(-1)?.[field]) && (
              <circle cx="490" cy={132 - (points.at(-1)[field] / max) * 119} r="4" fill="currentColor" />
            )}
          </svg>
          <small>
            Вимірювань · {valid.length} · максимум {fmt(Math.max(...valid))}
          </small>
        </>
      ) : (
        <p>Немає вимірювань</p>
      )}
    </div>
  )
}
export function Monitor() {
  const state = usePoll(stats)
  const [lastRate, setLastRate] = useState(null)
  const s = state.data || {}
  const [points, setPoints] = useState([])
  useEffect(() => {
    if (state.updated || state.error)
      setPoints((prev) => [...prev.slice(-59), state.error ? {} : state.data])
  }, [state])
  const memory = s.storage_mode === 'memory' || s.storage_mode === 'in_memory'
  const dbConfirmed = s.storage_mode === 'real' || s.storage_mode === 'mongodb'
  return (
    <>
      <div className="row between heading monitor-title">
        <h1>Моніторинг</h1>
        <Freshness state={state} />
      </div>
      <p className="muted">
        {simulated
          ? 'Локальна симуляція. Пропускна здатність моделі — 1 000 док/с. Для перевірки сповільнення задайте 3 000 док/с. Дані не пишуться в БД.'
          : memory
            ? 'Бекенд використовує оперативну пам’ять.'
            : dbConfirmed
              ? 'Сховище за даними API — MongoDB.'
              : 'Тип сховища не підтверджено API.'}
      </p>
      <Generator state={state} onRate={setLastRate} />
      {!simulated && typeof s.reader_running === 'boolean' && <Generator state={state} target="reader" />}
      <div className="metrics five panel">
        <Metric title="Згенеровано" value={s.generated} />
        <Metric title="Успішно записано" value={s.saved} />
        <Metric title={dbConfirmed ? 'У базі даних' : 'У сховищі'} value={s.stored_in_db} />
        <Metric title="Запис, док/с" value={s.write_rps} />
        <Metric title="Читання, зап/с" value={s.read_rps} />
      </div>

      <div className="panel queue">
        <div className="row between">
          <h2>Черга запису</h2>
          <b>
            Backpressure ·{' '}
            {state.error
              ? 'невідомо'
              : s.backpressure_active === true
                ? 'активний'
                : s.backpressure_active === false
                  ? 'вимкнений'
                  : 'немає даних'}
          </b>
        </div>
        <p>
          {fmt(s.queue_size)} із {fmt(s.queue_capacity)} документів · {fmt(s.queue_fill_percent)} %
        </p>
        {Number.isFinite(s.queue_fill_percent) && (
          <progress aria-label="Заповнення черги" max="100" value={s.queue_fill_percent} />
        )}
        <div className="metrics five">
          <Metric
            title={s.configured_rate == null ? 'Остання команда' : 'Задано'}
            value={s.configured_rate ?? lastRate}
            unit="док/с"
          />
          <Metric title="Поточна швидкість генератора" value={s.generator_rate} unit="док/с" />
          <Metric title="Невдалих пакетів" value={s.failed_batches} />
          <Metric title="Повторні спроби" value={s.retry_count} />
          <Metric title="Очікують відновлення" value={s.pending_records} />
          {!simulated && <Metric title="Втрачені записи" value={s.lost_records} />}
        </div>
      </div>
      <div className="pair">
        <Graph points={points} field="write_rps" name="Швидкість запису" unit="док/с" />
        {points.some((p) => Number.isFinite(p.read_rps)) ? (
          <Graph points={points} field="read_rps" name="Швидкість читання" unit="зап/с" />
        ) : (
          <Graph points={points} field="queue_fill_percent" name="Заповнення черги" unit="%" />
        )}
      </div>
      <small>Риска означає, що показник недоступний.</small>
    </>
  )
}
const statuses = {
  online: 'Доступний',
  healthy: 'Доступний',
  up: 'Доступний',
  ok: 'Доступний',
  offline: 'Недоступний',
  down: 'Недоступний',
  unavailable: 'Недоступний',
  degraded: 'Обмежено',
  simulated: 'Симуляція',
  memory: 'У пам’яті',
}
function Status({ value, stale }) {
  const v = stale ? '' : String(value).toLowerCase()
  return (
    <span
      className={
        'tag ' +
        (['ok', 'online', 'up', 'healthy'].includes(v)
          ? 'green'
          : ['offline', 'down', 'unavailable'].includes(v)
            ? 'bad'
            : '')
      }
    >
      {statuses[v] || 'Невідомо'}
    </span>
  )
}
export function System() {
  const state = usePoll(status, 2000)
  const data = state.data || {}
  const cache = data.cache || data
  const shards = Array.isArray(data.shards) ? data.shards.filter(Boolean) : []
  return (
    <>
      <h1 className="heading">Бази даних</h1>
      <Freshness state={state} />
      <p className="muted">
        {simulated
          ? 'Симуляція розподіляє умовні записи порівну між трьома шардами. Реальний кластер не опитується.'
          : 'Показники оновлюються кожні дві секунди. Риска означає, що вимірювання відсутнє.'}
      </p>
      <div className="trio">
        {[
          ['MongoDB', 'Основне сховище', Database],
          ['Elasticsearch', 'Пошуковий індекс', Layers],
          ['Redis', 'Кеш запитів', Activity],
        ].map(([name, text, Icon]) => {
          const service = (data.components || data.services)?.[name.toLowerCase()]
          return (
            <div className="panel" key={name}>
              <div className="row between">
                <Icon />
                <Status stale={state.error} value={service?.status ?? service} />
              </div>
              <h2>{name}</h2>
              <p>{text}</p>
              <small>Circuit Breaker · {label(service?.breaker ?? service?.circuit_breaker)}</small>
            </div>
          )
        })}
      </div>
      <div className="panel">
        <h2>Шарди та репліки</h2>
        {!shards.length ? (
          <p>Немає даних про шарди.</p>
        ) : (
          <div className="trio">
            {shards.map((sh, i) => (
              <section key={i}>
                <div className="row between">
                  <h3>
                    <Server size={17} /> {label(sh.shard || sh.name || sh.id)}
                  </h3>
                  <Status value={sh.available === true ? 'up' : sh.available === false ? 'down' : sh.status} stale={state.error} />
                </div>
                <p>{fmt(sh.documents ?? sh.count)} документів</p>
                {Number.isFinite(sh.pending_records) && (
                  <p>Очікують запису · {fmt(sh.pending_records)}</p>
                )}
                {Array.isArray(sh.replicas) &&
                  sh.replicas.map((r, j) => (
                    <div className="replica row between" key={j}>
                      <small>
                        {label(r?.name)} · {label(r?.role)}
                      </small>
                      <Status value={r?.status} stale={state.error} />
                    </div>
                  ))}
              </section>
            ))}
          </div>
        )}
      </div>
      <Boundary>
        <div className="panel">
          <h2>Статистика кешу</h2>
          <div className="trio">
            <Metric title="Влучання" value={cache.hits ?? cache.cache_hits} />
            <Metric title="Промахи" value={cache.misses ?? cache.cache_misses} />
            <Metric
              title="Частка влучань"
              value={cache.hit_rate_percent ?? (Number.isFinite(cache.hits) && Number.isFinite(cache.misses) && cache.hits + cache.misses > 0 ? 100 * cache.hits / (cache.hits + cache.misses) : Number.isFinite(cache.cache_hit_rate) ? 100 * cache.cache_hit_rate : null)}
              unit="%"
            />
          </div>
        </div>
      </Boundary>
    </>
  )
}
