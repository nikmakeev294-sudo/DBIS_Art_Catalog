export const defaults = {
  q: '',
  style: '',
  material: '',
  country: '',
  year_from: '',
  year_to: '',
  sort: '',
  page: 1,
  page_size: 20,
}
export const words = (q) => q.toLocaleLowerCase('uk').trim().split(/\s+/).filter(Boolean)
export function queryString(params) {
  return new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
}
export function catalogPath(filters) {
  return (filters.q ? '/search?' : '/artworks?') + queryString(filters)
}
export function localPage(data, f) {
  const terms = words(f.q)
  const matches = data.filter((a) => {
    for (const key of ['style', 'material', 'country']) {
      if (f[key] && a[key].toLowerCase() !== f[key].toLowerCase()) return false
    }
    if (f.year_from && a.year < Number(f.year_from)) return false
    if (f.year_to && a.year > Number(f.year_to)) return false
    const text = [a.title, a.artist_name, a.museum_name, a.description, a.biography]
      .join(' ')
      .toLowerCase()
    return terms.every((term) => text.includes(term))
  })
  if (f.sort) {
    const order = f.sort.startsWith('-') ? -1 : 1
    matches.sort((a, b) => {
      const diff = f.sort.endsWith('year') ? a.year - b.year : a.title.localeCompare(b.title, 'uk')
      return diff * order || a.id.localeCompare(b.id)
    })
  }
  const start = (f.page - 1) * f.page_size
  return {
    items: matches.slice(start, start + f.page_size),
    total: matches.length,
    page: f.page,
    page_size: f.page_size,
    total_pages: Math.ceil(matches.length / f.page_size),
  }
}
export function snippet(a, q) {
  const terms = words(q)
  if (!terms.length) return ''
  for (const field of ['snippet', 'description', 'biography', 'museum_name', 'history', 'symbolism']) {
    const str = String(a[field] || '').replace(/<\/?(em|mark)>/gi, '')
    const i = terms.map((t) => str.toLowerCase().indexOf(t)).find((n) => n >= 0)
    if (i != null || (field === 'snippet' && str)) {
      const start = Math.max(0, (i || 0) - 36)
      return (start ? '…' : '') + str.slice(start, start + 125) + (str.length > start + 125 ? '…' : '')
    }
  }
  return ''
}
export function safeUrl(value) {
  if (typeof value !== 'string' || !value) return null
  try {
    const url = new URL(value, location.origin)
    return url.protocol === 'https:' || (url.protocol === 'http:' && url.origin === location.origin)
      ? url.href
      : null
  } catch {
    return null
  }
}

// Backend HTML consists of escaped text and <mark> tags; render as React text, not arbitrary HTML.
export function markedParts(value) {
  const entities = { amp: '&', lt: '<', gt: '>', quot: '"', '#x27': "'", '#39': "'" }
  let marked = false
  return String(value ?? '').split(/(<mark>|<\/mark>)/g).flatMap(part => {
    if (part === '<mark>') { marked = true; return [] }
    if (part === '</mark>') { marked = false; return [] }
    if (!part) return []
    return [{ marked, text: part.replace(/&(amp|lt|gt|quot|#x27|#39);/g, (_, key) => entities[key]) }]
  })
}
export const apiChoices = {
  style: ['Імпресіонізм', 'Постімпресіонізм', 'Ренесанс', 'Бароко', 'Супрематизм', 'Кубізм', 'Наївне мистецтво', 'Сюрреалізм', 'Експресіонізм', 'Модерн'],
  material: ['Олія', 'Темпера', 'Акварель', 'Туш', 'Пастель', 'Фреска', 'Бронза', 'Мармур'],
  country: ['Франція', 'Нідерланди', 'Італія', 'Україна', 'Іспанія', 'Норвегія', 'Австрія'],
}
