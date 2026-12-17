# BACKEND_HANDOFF: бекенд «Витвори мистецтва та Художники»

Розташування: папка `backend/` гілки `backend`. Схема OpenAPI: `backend/openapi.json` (знята із запущеного сервера).

Документ складено лише за наявним кодом. Позначки статусу:
**[РЕАЛІЗОВАНО]** працює в коді, **[ЧАСТКОВО]** є в коді, але не доступне через HTTP або неповне, **[ЗАПЛАНОВАНО]** у коді відсутнє.

> Стан перевірки: 8 автотестів проходять (`pytest`), включно з тестом API. Реальний сервер запущено: усі 5 ендпоінтів відповідають. Гілка `database` на момент підключення порожня, тому бекенд працює на in-memory адаптерах.

---

## 1. Технології, залежності, структура

**Стек:** Python 3.12, FastAPI (asyncio), Uvicorn, Pydantic v2, pydantic-settings, PyYAML. Архітектура: гексагональна (domain / ports / adapters) з розділенням команд і запитів у планах (папки `commands/`, `queries/` порожні).

**Встановлено в `requirements.txt`, але ще не використовується в коді:** `sse-starlette`, `pymongo`, `elasticsearch[async]`, `neo4j`, `redis`, `httpx`, `locust`. Для тестів: `pytest`, `pytest-asyncio`.

```
backend/
  openapi.json            # схема API
  README.md               # інструкція запуску
  logging.yaml            # конфіг логів (рівень у loggers.app.level)
  pytest.ini              # asyncio_mode = auto
  requirements.txt
  app/
    main.py               # FastAPI, ендпоінти
    domain/models.py      # Artwork, Artist, Museum
    ports/repositories.py # ABC: ArtworkWriteRepo, SearchRepo, GraphRepo, CachePort
    adapters/
      memory/repos.py     # in-memory реалізації портів (єдині чинні)
      generator/          # data.py, factory.py, rate_limiter.py, generator.py
      in_api/             # порожньо
    application/
      pipeline.py         # черга + батчер + метрики
      commands/ queries/  # порожньо
    infra/
      config.py           # Settings (змінні ART_*)
      logging_setup.py
      container.py        # збирання залежностей, backpressure
  tests/                  # test_factory, test_generator, test_memory_repos, test_pipeline, test_api
```

**Поточне сховище: лише оперативна пам'ять процесу.** Після перезапуску всі дані зникають. Реальні БД (Mongo/ES/Neo4j/Redis) ще не підключені.

## 2. Запуск, порт, змінні середовища, CORS

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```
Тести: `pytest -v`.

- Адреса за замовчуванням: `http://127.0.0.1:8000` (порт не задано в коді, діє типовий порт uvicorn). Для доступу з іншого комп'ютера: `--host 0.0.0.0`.
- Запускати **з папки `backend`**: шляхи `logging.yaml`, `logs`, `spill` відносні.
- Документація FastAPI (автоматична): `/docs`, `/redoc`, `/openapi.json`.

**Змінні середовища** (префікс `ART_`, також читаються з файлу `.env` у `backend`; секретів немає):

| Змінна | За замовчуванням | Використання |
|---|---|---|
| `ART_APP_NAME` | `art-platform` | не використовується |
| `ART_LOG_CONFIG_PATH` | `logging.yaml` | використовується |
| `ART_LOG_DIR` | `logs` | створюється папка; шлях файлу логу фактично береться з `logging.yaml` (`logs/app.log`) |
| `ART_GENERATOR_DEFAULT_RATE` | `100` | стартова швидкість, док/с |
| `ART_GENERATOR_MIN_RATE` / `_MAX_RATE` | `10` / `5000` | межі швидкості |
| `ART_READER_DEFAULT_RATE` / `_MAX_RATE` | `10` / `500` | **задано, але не використовується** |
| `ART_QUEUE_MAX_SIZE` | `50000` | розмір черги |
| `ART_BATCH_SIZE` | `500` | макс. розмір пачки запису |
| `ART_BATCH_MAX_WAIT_MS` | `200` | макс. очікування наповнення пачки |
| `ART_BACKPRESSURE_HIGH_WATERMARK` | `0.8` | поріг перевантаження черги |
| `ART_SPILL_DIR` | `spill` | **задано, але не використовується** |

