# FRONTEND_CONTRACT: контракт API для фронтенду (Микола)

База: `http://127.0.0.1:8000`. Формат: JSON (UTF-8). Автентифікації немає. Документація й схема: `/docs`, `/openapi.json` (файл `openapi.json` у цій папці).
**CORS** дозволено для `http://localhost:5173` і `http://127.0.0.1:5173` (Vite). Інші origin блокуються; змінюється через `ART_CORS_ORIGINS`.

**Статуси.** ✅ = працює, перевірено автотестами і живим запуском на Memory-репозиторіях. 🟡 REAL = адаптери MongoDB/Elasticsearch/Redis написані, але **не перевірені на живих БД** (їх не було в середовищі розробки). Режим видно в `GET /api/health` -> `storage_mode` (`memory` | `real`).

## 1. Загальні формати

**Artwork:** `id, title, year, style, material, country, description, artist_id, artist_name, museum_id, museum_name, created_at` (ISO 8601 UTC, `...Z`). **Artist:** `id, name, country, style, birth_year, death_year|null, biography`.

**Page** (каталог, пошук, твори художника/музею, рекомендації):
```json
{"items": [], "total": 0, "page": 1, "page_size": 20, "total_pages": 0, "partial": false, "warnings": []}
```
`partial` і `warnings` додані зверху погодженого формату. `partial=true`, якщо частина записів ще не потрапила в сховище (лежить на диску після збою); `warnings` пояснює. У результатах **пошуку** кожен item додатково має `snippets` (список фрагментів) і `title_html`. Вони містять лише теги `<mark>…</mark>`, решта екранована, тож можна вставляти як HTML. Поза пошуком цих полів немає.

**Параметри каталогу й пошуку:** `q` (рядок), `style`, `material`, `country` (регістр неважливий: `олія` = `Олія`), `year_from`, `year_to` (включно), `sort` (`year`, `-year`, `title`, `-title`), `page` (від 1), `page_size` (за замовчуванням 20, макс. 100).
Без `sort`: каталог сортується `-year`, пошук за релевантністю. Фільтри реально змінюють `total` і `total_pages`.

**Помилки:**
| Код | Коли | Тіло |
|---|---|---|
| 400 | `year_from > year_to`; `page*page_size > 10000` у пошуку; невідомий `artist_id`/`museum_id` у POST; порожній PUT | `{"detail": "текст"}` |
| 404 | немає твору/художника/музею | `{"detail": "Твір не знайдено: <id>"}` |
| 422 | невалідні параметри (`sort=bogus`, `page=0`, `page_size=1000`, немає `q` у `/api/search`, `year` поза -3000..2100) | стандартний FastAPI: `{"detail": [{"loc": [...], "msg": "..."}]}` |
| 503 | компонент недоступний (MongoDB / Elasticsearch) або відкритий circuit breaker | `{"detail": "...", "component": "mongodb"}` |
| 504 | таймаут компонента | те саме з `component` |
Redis недоступний = не помилка (кеш обходиться). Порожній результат = `200` з `items: []`.

## 2. Маршрути

### Система й керування
| Метод і URL | Тіло / параметри | Відповідь | Помилки | Статус |
|---|---|---|---|---|
| `GET /api/health` | - | `{"status":"ok","storage_mode":"memory"}` | - | ✅ |
| `GET /api/stats` | - | див. розділ 3 | - | ✅ / 🟡 REAL |
| `GET /api/system/status` | - | компоненти, шарди, черга, диск-буфер (розділ 3) | - | ✅ / 🟡 REAL |
| `POST /api/generator/start` | - | `{"running": true}` | - | ✅ |
| `POST /api/generator/stop` | - | `{"running": false}` | - | ✅ |
| `POST /api/generator/rate` | `{"per_second": 500}` (1..100000) | `{"rate": 500}`; значення поза 10..5000 обмежується: 3 -> `{"rate":10}`, 9000 -> `{"rate":5000}` | 422 | ✅ |
| `POST /api/reader/start` | - | `{"running": true}` | - | ✅ |
| `POST /api/reader/stop` | - | `{"running": false}` | - | ✅ |
| `POST /api/reader/rate` | `{"per_second": 100}` | `{"rate": 100}`; діапазон 1..500 | 422 | ✅ |

