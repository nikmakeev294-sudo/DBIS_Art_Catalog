import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { collection } from '../src/api/collection.js'
import { catalogPath, defaults, localPage, snippet } from '../src/api/catalog.js'
import { demoDetail } from '../src/api/demo.js'
import { request, validatePage } from '../src/api/client.js'

const page = (changes) => localPage(collection, { ...defaults, ...changes })
test('Кожна картка має власний id та файл зображення', () => {
  assert.equal(new Set(collection.map((x) => x.id)).size, collection.length)
  for (const item of collection) assert.ok(existsSync('public' + item.image_url))
})
test('Пошук охоплює всі сторінки та не залежить від регістру', () => {
  const answer = page({ q: 'АрЛІ тераса' })
  assert.equal(answer.items[0].id, '29')
  assert.equal(page({ q: 'пуантилізму' }).items[0].id, '22')
  assert.match(snippet(answer.items[0], 'Арлі'), /Арлі/)
})
test('Порожній результат не породжує неіснуючі сторінки', () => {
  const answer = page({ q: 'невідомий_маркер_771' })
  assert.equal(answer.total_pages, 0)
  assert.deepEqual(answer.items, [])
})
test('Фільтри та межі років застосовуються до пагінації', () => {
  const answer = page({
    country: 'Нідерланди',
    style: 'Постімпресіонізм',
    material: 'Олія',
    year_from: '1888',
    year_to: '1889',
    page_size: 2,
    page: 2,
  })
  assert.equal(answer.total, 3)
  assert.equal(answer.total_pages, 2)
  assert.equal(answer.items[0].year, 1888)
})
test('Сортування за роком в обидва боки', () => {
  assert.equal(page({ sort: 'year' }).items[0].year, 1434)
  assert.equal(page({ sort: '-year' }).items[0].year, 1915)
})
test('Рекомендації того самого стилю не повторюють відкриту роботу', () => {
  const detail = demoDetail('0')
  assert.ok(detail.similar.length)
  assert.ok(detail.similar.every((a) => a.id !== '0' && a.style === detail.art.style))
})
test('Формування двох маршрутів з кодуванням, без порожніх параметрів', () => {
  assert.equal(catalogPath(defaults), '/artworks?page=1&page_size=20')
  const path = catalogPath({ ...defaults, q: 'Київ & ніч', year_from: '0', sort: '-title' })
  assert.ok(path.startsWith('/search?'))
  const params = new URLSearchParams(path.split('?')[1])
  assert.equal(params.get('q'), 'Київ & ніч')
  assert.equal(params.get('year_from'), '0')
  assert.equal(params.get('sort'), '-title')
})
test('Не приймаємо пошкоджений контракт за порожню вибірку', () => {
  assert.throws(() => validatePage({ items: [{}], total: 1 }))
  assert.throws(() => validatePage({ items: [], page: 1, page_size: 0, total: 0, total_pages: 0 }))
  validatePage(page({}))
})
test('HTTP 400, 404, 422, 500 та 503 залишаються помилками', async (t) => {
  for (const status of [400, 404, 422, 500, 503]) {
    t.mock.method(globalThis, 'fetch', async () => new Response(null, { status }))
    await assert.rejects(request('/stats'), new RegExp('HTTP ' + status))
    t.mock.restoreAll()
  }
})
test('Мережевий збій та невалідна відповідь не замінюються тестовими даними', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => new Response(''))
  await assert.rejects(request('/stats'), /JSON/)
  t.mock.restoreAll()
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('offline')
  })
  await assert.rejects(request('/artworks'), /з’єднання/)
})
test('Завислий запит завершується зрозумілим повідомленням', async (t) => {
  t.mock.method(AbortSignal, 'timeout', () => AbortSignal.abort())
  t.mock.method(globalThis, 'fetch', async (url, options) => options.signal.throwIfAborted())
  await assert.rejects(request('/stats'), /7 секунд/)
})
test('Скасування при зміні розділу не перетворюється на мережеву помилку', async (t) => {
  t.mock.method(globalThis, 'fetch', async (url, options) => options.signal.throwIfAborted())
  await assert.rejects(request('/stats', AbortSignal.abort()), { name: 'AbortError' })
})

test('Серверні <mark> відображаються без виконання HTML', async () => {
  const {markedParts} = await import('../src/api/catalog.js')
  assert.deepEqual(markedParts('Моне &amp; <mark>полотно</mark> &lt;img&gt;'), [
    {marked: false, text: 'Моне & '},
    {marked: true, text: 'полотно'},
    {marked: false, text: ' <img>'},
  ])
})
test('Словники нового бекенду використовують узгоджені значення', async () => {
  const { apiChoices } = await import('../src/api/catalog.js')
  assert.equal(apiChoices.style.length, 10)
  assert.equal(apiChoices.material.length, 8)
  assert.equal(apiChoices.country.length, 7)
})