**CORS: НЕ налаштовано** (у `main.py` немає `CORSMiddleware`). Фронтенд, відкритий з іншого походження (наприклад `file://` або `http://localhost:5500`), отримає помилку CORS у браузері. Вирішення потребує зміни бекенду: додати `CORSMiddleware` або віддавати фронтенд із того ж сервера (`StaticFiles`). **[ЗАПЛАНОВАНО]**, рішення за командою.

## 3. Реалізовані API

Усі відповіді: `application/json`. Автентифікації немає.

| Статус | Метод | URL | Параметри | Призначення |
|---|---|---|---|---|
| РЕАЛІЗОВАНО | GET | `/api/health` | немає | перевірка, що сервіс живий |
| РЕАЛІЗОВАНО | POST | `/api/generator/start` | немає тіла | запуск генератора (повторний виклик безпечний) |
| РЕАЛІЗОВАНО | POST | `/api/generator/stop` | немає тіла | зупинка генератора |
| РЕАЛІЗОВАНО | POST | `/api/generator/rate` | тіло `{"per_second": int}`, 1..100000 | зміна швидкості на льоту |
| РЕАЛІЗОВАНО | GET | `/api/stats` | немає | знімок статистики (опитувати раз на секунду) |

Інших ендпоінтів у коді немає. Генератор **не стартує автоматично**: його запускають викликом `/api/generator/start`.

## 4. Приклади запитів і відповідей

```http
GET /api/health
→ 200 {"status": "ok"}
```

```http
POST /api/generator/rate
Content-Type: application/json

{"per_second": 500}
→ 200 {"rate": 500}
```
Значення поза 10..5000 **обмежується** без помилки: `{"per_second": 3}` → `{"rate": 10}`, `{"per_second": 9000}` → `{"rate": 5000}`. У відповіді завжди фактично застосоване значення.

```http
POST /api/generator/start
→ 200 {"running": true}

POST /api/generator/stop
→ 200 {"running": false}
```

```http
GET /api/stats
→ 200
{
  "generator_running": true,
  "generator_rate": 500.0,
  "generated": 1500,
  "saved": 1450,
  "failed_batches": 0,
  "queue_size": 0,
  "queue_fill_percent": 0.0,
  "write_rps": 290.0,
  "stored_in_db": 1450
}
```
Реальний приклад із запущеного сервера при швидкості 500 (через ~3 с після старту). `write_rps` на початку занижений (вікно 5 с).

**Помилки** (стандартні відповіді FastAPI/Pydantic v2, окремої обробки помилок у коді немає):

```http
POST /api/generator/rate   {"per_second": 0}
→ 422
{"detail": [{"type": "greater_than_equal", "loc": ["body", "per_second"],
             "msg": "Input should be greater than or equal to 1",
             "input": 0, "ctx": {"ge": 1}}]}
```
Те саме (422) для `per_second` більше 100000, не цілого числа або відсутнього тіла.
Невідомий URL → `404 {"detail": "Not Found"}`, невірний метод → `405 {"detail": "Method Not Allowed"}`.

## 5. Сутності (`app/domain/models.py`)

| Сутність | Поле | Тип |
|---|---|---|
| **Museum** | `id`, `name`, `city`, `country` | str |
| **Artist** | `id`, `name`, `country`, `style`, `biography` | str |
| | `birth_year` | int |
| | `death_year` | int або null |
| **Artwork** | `id`, `title`, `style`, `material`, `country`, `description`, `artist_id`, `artist_name`, `museum_id`, `museum_name` | str |
| | `year` | int |
| | `created_at` | datetime, ISO 8601 UTC (напр. `2026-12-17T19:17:38.466115Z`) |

**Ідентифікатори.** `Artwork.id`: 16 hex-символів, `sha1("{run_id}:{seq}")[:16]`, де `run_id` зараз завжди `"run1"`. Отже, після перезапуску послідовність id повторюється і нові документи **перезаписують** попередні з тими ж id, а не дублюються. Id художників у генераторі: `a001`-`a010`, музеїв: `m001`-`m006`.

**Зв'язки** логічні, через рядкові id: `Artwork.artist_id → Artist.id`, `Artwork.museum_id → Museum.id`. Імена (`artist_name`, `museum_name`) дублюються в `Artwork` навмисно для показу картки без додаткових запитів.

Дані генератора: 10 художників, 6 музеїв, 8 матеріалів, рік картини в межах від `birth_year + 18` до `death_year` художника, опис із 5 речень із випадковими ключовими словами. Тексти українською.