Генератор **не стартує сам**. Слайдер швидкості: показуйте `rate` з відповіді (це застосоване значення). При перевантаженні черги бекенд сам знижує швидкість (див. `generator_rate` vs `configured_rate`, `backpressure_active`).

### Каталог і пошук
| Метод і URL | Параметри | Статус |
|---|---|---|
| `GET /api/artworks` | `q, style, material, country, year_from, year_to, sort, page, page_size`; з `q` працює як пошук | ✅ / 🟡 REAL |
| `GET /api/search` | те саме, `q` обов'язковий (1..200 символів) | ✅ / 🟡 REAL |
| `GET /api/search/recent` | `limit` (1..50, за замовч. 20) | ✅ |
| `GET /api/artworks/{id}` | - | ✅ / 🟡 REAL |
| `GET /api/artworks/{id}/recommendations` | `limit` (1..50, за замовч. 5): спершу твори того ж художника, потім того ж стилю | ✅ / 🟡 REAL |
| `GET /api/artists/{id}` | - | ✅ / 🟡 REAL |
| `GET /api/artists/{id}/artworks` | `page, page_size`; за назвою | ✅ / 🟡 REAL |
| `GET /api/museums/{id}/artworks` | `page, page_size`; за назвою | ✅ / 🟡 REAL |

Id довідників: художники `a001`..`a010`, музеї `m001`..`m006`. Id творів: 16 hex-символів.

**Приклад (реальна відповідь, `description` скорочено):**
`GET /api/artworks?style=імпресіонізм&sort=-year&page=1&page_size=1`
```json
{"items":[{"id":"44bb98e191b62a3d","title":"Нічна бухта №22","year":1923,"style":"Імпресіонізм","material":"Пастель","country":"Франція","description":"Історики мистецтва пов'язують цю картину…","artist_id":"a001","artist_name":"Клод Моне","museum_id":"m002","museum_name":"Музей Орсе","created_at":"2026-12-18T09:23:10.882581Z"}],
 "total":8,"page":1,"page_size":1,"total_pages":8,"partial":false,"warnings":[]}
```
`GET /api/search?q=полотно&page_size=1` -> item додатково: `"snippets":["…Через <mark>полотно</mark> і майстерня <mark>полотно</mark> …"], "title_html":"Світла мрія №3"`, `"total":35`.
`GET /api/artists/a001` -> `{"id":"a001","name":"Клод Моне","country":"Франція","style":"Імпресіонізм","birth_year":1840,"death_year":1926,"biography":"Клод Моне (1840-1926), Франція. Представник напряму: Імпресіонізм."}`
`GET /api/search/recent` -> `{"items":[{"timestamp":"2026-12-18T09:23:10Z","query":"полотно","status":"Знайдено","total":35}]}` (`status`: `Знайдено` | `Пусто`; новіші першими; запити фонового читача не входять).
Порожній результат: `GET /api/artworks?style=Неіснує` -> `{"items":[],"total":0,"page":1,"page_size":20,"total_pages":0,"partial":false,"warnings":[]}`.

Кеш відповідей 30 с (Redis; ключ нормалізується: `імпресіонізм Моне` = `Моне імпресіонізм`). Зміни через POST/PUT/DELETE скидають кеш; записи від генератора з'являються у видачі не пізніше ніж через 30 с.

### Зміна даних (CRUD) - ✅ / 🟡 REAL
| Метод і URL | Тіло | Відповідь |
|---|---|---|
| `POST /api/artworks` | `{"title","year","style","material","country","description","artist_id","museum_id"}` (`artist_name`, `museum_name`, `id` додає сервер; style/material/country нормалізуються) | `201` + Artwork |
| `PUT /api/artworks/{id}` | будь-які з `title, year, style, material, country, description` (мінімум одне) | `200` + Artwork |
| `DELETE /api/artworks/{id}` | - | `200 {"deleted": true, "id": "..."}` |
Помилки: 400 (невідомий художник/музей, порожній PUT), 404, 422 (наприклад `year: 99999`), 503/504.

