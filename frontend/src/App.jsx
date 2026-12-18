import { useState, useEffect } from 'react'
import { Landmark, Activity, Database, ScrollText, FlaskConical, Radio, Layers } from 'lucide-react'
import { Boundary, Dialog, usePoll } from './components/Common'
import Catalog from './pages/Catalog'
import { Monitor, System } from './pages/Monitor'
import Logs from './pages/Logs'
import { mode, health, simulated, base } from './api/client'
import { startDemo } from './api/demo'
import { defaults } from './api/catalog'

const pages = [
  ['catalog', 'Каталог', Landmark],
  ['monitor', 'Моніторинг', Activity],
  ['system', 'Бази даних', Database],
  ['logs', 'Логи', ScrollText],
]
function current() {
  return pages.find((p) => p[0] === location.hash.slice(1))?.[0] || 'catalog'
}
function ApiHealth() {
  const state = usePoll(health, 5000)
  return (
    <span className={'health ' + (state.error ? 'bad' : state.data ? 'ok' : '')}>
      {state.error ? 'API недоступний' : state.data ? 'API на зв’язку' + (state.data.storage_mode === 'memory' ? ' · memory' : state.data.storage_mode === 'real' ? ' · real' : '') : 'Перевірка API'}
    </span>
  )
}
export default function App() {
  const [page, setPage] = useState(current)
  const [about, setAbout] = useState(false)
  const [filters, setFilters] = useState(defaults)
  const [history, setHistory] = useState([])
  const [view, setView] = useState('grid')
  const mixed = mode === 'mixed'
  const Icon = simulated ? FlaskConical : mixed ? Layers : Radio
  const badge = simulated ? 'Тестовий режим' : mixed ? 'Змішаний режим' : 'Реальний API'
  useEffect(() => {
    const change = () => {
      setPage(current())
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', change)
    const stop = simulated ? startDemo() : null
    return () => {
      window.removeEventListener('hashchange', change)
      stop?.()
    }
  }, [])
  useEffect(() => {
    document.title = pages.find((p) => p[0] === page)[1] + ' · Артотека'
  }, [page])
  return (
    <>
      <header>
        <div className="wrap top">
          <a href="#catalog" className="logo">
            <img src="/mark.svg" alt="" />
            Артотека
          </a>
          <nav>
            {pages.map(([key, text, Symbol]) => (
              <a href={'#' + key} key={key} aria-current={key === page ? 'page' : undefined}>
                <Symbol size={18} />
                {text}
              </a>
            ))}
          </nav>
          <button className={'badge ' + (mode === 'live' ? 'green' : '')} onClick={() => setAbout(true)}>
            <Icon size={16} />
            {badge}
          </button>
        </div>
      </header>
      <main className="wrap">
        {mixed && page === 'catalog' && (
          <p className="mode-line">Локальна тестова колекція. Решта розділів використовують API.</p>
        )}
        {!simulated && <ApiHealth />}
        <Boundary key={page}>
          {page === 'catalog' && (
            <Catalog {...{ filters, setFilters, view, setView, history, setHistory }} />
          )}
          {page === 'monitor' && <Monitor />}
          {page === 'system' && <System />}
          {page === 'logs' && <Logs />}
        </Boundary>
      </main>
      {about && (
        <Dialog title={badge} onClose={() => setAbout(false)}>
          <p>
            {simulated
              ? 'Локальна добірка творів і навчальна симуляція черги, шард та журналу. Бази даних не підключені. Зміни зникають після перезавантаження.'
              : mixed
                ? 'Каталог тестовий. Моніторинг, стан сервісів і логи запитуються в бекенду.'
                : 'Усі розділи звертаються до бекенду. Недоступні показники позначено рискою.'}
          </p>
          {!simulated && (
            <p>Адреса запитів — {base}. Доступність API не гарантує доступність баз даних.</p>
          )}
          <p>Режим задає VITE_DATA_MODE у файлі .env. Після зміни перезапустіть Vite.</p>
        </Dialog>
      )}
    </>
  )
}