Сутності `Artist` і `Museum` через HTTP **не віддаються** (див. п. 10). Усередині in-memory графа їх створено автоматично з картин із заглушками: `birth_year = year - 40`, `biography = ""`, `city = ""`.

## 6. Пошук, фільтрація, сортування, пагінація, рекомендації

**Усе нижче [ЧАСТКОВО]: реалізовано в портах і in-memory адаптерах (`adapters/memory/repos.py`), але HTTP-ендпоінтів немає.** Фронтенд поки не може це викликати.

- **Фільтрація** (`ArtworkWriteRepo.list_filtered`): `style`, `material`, `country`: точний збіг без урахування регістру; `year_from`, `year_to`: включно.
- **Сортування:** рядок `sort`; префікс `-` означає спадання (`-year`); ключ це поле `Artwork`, за замовчуванням `year`; невідоме поле звужується до `year`.
- **Пагінація:** `page` з 1, `page_size`; повертається `(елементи, загальна_кількість)`.
- **Повнотекстовий пошук** (`SearchRepo.search`): запит ділиться на слова (нижній регістр), документ підходить, якщо **усі** слова зустрічаються як підрядки в `title + description + artist_name`. Порядок результатів: за порядком вставки, без релевантності. Відповідь елемента: `{"id", "title", "snippet"}`, де `snippet` це перші 150 символів `description` із підсвіткою `<em>...</em>` (підсвітка є лише для збігів у цих 150 символах). Порожній запит → `([], 0)`. Це тимчасова заміна Elasticsearch.
- **Рекомендації** (`GraphRepo.recommend`): картини з тим самим `style` або `artist_id`, крім самої картини, перші `limit`, без ранжування.
- **Картини художника / музею:** відсортовані за `title`.
- **Кеш** (`CachePort`): in-memory словник без TTL. Нормалізація запитів (нижній регістр + сортування слів) **не реалізована**.

## 7. Керування генерацією, записом, читанням

**Генератор [РЕАЛІЗОВАНО]:**
- Швидкість: token bucket, межі 10..5000 док/с, зміна без перезапуску.
- Документи випускаються пачками: `n = max(1, min(100, int(rate/10)))`.
- Дані з генератора йдуть у чергу (`Pipeline.submit`), потім батчер пише в репозиторії.

**Запис:** батчер збирає пачку до `batch_size` (500) або до `batch_max_wait_ms` (200 мс), далі пише послідовно в `artworks`, `search`, `graph`.

**Фонове читання (shadow reader) [ЗАПЛАНОВАНО]:** у коді немає ні класу, ні ендпоінтів. Є лише невикористані налаштування `ART_READER_*`.

**Зміна / видалення документів [ЧАСТКОВО]:** методи `update`, `delete` є в порті й in-memory адаптері, ендпоінтів немає.

## 8. Статистика, стан компонентів, шарди, логи

**[РЕАЛІЗОВАНО]** `GET /api/stats`:

| Поле | Тип | Значення |
|---|---|---|
| `generator_running` | bool | чи працює генератор |
| `generator_rate` | float | **поточна** швидкість; при backpressure нижча за задану користувачем |
| `generated` | int | згенеровано всього |
| `saved` | int | записано батчером |
| `failed_batches` | int | кількість пачок, які не вдалося записати |
| `queue_size` | int | елементів у черзі |
| `queue_fill_percent` | float | заповненість черги, % |
| `write_rps` | float | запис за останні 5 с, поділений на 5 (перші 5 секунд після старту занижений) |
| `stored_in_db` | int | кількість записів у сховищі картин |

**[ЗАПЛАНОВАНО]** (відсутнє в коді): стан кожної БД і breaker'ів, статистика по шардах, read RPS, latency p50/p95, cache hit ratio, останні пошукові запити («Знайдено»/«Пусто»), потік SSE, прапорець «throttled» у статистиці.

**Логи:** лише файл і консоль, через API не віддаються. `logs/app.log`, ротація 5 МБ × 3 копії. Рівень змінюється в `logging.yaml` → `loggers.app.level` (ERROR/WARNING/INFO/DEBUG), потрібен перезапуск.

## 9. Backpressure, retry, circuit breaker, graceful shutdown, відновлення

