import { collection } from './collection.js'
import { localPage } from './catalog.js'

export function demoDetail(id) {
  const a = collection.find((x) => x.id === id)
  if (!a) throw new Error('Твір не знайдено.')
  const other = collection.filter((x) => x.id !== id)
  return {
    art: a,
    artist: { name: a.artist_name, biography: a.biography, country: a.country },
    museum: { name: a.museum_name, city: a.city, tour_url: a.tour_url },
    byArtist: other.filter((x) => x.artist_id === a.artist_id),
    byMuseum: other.filter((x) => x.museum_id === a.museum_id),
    similar: other.filter((x) => x.style === a.style),
    errors: [],
  }
}
export function demoPage(f) {
  return localPage(collection, f)
}

// Навчальна модель черги в браузері. Вона не пише документи в БД.
export const levels = ['DEBUG', 'INFO', 'WARNING', 'ERROR']
let level = 'INFO'
let serial = 0
const entries = []
function log(severity, message) {
  if (levels.indexOf(severity) < levels.indexOf(level)) return
  entries.push({
    id: ++serial,
    timestamp: new Date().toISOString(),
    level: severity,
    source: 'Симулятор',
    message,
  })
  if (entries.length > 300) entries.shift()
}
const s = {
  generator_running: false,
  configured_rate: 100,
  generator_rate: 100,
  generated: 0,
  saved: 0,
  queue_size: 0,
  queue_capacity: 5000,
  write_rps: 0,
  failed_batches: 0,
  backpressure_active: false,
  retry_count: 0,
  pending_records: 0,
  queue_fill_percent: 0,
  stored_in_db: 0,
}
function tick() {
  const added = s.generator_running ? Math.min(s.generator_rate, s.queue_capacity - s.queue_size) : 0
  s.generated += added
  s.queue_size += added
  s.write_rps = Math.min(1000, s.queue_size)
  s.saved += s.write_rps
  s.stored_in_db = s.saved
  s.queue_size -= s.write_rps
  s.pending_records = 0
  s.queue_fill_percent = s.queue_size / 50
  const previous = s.backpressure_active
  if (s.queue_fill_percent >= 80) s.backpressure_active = true
  if (s.queue_fill_percent < 30) s.backpressure_active = false
  s.generator_rate = s.backpressure_active ? Math.min(500, s.configured_rate) : s.configured_rate
  if (previous !== s.backpressure_active)
    log(
      previous ? 'INFO' : 'WARNING',
      previous ? 'Швидкість відновлено' : 'Черга заповнена на 80%. Генератор сповільнено.',
    )
  if (s.generator_running || s.write_rps)
    log('DEBUG', 'За крок записано ' + s.write_rps + ' умовних документів.')
}
export function startDemo() {
  log('INFO', 'Локальна симуляція готова. З’єднання з БД не використовується.')
  const timer = setInterval(tick, 1000)
  return () => clearInterval(timer)
}
export function demoCommand(action, value) {
  if (action === 'rate') {
    s.configured_rate = value
    s.generator_rate = s.backpressure_active ? Math.min(500, value) : value
    log('INFO', 'Задано швидкість ' + value + ' док/с.')
    return { rate: value }
  }
  s.generator_running = action === 'start'
  log('INFO', s.generator_running ? 'Генератор запущено.' : 'Генератор зупинено.')
  return { running: s.generator_running }
}
export const demoStats = () => ({ ...s })
export function demoStatus() {
  return {
    services: { mongodb: 'simulated', elasticsearch: 'simulated', redis: 'simulated' },
    shards: [0, 1, 2].map((i) => ({
      name: 'sh' + (i + 1),
      status: 'simulated',
      documents: Math.floor((s.saved + 2 - i) / 3),
      replicas: ['Primary', 'Secondary', 'Secondary'].map((role, j) => ({
        name: 'r' + (j + 1),
        role,
        status: 'simulated',
      })),
    })),
  }
}
export function demoLogs(next) {
  if (next) {
    level = next
    log('INFO', 'Рівень журналу змінено на ' + level)
  }
  return { level, items: entries.slice() }
}
