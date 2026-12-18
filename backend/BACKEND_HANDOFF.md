# BACKEND_HANDOFF: бекенд «Витвори мистецтва та Художники» (Арсеній)

Гілка `backend`, папка `backend/`. API для фронтенду: **[FRONTEND_CONTRACT.md](FRONTEND_CONTRACT.md)** (єдине джерело істини, не дублюється тут), схема: `openapi.json`. Запуск: [README.md](README.md).

## 1. Що реалізовано
Python 3.12, FastAPI, asyncio. Архітектура гексагональна: `domain` (моделі, `Filters`) -> `ports` -> `adapters` (memory, mongo, elastic, redis_cache, generator, in_api) -> `application` (`commands/write_service.py` запис, `queries/catalog.py` читання, `pipeline.py`, `shadow_reader.py`) -> `infra` (config, container, resilience, spill, log_buffer, metrics).

| Блок | Стан |
|---|---|
| Генератор 10..5000 док/с, зміна на льоту | ✅ перевірено |
| Pipeline: обмежена черга, батчер, graceful shutdown без втрат | ✅ тести + регресія |
| Помилка запису -> диск-буфер, а не втрата; відновлення (`replay`) | ✅ тести |
| Retry (макс. 3, exponential backoff + full jitter), Circuit Breaker, таймаути | ✅ тести |
| Backpressure (черга ≥80%: швидкість /2 щосекунди; <30%: відновлення) | ✅ тести |
| Каталог, пошук, художники, музеї, рекомендації, CRUD, нормалізація запитів для кешу | ✅ Memory; 🟡 REAL |
| Адаптери MongoDB (async pymongo), Elasticsearch (async), Redis (fail-open) | 🟡 написані, **не перевірені на живих БД** |
| Метрики `/api/stats`, `/api/system/status`; логи `/api/logs*` (+SSE) | ✅ Memory; шарди/стани БД 🟡 REAL |
| Фонове читання (shadow reader) з регулюванням швидкості | ✅ |

**Режими:** `ART_STORAGE_MODE=memory` (за замовчуванням, розробка/тести) і `real`. Прихованого переходу на Memory при падінні БД **немає**: недоступна БД = 503, запис іде на диск. Memory позначений у `/api/health` і WARNING у логу.

## 2. Захист даних (відповіді на питання викладача)
- **Шлях запису:** генератор -> черга (50 000) -> батчер (500 або 200 мс) -> `WriteService`: MongoDB обов'язкова (retry + breaker), Elasticsearch другорядний.
- **Збій MongoDB:** після 3 спроб пачка йде в `spill/primary-*.jsonl`. Якщо диск-буфер заповнений (`ART_SPILL_MAX_RECORDS`), батчер перестає читати чергу -> черга повна -> `submit` блокується й backpressure гальмує генератор. RAM не росте безмежно.
- **Збій Elasticsearch:** MongoDB пише далі, потреба індексації лежить у `spill/index-*.jsonl`; видалення - `unindex-*`. Пошукові запити отримують 503, каталог працює. Фоновий цикл (кожні 3 с) повторює відкладене, коли компонент повернувся. Повторний запис ідемпотентний: `id` детермінований (генератор) або uuid (CRUD), дублі при `insert_many` ігноруються.
- **Збій Redis:** кеш вимикається на 5 с, запити йдуть у БД.
- **Часткова пачка:** повторюється вся пачка (безпечно через ідемпотентність).
- **Shutdown:** зупиняється джерело, дописується поточна пачка, залишок черги йде в БД або (якщо вона недоступна) на диск. Після перезапуску лічильники диск-буфера відновлюються з файлів, `replay` дописує їх.
- **Ризики, що лишились:** диск недоступний -> `lost_records > 0` (видно в stats); переповнення index-буфера означає, що документи є в MongoDB, але не в пошуку (потрібен повний reindex, скрипта немає); один процес (кеш-лічильники, спіл і breaker не розраховані на кілька воркерів uvicorn).