| Механізм | Статус | Як працює / що відсутнє |
|---|---|---|
| Обмежена черга | РЕАЛІЗОВАНО | `asyncio.Queue(maxsize=50000)`; при повній черзі `submit` чекає, генератор природно гальмується |
| Backpressure | РЕАЛІЗОВАНО | кожні 0.5 с: якщо заповненість ≥ 0.8, швидкість генератора **ділиться навпіл** (один раз, з лог-рядком WARNING); коли заповненість < 0.3 (значення зашите в коді), повертається задана швидкість. Ручна зміна швидкості через API скидає стан гальмування |
| Ідемпотентний запис | РЕАЛІЗОВАНО | детермінований `id`, повторний запис того ж документа перезаписує його |
| Graceful shutdown | ЧАСТКОВО | при зупинці сервера (lifespan): зупиняється генератор, скасовується батчер, залишок черги дописується. Ризик: пачка, яку батчер уже взяв з черги в момент скасування, може загубитись. Надійний варіант (прапорець зупинки) ще не зроблено |
| Обробка помилки запису | ЧАСТКОВО | виняток логується (`log.exception`), `failed_batches += 1`, **пачка відкидається** (дані втрачаються). Запис у 3 сховища послідовний, можливий частковий запис (напр. у `artworks` є, в `search` немає) |
| Retry з backoff | ЗАПЛАНОВАНО | є лише коментар `TODO` у `pipeline.py` |
| Circuit breaker | ЗАПЛАНОВАНО | відсутній |
| Spill на диск | ЗАПЛАНОВАНО | відсутній (лише налаштування `ART_SPILL_DIR`) |
| Відновлення шарди / репліки | ЗАПЛАНОВАНО | відсутнє, бо реальних шардів ще немає |
| Збереження після перезапуску | НЕМАЄ | усе в пам'яті процесу |

## 10. Заплановано / у розробці

Пункти нижче походять із TODO в коді та плану роботи, у коді їх немає:
- Ендпоінти читання: `GET /api/search`, `GET /api/artworks`, `GET /api/artworks/{id}`, `GET /api/artists/{id}`, `GET /api/artists/{id}/artworks`, `GET /api/museums/{id}/artworks`, `GET /api/artworks/{id}/recommendations`.
- `PUT`/`DELETE /api/artworks/{id}`.
- Керування читанням: `POST /api/reader/rate`.
- `GET /api/stats/stream` (SSE), `GET /api/search/recent`, розширений `GET /api/health` зі станом БД.
- Нормалізація пошукових запитів + кеш Redis.
- Retry, circuit breaker, spill на диск, надійний graceful shutdown.
- Реальні адаптери Mongo / Elasticsearch / Neo4j / Redis (підключає Артем) замість in-memory.
- Налаштування CORS.

Імена й параметри цих ендпоінтів **попередні** і можуть змінитись.

## 11. Підключення фронтенду

1. Запустити бекенд (п. 2). Базова адреса: `http://127.0.0.1:8000`.
2. Вирішити питання CORS (п. 2), інакше запити з браузера блокуватимуться.
3. Перевірити зв'язок: `GET /api/health`.
4. Панель статистики: опитувати `GET /api/stats` раз на секунду.
5. Слайдер швидкості: `POST /api/generator/rate` (бажано з debounce 200-300 мс), і показувати значення `rate` з відповіді, а не з повзунка. Показувати `generator_rate` зі `/api/stats`, бо при backpressure воно нижче заданого.
6. Кнопки Start/Stop: `POST /api/generator/start|stop` без тіла.

```javascript
const API = "http://127.0.0.1:8000";

async function setRate(perSecond) {
  const r = await fetch(`${API}/api/generator/rate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ per_second: perSecond }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()).rate;
}

setInterval(async () => {
  const s = await (await fetch(`${API}/api/stats`)).json();
  // оновити елементи інтерфейсу: s.saved, s.queue_fill_percent, s.write_rps ...
}, 1000);
```

## OpenAPI

Актуальна схема: `backend/openapi.json` (шляхи: `/api/health`, `/api/generator/start`, `/api/generator/stop`, `/api/generator/rate`, `/api/stats`). Оновлення після змін API (сервер запущено):

```powershell
curl http://127.0.0.1:8000/openapi.json -o openapi.json
```
Перегляд: `http://127.0.0.1:8000/docs`.

## Узгодження з інфраструктурою БД

Гілка `database` на момент підключення порожня (немає ні docker-compose, ні схем). Бекенд працює з БД лише через порти `app/ports/repositories.py`. Для підключення реальних БД: реалізувати адаптери (Mongo, Elasticsearch, Neo4j, Redis) під ці порти й замінити in-memory класи в `app/infra/container.py`. Схеми, індекси та ключ шардування мають надати відповідальні за БД.
