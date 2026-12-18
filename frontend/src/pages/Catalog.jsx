import { useEffect, useState } from 'react'
import {
  Search,
  SlidersHorizontal,
  LayoutGrid,
  List,
  History,
  ArrowUpRight,
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  X,
  SearchX,
} from 'lucide-react'
import { catalog, localCatalog, recentSearches } from '../api/client'
import { defaults, snippet, words, markedParts, apiChoices } from '../api/catalog'
import { collection } from '../api/collection'
import { Boundary, Dialog, Notice, Picture, fmt, time, label } from '../components/Common'
import Details from '../components/Details'

function Highlight({ value, q }) {
  const terms = words(q)
  const text = label(value)
  if (!terms.length) return text
  const pattern = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')
  return text
    .split(new RegExp('(' + pattern + ')', 'gi'))
    .map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))
}
function ServerHighlight({value}) {
  return markedParts(value).map((part, i) => part.marked ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>)
}
const choices = { style: 'Епоха або стиль', material: 'Матеріал', country: 'Країна' }
function Filters({ filters, apply, reset }) {
  const [draft, setDraft] = useState(filters)
  const invalid =
    draft.year_from !== '' && draft.year_to !== '' && Number(draft.year_from) > Number(draft.year_to)
  function field(key) {
    return { value: draft[key], onChange: (e) => setDraft({ ...draft, [key]: e.target.value }) }
  }
  return (
    <form
      className="filters panel"
      onSubmit={(e) => {
        e.preventDefault()
        if (!invalid) apply(draft)
      }}
    >
      {Object.entries(choices).map(([key, name]) => (
        <label key={key}>
          {name}
          <select {...field(key)}>
            <option value="">Усі</option>
            {(localCatalog ? [...new Set(collection.map((a) => a[key]))] : [...apiChoices[key]])
              .sort((a, b) => a.localeCompare(b, 'uk'))
              .map((v) => <option key={v}>{v}</option>)}
          </select>
        </label>
      ))}
      <label>
        Рік від
        <input placeholder="Від" type="number" {...field('year_from')} />
      </label>
      <label>
        Рік до
        <input placeholder="До" type="number" {...field('year_to')} />
      </label>
      <div className="row">
        <button className="primary" disabled={invalid}>
          Застосувати
        </button>
        <button type="button" onClick={reset}>
          Скинути
        </button>
      </div>
      {invalid && <small role="alert">Початковий рік має бути не пізнішим за кінцевий.</small>}
    </form>
  )
}
function ArtCard({ art, q, open }) {
  const serverSnippet = q && Array.isArray(art.snippets) ? art.snippets[0] : null
  const excerpt = serverSnippet || snippet(art, q)
  return (
    <button className="art" onClick={open}>
      <span className="frame">
        <Picture art={art} />
      </span>
      <span className="description">
        <span className="art-title">
          {q && typeof art.title_html === 'string' ? <ServerHighlight value={art.title_html} /> : <Highlight value={art.title} q={q} />}
        </span>
        <span className="artist">
          <Highlight value={art.artist_name} q={q} /> <span>·</span> {label(art.year)}
        </span>
        {excerpt && (
          <span className="excerpt">
            {serverSnippet ? <ServerHighlight value={serverSnippet} /> : <Highlight value={excerpt} q={q} />}
          </span>
        )}
        <span className="row between meta">
          <span className="tag">{label(art.style)}</span>
          <ArrowUpRight size={19} />
        </span>
      </span>
    </button>
  )
}
export default function Catalog({ filters, setFilters, view, setView, history, setHistory }) {
  const [text, setText] = useState(filters.q)
  const [expanded, setExpanded] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const [serverHistory, setServerHistory] = useState({items: [], loading: true})
  useEffect(() => {
    if (!showHistory || localCatalog) return
    const ctrl = new AbortController()
    setServerHistory({items: [], loading: true})
    recentSearches(ctrl.signal).then(items => {
      if (!ctrl.signal.aborted) setServerHistory({items})
    }).catch(e => {
      if (!ctrl.signal.aborted) setServerHistory({items: [], error: e.message})
    })
    return () => ctrl.abort()
  }, [showHistory])
  const [stack, setStack] = useState([])
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState({})
  const [pending, setPending] = useState(true)
  const [error, setError] = useState('')
  const active = ['style', 'material', 'country', 'year_from', 'year_to'].filter(
    (k) => filters[k] !== '',
  )
  useEffect(() => {
    const controller = new AbortController()
    const start = performance.now()
    function record(status, count) {
      if (!localCatalog || !filters.q) return
      const item = {
        filters,
        status,
        count,
        ms: Math.round(performance.now() - start),
        at: new Date().toISOString(),
      }
      setHistory((list) => [item, ...list].slice(0, 30))
    }
    setPending(true)
    setError('')
    catalog(filters, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setResult({ filters, data })
        record(data.partial ? 'Частково' : data.total ? 'Знайдено' : 'Пусто', data.total)
      })
      .catch((e) => {
        if (controller.signal.aborted) return
        setError(e.message)
        record('Помилка', null)
      })
      .finally(() => {
        if (!controller.signal.aborted) setPending(false)
      })
    return () => controller.abort()
  }, [filters, attempt, setHistory])
  const data = result.filters === filters ? result.data : null
  function change(fields) {
    setFilters({ ...filters, page: 1, ...fields })
  }
  function reset() {
    setText('')
    setFilters({ ...defaults, page_size: filters.page_size })
    setExpanded(false)
  }
  function go(page) {
    change({ page })
    window.scrollTo(0, 0)
  }
  const displayedHistory = localCatalog ? history : serverHistory.items.map(h => ({
    filters: {...defaults, q: h.query},
    status: h.status, count: h.total, at: h.timestamp,
  }))
  const pages = data?.total_pages || 0
  return (
    <>
      <div className="row between heading">
        <div className="row title">
          <h1>Каталог творів</h1>
          {data && (
            <span className="count" aria-label="Знайдено">
              {fmt(data.total)}
            </span>
          )}
        </div>
        <button className="plain" aria-label="Історія пошуку" onClick={() => setShowHistory(true)}>
          <History size={19} />
          <span>Історія пошуку</span>
        </button>
      </div>
      <div className="toolbar">
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault()
            change({ q: text.trim() })
          }}
        >
          <Search size={21} />
          <input
            value={text}
            aria-label="Пошук"
            placeholder="Твір, художник, музей…"
            maxLength={200}
            onChange={(e) => setText(e.target.value)}
          />
          {(text || filters.q) && (
            <button
              type="button"
              aria-label="Очистити пошук"
              className="icon"
              onClick={() => {
                setText('')
                change({ q: '' })
              }}
            >
              <X size={17} />
            </button>
          )}
          <button className="primary">Знайти</button>
        </form>
        <button
          className={'filter-button ' + (expanded || active.length ? 'selected' : '')}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          <SlidersHorizontal size={18} />
          Фільтри{active.length ? ' · ' + active.length : ''}
        </button>
        <label className="sort">
          <ArrowDownUp size={18} />
          <select
            aria-label="Сортування"
            value={filters.sort}
            onChange={(e) => change({ sort: e.target.value })}
          >
            <option value="">За замовчуванням</option>
            <option value="-year">Спочатку новіші</option>
            <option value="year">Спочатку старіші</option>
            <option value="title">Назва А – Я</option>
            <option value="-title">Назва Я – А</option>
          </select>
        </label>
        <div className="toggle">
          {[
            ['grid', 'Плитка', LayoutGrid],
            ['list', 'Список', List],
          ].map(([key, name, Icon]) => (
            <button
              key={key}
              aria-label={name}
              title={name}
              aria-pressed={view === key}
              onClick={() => setView(key)}
            >
              <Icon size={20} />
            </button>
          ))}
        </div>
      </div>
      {expanded && (
        <Filters
          key={JSON.stringify(filters)}
          filters={filters}
          apply={(d) => {
            change({ ...d, page: 1 })
            setExpanded(false)
          }}
          reset={reset}
        />
      )}
      {(active.length > 0 || filters.q) && (
        <div className="row chips">
          {filters.q && <span>«{filters.q}»</span>}
          {active.map((k) => (
            <button key={k} onClick={() => change({ [k]: '' })}>
              {k === 'year_from' ? 'Від ' : k === 'year_to' ? 'До ' : ''}
              {filters[k]} <X size={13} />
            </button>
          ))}
          <button className="link" onClick={reset}>
            Очистити все
          </button>
        </div>
      )}
      {error ? (
        <Notice retry={() => setAttempt((n) => n + 1)}>{error} Перевірте доступність каталогу.</Notice>
      ) : pending || !data ? (
        <p role="status">Завантаження каталогу…</p>
      ) : (
        <>
          {data.partial && (
            <Notice>Отримано часткові результати. Кількість творів може бути неповною.</Notice>
          )}
          {Array.isArray(data.warnings) &&
            data.warnings.map((w, i) => <Notice key={i}>{label(w)}</Notice>)}
          {data.items.length ? (
            <div className={'artworks ' + view}>
              {data.items.map((art) => (
                <ArtCard key={art.id} art={art} q={filters.q} open={() => setStack([art.id])} />
              ))}
            </div>
          ) : (
            <div className="empty">
              <SearchX size={38} />
              <h2>Творів не знайдено</h2>
              <p>Змініть запит або розширте діапазон років.</p>
              <button onClick={reset}>Скинути фільтри</button>
            </div>
          )}
          <div className="paging row between">
            <label className="row">
              На сторінці
              <select
                value={filters.page_size}
                onChange={(e) => change({ page_size: Number(e.target.value) })}
              >
                {[8, 12, 20, 40].map((size) => (
                  <option key={size}>{size}</option>
                ))}
              </select>
            </label>
            {pages > 0 && (
              <div className="row">
                <button
                  aria-label="Попередня сторінка"
                  disabled={data.page <= 1}
                  onClick={() => go(data.page - 1)}
                >
                  <ChevronLeft size={17} />
                </button>
                <span>
                  {data.page} з {pages}
                </span>
                <button
                  aria-label="Наступна сторінка"
                  disabled={data.page >= pages}
                  onClick={() => go(data.page + 1)}
                >
                  <ChevronRight size={17} />
                </button>
              </div>
            )}
          </div>
        </>
      )}
      {stack.length > 0 && (
        <Boundary>
          <Details
            id={stack.at(-1)}
            key={stack.at(-1)}
            close={() => setStack([])}
            open={(id) => setStack([...stack, id])}
            back={stack.length > 1 ? () => setStack(stack.slice(0, -1)) : null}
          />
        </Boundary>
      )}
      {showHistory && (
        <Dialog title="Історія пошуку" onClose={() => setShowHistory(false)}>
          <p>{localCatalog ? 'Останні 30 текстових запитів у цій вкладці. Час вимірює браузер.' : 'Останні пошукові запити за даними сервера.'}</p>
          {!localCatalog && serverHistory.loading ? <p>Завантаження…</p> : !localCatalog && serverHistory.error ? <Notice>{serverHistory.error}</Notice> : !displayedHistory.length ? (
            <p>Пошукових запитів ще немає.</p>
          ) : (
            displayedHistory.map((h, i) => (
              <button
                className="history"
                key={i}
                onClick={() => {
                  setText(h.filters.q)
                  setFilters({ ...h.filters })
                  setShowHistory(false)
                }}
              >
                <b>{h.filters.q}</b>
                <small>
                  {time(h.at)} · {h.status} · {fmt(h.count)}{Number.isFinite(h.ms) ? ' · ' + h.ms + ' мс' : ''}
                </small>
              </button>
            ))
          )}
          {localCatalog && history.length > 0 && (
            <button className="link" onClick={() => setHistory([])}>
              Очистити історію
            </button>
          )}
        </Dialog>
      )}
    </>
  )
}