## 3. Результати тестування (фактичні)
- `pytest`: **45 passed, 1 skipped**. Skipped = `tests/test_integration_real.py` (потребує живих сервісів: `ART_STORAGE_MODE=real RUN_INTEGRATION=1 pytest -m integration`).
- З **реальними сервісами: нічого не запускалось** (MongoDB/Elasticsearch тут не підняти). Redis-адаптер перевірено через `fakeredis` і заглушку, що падає; Mongo/ES: лише чисті функції (побудова запитів, мапінг документів, розбір відповіді) без сервера.
- З **заглушками**: pipeline/відновлення/retry/breaker/переповнення черги/backpressure/shutdown, CRUD, фільтри, пагінація, пошук (позитивний і негативний), помилки 400/404/422/503, partial, CORS, логи.
- Живий запуск у режимі `memory` (генератор 1000/с + читач 100/с, ~6 с): `lost_records=0`, `write_rps≈820` (вікно 5 с ще заповнювалось), `read_rps≈80`, `cache_hit_rate≈0.56`, SSE-логи працюють. Це **не вимір продуктивності**.
- Живий запуск у режимі `real`, коли жодна з трьох БД недоступна: процес не впав, `stats` відповідає, `mongodb/elasticsearch/redis = down`, breaker'и `open`, генерувалось 6200 документів -> всі 6200 на диску після зупинки, `lost=0`; каталог і пошук повертали 503 з `component`.
- Навантажувальний сценарій `loadtest/locustfile.py` написано (перевірено лише синтаксис), **не запускався**: результатів RPS/latency немає.

## 4. Що не зроблено / залишилось
1. Перевірка адаптерів на живому кластері Артема й інтеграційний тест; вимір RPS/latency; тести відключення шарди.
2. Per-shard доступність: при падінні шарди `$collStats` не працює, тому `documents/available = null` (стан невідомий), точніше визначення потрібне разом із Артемом.
3. Backend не в Docker (потрібен том для `logs/` і `spill/`, щоб логи й буфер пережили перезапуск контейнера).
4. Повний reindex Mongo -> ES; `GET /api/stats/stream`; вибір адміністратором дії при переповненні черги; Neo4j, власне консистентне хешування, Kafka (бонуси).
5. Діаграма пропускної здатності, звіт, аналіз відхилених рішень.

## 5. Що передати Артему
- Узгоджені назви: БД `art_catalog`; колекції `artworks` (shard key `hashed(_id)`, `_id` = рядок), `artists`, `museums` (не шардуються); ES-індекс `artworks`. Бекенд бере адреси з `MONGO_URI`, `ES_URL`, `REDIS_URL` (твій `.env`), а назви БД/індексу - лише з `ART_MONGO_DB`/`ART_ES_INDEX` (значення `bookstore`/`books` з `.env.example` ігноруються).
- Бекенд сам створює індекси `artworks`: `style_year, year, title, artist_title, museum_title` (див. `ARTWORK_INDEXES` в `adapters/mongo/repos.py`) та ES-індекс за `app/adapters/elastic/artworks_index.json`, якщо його немає. Потрібен твій мапінг з тими самими полями (`dynamic: strict`): `title`, `artist_name`, `description` (text, ukrainian; у `title` і `artist_name` підполе `raw` keyword), `style`, `material`, `country`, `artist_id`, `museum_id`, `museum_name` (keyword), `year` (integer), `created_at` (date). `id` = `_id` документа. Шлях до твого файлу: `ART_ES_MAPPING_PATH`. `shardCollection artworks` має бути виконано до запису.
- Версія Elasticsearch сервера 8.x; клієнт у backend закріплений `<9`.
- Запис: `insert_many(ordered=False)`, `w=majority`, `journal=true`; читання списків `secondaryPreferred`, `get_by_id` з primary. Дублі (код 11000) вважаються успіхом.
- Фільтри `style/material/country` - точний збіг після нормалізації `Capitalize` (перша велика, решта малі); так само записуються значення.
- `bookdb` бекенд не імпортує. Нормалізація запиту для кешу (`app/application/query_normalizer.py`) повторює ідею твого `normalize.py` (pymorphy3); можна замінити імпортом.
- Потрібно від тебе: docker-compose з БД `art_catalog`, перевірка адаптерів на кластері, `failover`-сценарій для `artworks`.

## 6. Що передати Миколі
Файл **FRONTEND_CONTRACT.md** (+ `openapi.json`). Ключове: CORS на 5173; формат Page з `partial/warnings`; `snippets`/`title_html` лише в пошуку й безпечні для HTML; поля `stats` бувають `null`; 503/504 з `component` - показувати «сервіс тимчасово недоступний»; логи через SSE `EventSource`; генератор і читач самі не стартують; студент-фронтенд без `/api/stats/stream` опитує `/api/stats`.
