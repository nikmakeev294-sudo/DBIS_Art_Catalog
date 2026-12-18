import { catalogPath } from './catalog.js'
import { demoPage, demoDetail, demoCommand, demoStats, demoStatus, demoLogs } from './demo.js'

const env = import.meta.env || {}
export const mode = env.VITE_DATA_MODE || 'demo'
export const localCatalog = mode === 'demo' || mode === 'mixed'
export const simulated = mode === 'demo'
export const base = (env.VITE_API_BASE || '/api').replace(/\/$/, '')
export const streamEnabled = !simulated && env.VITE_LOG_SSE === 'true'
export const minRate = Number(env.VITE_RATE_MIN) || 10
export const maxRate = Number(env.VITE_RATE_MAX) || 5000
const errors = {
  400: 'Некоректний запит',
  404: 'Ресурс або маршрут відсутній',
  422: 'Перевірте параметри запиту',
  500: 'Помилка сервера',
  503: 'Сервіс тимчасово недоступний',
  504: 'Компонент не відповів вчасно',
}

export async function request(path, signal, body) {
  const timeout = AbortSignal.timeout(7000)
  const options = { signal: signal ? AbortSignal.any([signal, timeout]) : timeout }
  if (body !== undefined) {
    options.method = 'POST'
    if (body !== null) {
      options.headers = { 'Content-Type': 'application/json' }
      options.body = JSON.stringify(body)
    }
  }
  try {
    const response = await fetch(base + path, options)
    if (!response.ok)
      throw new Error((errors[response.status] || 'Помилка запиту') + ' (HTTP ' + response.status + ')')
    const data = await response.json()
    if (!data || typeof data !== 'object') throw new Error('Порожня або неправильна відповідь API.')
    return data
  } catch (e) {
    if (signal?.aborted) throw e
    if (timeout.aborted) throw new Error('Сервер не відповів за 7 секунд.')
    if (e instanceof SyntaxError)
      throw new Error('Сервер повернув порожню відповідь або некоректний JSON.')
    if (e instanceof TypeError) throw new Error('Немає з’єднання з API.')
    throw e
  }
}
export function validArtwork(a) {
  return typeof a?.title === 'string' && typeof a.id === 'string' && a.id !== ''
}
export function validatePage(data) {
  if (
    !Array.isArray(data?.items) ||
    !data.items.every(validArtwork) ||
    !['total', 'page', 'page_size', 'total_pages'].every(
      (k) => Number.isInteger(data[k]) && data[k] >= 0,
    ) ||
    data.page < 1 ||
    data.page_size < 1
  )
    throw new Error('Неправильний формат сторінки каталогу.')
  return data
}
export async function catalog(f, signal) {
  const result = localCatalog ? demoPage(f) : await request(catalogPath(f), signal)
  return validatePage(result)
}
export async function detail(id, signal) {
  if (localCatalog) return demoDetail(id)
  const path = '/artworks/' + encodeURIComponent(id)
  const art = await request(path, signal)
  if (!validArtwork(art)) throw new Error('Неправильний формат картки.')
  const artist = art.artist_id && '/artists/' + encodeURIComponent(art.artist_id)
  const museum = art.museum_id && '/museums/' + encodeURIComponent(art.museum_id)
  const result = { art, errors: [], next: {} }
  const routes = {
    artist,
    byArtist: artist && artist + '/artworks',
    byMuseum: museum && museum + '/artworks',
    similar: path + '/recommendations',
  }
  const labels = {
    artist: 'Художник',
    museum: 'Музей',
    byArtist: 'Твори митця',
    byMuseum: 'Твори музею',
    similar: 'Рекомендації',
  }
  await Promise.all(
    Object.entries(routes).map(async ([key, url]) => {
      if (!url) return
      try {
        const data = await request(url, signal)
        if (key === 'artist' || key === 'museum') result[key] = data
        else {
          const items = Array.isArray(data) ? data : data.items
          if (!Array.isArray(items)) throw new Error('Очікувався список творів')
          result[key] = items.filter((x) => validArtwork(x) && x.id !== id)
          if (
            data.page < data.total_pages &&
            Number.isInteger(data.page) &&
            Number.isInteger(data.page_size)
          ) {
            result.next[key] = { url, page: data.page + 1, size: data.page_size }
          }
          if (data.partial || (!result.next[key] && data.total > items.length))
            result.errors.push(labels[key] + ' — показано частину результатів.')
        }
      } catch (e) {
        result.errors.push(labels[key] + ' — ' + e.message)
      }
    }),
  )
  return result
}
export async function nextRelated({ url, page, size }, signal) {
  const result = await request(url + '?page=' + page + '&page_size=' + size, signal)
  if (result.page !== page) throw new Error('Сервер не підтвердив наступну сторінку.')
  return validatePage(result)
}
export async function stats(signal) {
  const data = simulated ? demoStats() : await request('/stats', signal)
  if (typeof data.generator_running !== 'boolean' || !Number.isFinite(data.generator_rate))
    throw new Error('Невідомий формат статистики.')
  return data
}
export async function command(action, value, signal, target = 'generator') {
  if (simulated) return demoCommand(action, value)
  const data = await request(
    '/' + target + '/' + action,
    signal,
    action === 'rate' ? { per_second: value } : null,
  )
  if (action === 'rate' ? !Number.isFinite(data.rate) : typeof data.running !== 'boolean')
    throw new Error('Сервер не підтвердив команду.')
  return data
}
export async function status(signal) {
  const data = simulated ? demoStatus() : await request('/system/status', signal)
  if (!data.components && !data.services) throw new Error('Статуси компонентів недоступні.')
  return data
}
export async function logs(signal, filters = {}) {
  const params = new URLSearchParams({ limit: '300', ...filters })
  const data = simulated ? demoLogs() : await request('/logs?' + params, signal)
  if (Array.isArray(data)) return { items: data }
  if (!Array.isArray(data.items)) throw new Error('Невідомий формат журналу.')
  return data
}
export const setLevel = (level, signal) =>
  simulated ? demoLogs(level) : request('/logs/level', signal, { level })
export async function health(signal) {
  const data = await request('/health', signal)
  if (data.status !== 'ok') throw new Error('API не підтвердив доступність.')
  return data
}

export async function recentSearches(signal) {
  const data = await request('/search/recent?limit=30', signal)
  if (!Array.isArray(data.items)) throw new Error('Невідомий формат історії пошуку.')
  return data.items
}