### Логи - ✅
| Метод і URL | Параметри | Відповідь |
|---|---|---|
| `GET /api/logs` | `level` (один або кілька через кому: `WARNING,ERROR`), `q` (текст), `limit` (1..2000, за замовч. 200) | `{"level":"INFO","total":1,"items":[{"timestamp":"2026-12-18T09:23:10.881Z","level":"INFO","source":"main","message":"…"}]}` від старих до нових |
| `GET /api/logs/stream` | `level`, `q` | SSE: рядки `data: {"timestamp":…,"level":…,"source":…,"message":…}`. Підключення: `new EventSource(url)` |
| `POST /api/logs/level` | `{"level":"DEBUG"}` (DEBUG/INFO/WARNING/ERROR) | `{"level":"DEBUG"}`; 422 для іншого значення |
Паролі й токени в логах маскуються (`***`).

## 3. Статистика

`GET /api/stats` не залежить від доступності БД. Кожне поле існує завжди; `null` = значення недоступне (нічого не вигадується).
`generator_running` (bool), `generator_rate` (поточна), `configured_rate` (задана користувачем), `generated`, `saved`, `failed_batches`, `queue_size`, `queue_capacity`, `queue_fill_percent`, `write_rps`, `read_rps` (ковзне вікно 5 с), `stored_in_db` (**може бути null** у real-режимі, поки БД недоступна; оновлюється раз на ~3 с), `backpressure_active`, `retry_count`, `pending_records` (на диску, очікують запису/індексації), `lost_records` (має бути 0), `storage_mode`, `mongodb` / `elasticsearch` / `redis` (`"up"` | `"down"` | `"memory"` | `"unknown"`), `shards` (`null` у memory; у real список `[{"shard":"sh1","documents":123,"available":true}]`; `documents`/`available` = `null`, якщо шарда не відповідає і стан невідомий), `cache_hits`, `cache_misses`, `cache_hit_rate` (**null**, поки запитів до кешу не було), `reader_running`, `reader_rate`, `reader_errors`.
`GET /api/system/status`: `components.{mongodb,elasticsearch,redis}.status`, `breaker` (`closed|open|half_open`), `last_error`; `queue`; `spill {primary,index,unindex,limit,lost}`; `writer {retry_count,replayed_records,index_backlog_events}`; `cache`; `as_of`.

## 4. Зміни вже погодженого контракту (окремий список)
1. `GET /api/health`: додано поле `storage_mode` (раніше лише `status`).
2. `GET /api/stats`: усі старі поля збережено; **додано** поля розділу 3. `stored_in_db` тепер може бути `null`; `generator_rate` - число з плаваючою крапкою (`500.0`).
3. Формат Page доповнено `partial` і `warnings` (не ламає погоджений).
4. Підсвітка в пошуку - теги `<mark>` (не `<em>`).
5. Нові маршрути: `/api/system/status`, `/api/reader/*`, `/api/search/recent`, `/api/logs*`, CRUD.
6. `POST /api/generator/stop` чекає завершення поточної пачки (до 3 с).
Видалених або перейменованих маршрутів і полів немає.

## 5. Не реалізовано (для фронтенду)
`GET /api/stats/stream` (SSE статистики): використовуйте опитування `GET /api/stats` раз на секунду. Вибір дії при переповненні черги (очистити/на диск/перерозподілити) з UI: бекенд автоматично відкладає на диск і гальмує генератор. Facets/списки значень для фільтрів (стилі, матеріали, країни): беріть зі словників: стилі `Імпресіонізм, Постімпресіонізм, Ренесанс, Бароко, Супрематизм, Кубізм, Наївне мистецтво, Сюрреалізм, Експресіонізм, Модерн`; матеріали `Олія, Темпера, Акварель, Туш, Пастель, Фреска, Бронза, Мармур`; країни `Франція, Нідерланди, Італія, Україна, Іспанія, Норвегія, Австрія`.
