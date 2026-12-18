> **Оновлення інтеграції (18.12.2026):** див. database/INTEGRATION_NOTES.md.
> Для роботи через UI використовуються асинхронні адаптери FastAPI, не синхронний фасад ArtCatalog.
> Compose-проєкти тепер окремі: art-catalog-lite / art-catalog-full. Не видаляйте томи.

# DATABASE_HANDOFF — шар БД «Витвори мистецтва та Художники» (Артем)

Гілка `database`, код у [`database/`](database/), спільна конфігурація — [`.env.example`](.env.example).
Відповідальність: MongoDB (шардінг + реплікація), Elasticsearch (пошук), Redis (кеш), відмовостійкість, тести цієї частини.

> **Стан на 18.12.2026.** Предметну область повністю перенесено на твори/художників/музеї за моделями бекенду.
> Юніт-тести: **105 пройдено, 10 інтеграційних пропущено** (потрібен кластер). **На живому Docker-кластері нічого
> не запускалось**: у середовищі розробки Docker-демон стартував, але Docker Hub заблокований, тож образи
> mongo/elasticsearch/redis не завантажились. Усе, що потребує кластера, позначено нижче як «не перевірено»,
> а для перевірки є точні команди (розділ 8). Результати тестів — лише реальні (розділ 11).

Позначки: **[ПЕРЕВІРЕНО]** — тестами в цьому середовищі · **[НЕ ПЕРЕВІРЕНО]** — потребує запуску кластера.

```
database/
  artdb/                 шар сховищ (СИНХРОННИЙ Python API)
    catalog.py           ArtCatalog — фасад для бекенду: запасні шляхи, кеш, метрики, дозапис ES
    mongo_store.py       MongoDB: схема, індекси, запис, читання, довідники, рекомендації, агрегації, метрики шард
    search.py            Elasticsearch: мапінг, індексація, пошук із фільтрами/сортуванням/підсвічуванням
    cache.py             Redis: кеш запитів (single-flight, версія, TTL, лічильники)
    normalize.py         нормалізація запитів і ключ кешу; правила пагінації та сортування
    breaker.py           circuit breaker
    config.py            Settings (змінні середовища / .env)
    sample.py            тестові дані у форматі моделей бекенду
  infra/
    docker-compose.yml   профілі full і lite (+ Elasticsearch, Redis)
    mongo/indexes.js     шардування колекцій
    es/artworks_index.json   мапінг ES
    elasticsearch/Dockerfile ES 8.13.4 + плагін analysis-ukrainian
  scripts/
    cluster.py           init / status / down / up / failover / verify (працює з PowerShell)
    demo.py              setup / load / search / aggregate / bench / health
  tests/                 юніт-тести + tests/test_integration.py (живий кластер)
```
Бash-скрипти `init-cluster.sh`, `failover_demo.sh`, `rs_status.sh` і `failover_writer.py`/`verify_no_loss.py` замінено
на `scripts/cluster.py`: та сама логіка, але запускається з Windows PowerShell без Git Bash/WSL.

---

## 1. Структура даних

Єдине джерело структури — моделі бекенду `backend/app/domain/models.py`. Ідентифікатор **однаковий скрізь**:
`Artwork.id` (рядок, напр. `"2d0f97bfd81d5624"`) = `_id` у MongoDB = `_id` і поле `id` в Elasticsearch = `id` в API.

| Колекція | Документ у MongoDB | Що повертає API шару (`to_api`) |
|---|---|---|
| `artworks` | `_id`, `title`, `year`, `style`, `material`, `country`, `description`, `artist_id`, `artist_name`, `museum_id`, `museum_name`, `created_at` (BSON Date) + службові `style_lc`, `material_lc`, `country_lc` | рівно поля `Artwork`: `id` замість `_id`, без `*_lc`, `created_at` — ISO 8601 з `+00:00` |
| `artists` | `_id`, `name`, `country`, `style`, `birth_year`, `death_year` (null), `biography` | поля `Artist` |
| `museums` | `_id`, `name`, `city`, `country` | поля `Museum` |

- `*_lc` — нижній регістр `style/material/country`: фільтри не залежать від регістру («ОЛІЯ» = «Олія»), так само як
  в in-memory репозиторії бекенду. В ES те саме робить normalizer `lc`.
- `artist_name`, `museum_name` навмисно дублюються в творі (картка без JOIN; пошук за іменем художника/назвою музею).
- Запис приймає і pydantic-моделі (`model_dump()`), і dict з `id`. Повертає dict — `Artwork(**item)` працює
  (зайві ключі пошуку `score`, `*_html`, `snippets` pydantic ігнорує).

## 2. Колекції, індекси, шардування

**MongoDB**, база `art_catalog`:

| Колекція | Шардування | Індекси (`ensure_indexes`) і навіщо |
|---|---|---|
| `artworks` | **hashed(`_id`)**, 3 шарди | `style_year {style_lc,year,_id}` — фільтр за стилем/епохою + роки + сортування (правило ESR); `year_id {year,_id}` — список без фільтра, сортування ±year; `title_id {title,_id}` — сортування ±title; `artist_title {artist_id,title}` — усі твори художника; `museum_title {museum_id,title}` — усі твори музею; `created_at` — дозапис в ES після збою; `text_search` (text: title×10, artist_name×5, museum_name×5, description×1, мова `none`) — запасний пошук без ES |
| `artists`, `museums` | ні (маленькі довідники на primary-шарді бази) | `name` |
| `failover_probe` | hashed(`_id`) | лише для сценаріїв відмов |

`_id` у кінці складених індексів — стабільний додатковий ключ сортування (однакові роки не «стрибають» між сторінками).

**Elasticsearch**, індекс `artworks` ([мапінг](database/infra/es/artworks_index.json), `dynamic: strict`, 1 шард, 0 реплік — один вузол):
`title`, `description`, `artist_name`, `museum_name` — `text` з аналізатором `ukrainian` (морфологія) + `*.raw` keyword для сортування;
`style`, `material`, `country` — `keyword` з normalizer `lc`; `year` — integer; `id`, `artist_id`, `museum_id` — keyword; `created_at` — date.

**Redis**: ключі `art:<версія>:<search|list|rec>:<sha1>`, лічильники `art:stat:hit|miss`, версія `art:ver`.

## 3. Точні імпорти

Пакет `artdb` лежить у `database/`. Бекенду достатньо додати `database` у `PYTHONPATH` (або `sys.path`) і поставити
залежності з `database/requirements.txt`.
```python
from artdb import ArtCatalog, Settings, ServiceUnavailable      # головне
from artdb import mongo_store as ms                              # низькорівневі функції MongoDB (за потреби)
from artdb.search import ArtSearch                               # низькорівневий ES (за потреби)
from artdb.cache import QueryCache                               # кеш (за потреби)
from artdb.normalize import cache_key, normalize_query           # нормалізація (за потреби)
```

## 4. Сигнатури (ArtCatalog, усе **синхронне**)

```python
ArtCatalog.from_settings(s: Settings | None = None) -> ArtCatalog   # клієнти ліниві: не падає, якщо БД ще не запущені
catalog.setup() -> dict                                             # індекси Mongo + індекс ES, ідемпотентно; при старті

# запис
catalog.save_and_index(items) -> dict          # РЕКОМЕНДОВАНО для пайплайна: Mongo → в ES лише записані в Mongo
catalog.save_artworks(items) -> dict           # лише Mongo; upsert за id (повтор = перезапис, без дублів)
catalog.index_artworks(items) -> dict          # лише ES; не кидає винятків, при збої — pending для resync
catalog.update_artwork(artwork_id: str, fields: dict) -> dict | None   # Mongo + ES (refresh=wait_for) + кеш
catalog.delete_artwork(artwork_id: str) -> bool                        # Mongo + ES + кеш
catalog.upsert_artists(artists) -> int; catalog.upsert_museums(museums) -> int
catalog.resync_search_index(since: datetime | None = None, full: bool = False) -> dict
catalog.resync_if_needed() -> dict | None      # для фонової задачі раз на 5–10 с

# читання
catalog.get_artwork(artwork_id) -> dict | None
catalog.count(exact: bool = False) -> int
catalog.list_artworks(*, style=None, material=None, country=None, year_from=None, year_to=None,
                      sort="year", page=1, page_size=20) -> dict
catalog.search(query="", *, style=None, material=None, country=None, year_from=None, year_to=None,
               sort=None, page=1, page_size=20) -> dict
catalog.get_artist(id) / get_museum(id) -> dict | None
catalog.list_artists() / list_museums() -> list[dict]
catalog.artworks_by_artist(artist_id, page=1, page_size=50) -> dict      # за назвою
catalog.artworks_by_museum(museum_id, page=1, page_size=50) -> dict
catalog.recommend(artwork_id, limit=5) -> list[dict]
catalog.aggregate_by(group_by="style"|"material"|"country"|"artist"|"museum"|"decade", limit=50, **filters) -> list[dict]

# метрики
catalog.health() -> dict;  catalog.cache_stats() -> dict;  catalog.cluster_stats() -> dict;  catalog.counters
```
Правила параметрів: `page` з 1; `page_size` 1..100 (більше — обрізається); `page*page_size > 10000` → `ValueError`;
`sort`: `year | -year | title | -title`, для `search` ще `relevance` (за замовчуванням, якщо є текст; без тексту — `year`);
невідоме сортування → `ValueError`. **Бекенд: `ValueError` → HTTP 400, `ServiceUnavailable` → HTTP 503.**
Помилки запису в MongoDB (`pymongo.errors.PyMongoError`) прокидаються нагору — батч можна безпечно повторити (upsert).

## 5. Приклади викликів (зокрема з asyncio)

```python
import asyncio
from artdb import ArtCatalog, ServiceUnavailable

catalog = ArtCatalog.from_settings()
catalog.setup()
catalog.upsert_artists([{"id": a, "name": n, "country": c, "style": s, "birth_year": b, "death_year": d,
                         "biography": ""} for a, n, c, s, b, d in ARTISTS])          # ARTISTS із generator/data.py
catalog.upsert_museums([{"id": i, "name": n, "city": city, "country": c} for i, n, city, c in MUSEUMS])

# у FastAPI — через потік, щоб не блокувати event loop:
res = await asyncio.to_thread(catalog.search, "моне пейзаж", style="Імпресіонізм", year_from=1870, sort="-year",
                              page=1, page_size=20)
r = await asyncio.to_thread(catalog.save_and_index, batch)      # batch: list[Artwork]
```
Варіанти підключення до портів бекенду (`app/ports/repositories.py`):
- **рекомендовано:** у `Container._write_all` один виклик `await asyncio.to_thread(catalog.save_and_index, batch)`
  (в ES гарантовано йдуть лише записані в Mongo документи);
- якщо лишати окремі порти: `ArtworkWriteRepo.save_batch` → `save_artworks(...)["ok"]`, `SearchRepo.index_batch` →
  `index_artworks(...)["indexed"]` (тоді при частковій помилці Mongo в ES можуть потрапити незаписані документи).
- `list_filtered(style, year_from, year_to, material, country, sort, page, page_size)` →
  `r = list_artworks(...)`, повернути `([Artwork(**i) for i in r["items"]], r["total"])`.
- `SearchRepo.search(query, page, page_size)` → `catalog.search(query, page=page, page_size=page_size)`; фільтри й
  сортування варто додати в порт.
- `GraphRepo` (Neo4j у плані бекенду) поки можна закрити MongoDB: `get_artist`, `get_museum`, `artworks_by_artist`,
  `artworks_by_museum`, `recommend`.
- фонова задача: `while True: await asyncio.to_thread(catalog.resync_if_needed); await asyncio.sleep(10)`.

## 6. Приклади результатів (JSON)

Формати нижче отримано виконанням коду в юніт-середовищі (mongomock + справжній Redis); у `search` — справжній код
розбору відповіді ES, але відповідь ES підставлена (значення ілюстративні).

`save_and_index` / `save_artworks`:
```json
{"received": 3, "ok": 3, "upserted": 3, "modified": 0, "errors": 0, "write_concern_errors": 0,
 "ok_ids": ["2d0f97bfd81d5624", "57c05c868bcd307a", "…"], "failed_ids": [],
 "indexed": 3, "index_errors": 0, "es_available": true}
```
`search` (Elasticsearch):
```json
{"items": [{"id": "bce7717819039518", "title": "Ранкова гавань №42", "year": 1873, "style": "Імпресіонізм",
            "material": "Олія", "country": "Франція", "description": "…", "artist_id": "a001",
            "artist_name": "Клод Моне", "museum_id": "m002", "museum_name": "Музей Орсе",
            "created_at": "2026-12-18T10:19:32.159871+00:00", "score": 7.31,
            "title_html": "Ранкова гавань №42", "artist_name_html": "Клод <mark>Моне</mark>",
            "museum_name_html": "Музей Орсе", "snippets": ["Критики відзначають <mark>пейзаж</mark> і мазок."]}],
 "total": 17, "page": 1, "page_size": 10, "pages": 2, "sort": "relevance", "source": "elasticsearch",
 "degraded": false, "partial": false, "took_ms": 3, "query_normalized": "моне пейзаж"}
```
`list_artworks` (MongoDB) — той самий формат без `score/*_html/snippets`; `"source": "mongo"`.
Деградовані відповіді: `"degraded": true` (запасний рушій, не кешується); `"partial": true, "total": null, "pages": null`
(дані лише з доступних шард). `*_html` і `snippets` екрановані, містять лише `<mark>` — фронтенд може вставляти як HTML.

`cache_stats()`:
```json
{"hits": 1, "misses": 1, "hit_rate": 0.5, "available": true,
 "breaker": {"state": "closed", "open_for_s": 0.0, "failures": 0, "last_error": null}}
```
`health()`:
```json
{"status": "ok",
 "components": {"mongodb": {"available": true, "latency_ms": 1.8},
                "elasticsearch": {"available": true, "status": "green", "nodes": 1, "active_shards": 1, "unassigned_shards": 0},
                "redis": {"available": true, "latency_ms": 1.14}},
 "breakers": {"mongodb-read": {"state": "closed", "open_for_s": 0.0, "failures": 0, "last_error": null},
              "elasticsearch": {"state": "closed", "…": "…"}, "redis": {"state": "closed", "…": "…"}},
 "counters": {},
 "search_index_pending": {"ids": 0, "since": null}}
```
`counters` з'являються після перших збоїв: `mongo_read_errors`, `mongo_write_errors`, `es_errors`,
`fallback_es`, `fallback_mongo_search`, `partial_results`.
`status`: `ok` (усе працює) · `degraded` (щось лежить, але дані віддаються) · `down` (немає ні MongoDB, ні ES).
`cluster_stats()` **[НЕ ПЕРЕВІРЕНО на кластері; формат — із коду розбору]**:
```json
{"shards": {"namespace": "art_catalog.artworks", "sharded": true, "shard_key": {"_id": "hashed"},
            "shards": [{"shard": "sh1", "count": 33412, "size_bytes": 25100000, "host": "sh1/srvA-sh1:27018,…"}, "…"],
            "total": 100000, "chunks": {"sh1": 2, "sh2": 2, "sh3": 2}, "error": null},
 "replicas": {"sh1": {"members": [{"host": "srvA-sh1:27018", "state": "PRIMARY", "ok": true, "ping_ms": 1},
                                  {"host": "srvB-sh1:27018", "state": "UNREACHABLE", "ok": false, "ping_ms": null}, "…"],
                      "has_primary": true, "available": 2, "total": 3}, "…": "…"}}
```

## 7. Змінні середовища та порти

| Змінна | За замовчуванням | Призначення |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017,localhost:27018` | два mongos (у lite працює лише перший — це нормально) |
| `MONGO_DB` | `art_catalog` | база |
| `ES_URL` / `ES_INDEX` | `http://localhost:9200` / `artworks` | Elasticsearch |
| `ES_ANALYZER` | `ukrainian` | `standard`, якщо образ без плагіна |
| `REDIS_URL` | `redis://localhost:6379/0` | кеш |
| `CACHE_TTL` | `60` | TTL кешу, с (±10%) |
| `MONGO_READ_TIMEOUT_S` / `MONGO_WRITE_TIMEOUT_S` | `2` / `20` | межі очікування (запис переживає вибори primary) |
| `ES_TIMEOUT_S` / `BREAKER_COOLDOWN_S` | `2` / `5` | таймаут ES; пауза після збою компонента |
| `MONGOS_A_PORT`, `MONGOS_B_PORT`, `ES_PORT`, `REDIS_PORT`, `ES_HEAP` | `27017`, `27018`, `9200`, `6379`, `512m` | порти хоста й пам'ять ES (для compose) |
| `REDIS_TEST_URL` | `redis://localhost:6379/15` | лише тести на Windows (окрема БД 15) |
| `RUN_INTEGRATION` | — | `1` — запускати інтеграційні тести |

Python читає змінні середовища, а якщо їх немає — файл `.env` у корені репозиторію. Секретів немає: усі сервіси
локальні й **без автентифікації** (навчальний стенд, не публікувати в мережу).

## 8. Запуск на Windows (PowerShell)

Потрібно: Docker Desktop (WSL2), Python 3.11+. Команди — з кореня репозиторію.
```powershell
# 0) локальна служба MongoDB займає 27017? (PowerShell від адміністратора)    або змініть MONGOS_A_PORT і MONGO_URI у .env
 # Не зупиняйте чужі служби без перевірки; за потреби узгодьте інший порт.
# 1) конфіг і Python
if (!(Test-Path .env)) { Copy-Item database/.env.example .env }
cd database
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # якщо заблоковано: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
python -m pytest -q                   # юніт-тести; тести кешу беруть Redis з Docker (БД 15), інакше пропускаються
# 2) кластер: lite (≈3 ГБ) або full (≈6 ГБ, реплікація й відмови серверів)
cd infra
docker compose -p art-catalog-lite --profile lite up -d --build  # full: -p art-catalog-full --profile full
cd ..
python -m scripts.cluster init --mode lite         # або --mode full
python -m scripts.cluster status
# 3) дані й перевірки
python -m scripts.demo load --n 10000
python -m scripts.demo search "моне пейзаж" --style Імпресіонізм --sort -year
$env:RUN_INTEGRATION = "1"; python -m pytest -m integration -v; Remove-Item Env:RUN_INTEGRATION
python -m scripts.demo aggregate --by style        # агрегація по шардах + explain
python -m scripts.demo bench --n 20000 --threads 4 # 1 шарда vs 3 шарди (+ --indexes)
python -m scripts.cluster failover server:B --n 20000     # лише full; див. розділ 10
docker stats --no-stream                           # фактичні ОЗП/CPU кожного контейнера (для звіту)
# 4) зупинка
cd infra; docker compose -p art-catalog-lite --profile lite stop  # контейнери та volumes збережені
```
- Перша збірка ES завантажує плагін з інтернету. Якщо не вдалося: у compose замінити `build: ./elasticsearch` на
  `image: docker.elastic.co/elasticsearch/elasticsearch:8.13.4` і в `.env` поставити `ES_ANALYZER=standard`.
- Профіль full на ноутбуці з 16 ГБ: дайте WSL2 більше пам'яті — файл `%UserProfile%\.wslconfig`: `[wsl2]` `memory=8GB`,
  потім `wsl --shutdown`. На 8 ГБ — лише lite.
- Профілі мають окремі Compose-проєкти art-catalog-lite і art-catalog-full, з окремими томами MongoDB, ES, Redis.
  Одночасний запуск заборонений через однакові порти. Зупиніть попередній профіль командою stop,
  потім запустіть інший. Не видаляйте томи і не переносьте дані між профілями автоматично.
- Кирилиця в консолі виглядає «кракозябрами» → `$env:PYTHONIOENCODING = "utf-8"` або Windows Terminal.

**Ресурси — оцінка, НЕ виміряно** (виміряти `docker stats` і внести у звіт): mongod з `--wiredTigerCacheSizeGB 0.25`
≈ 0.3–0.45 ГБ кожен; ES (heap 512m) ≈ 0.8–1 ГБ; Redis ≤ 0.26 ГБ. **full** (12 mongod + 2 mongos) ≈ 5.5–6.5 ГБ,
**lite** (4 mongod + 1 mongos) ≈ 2.5–3 ГБ. `--oplogSize` обмежено (512/256 МБ), щоб кожен вузол не зайняв гігабайти диска.

## 9. Метрики (для `/api/stats` і `/api/health` бекенду)

| Що | Як отримати |
|---|---|
| статус MongoDB / ES / Redis, затримка, помилки | `catalog.health()["components"]`, `["breakers"]`, `["counters"]` |
| кількість документів на кожній шарді, чанки | `catalog.cluster_stats()["shards"]` (через mongos: `$collStats` + `config.chunks`) |
| стан реплік (PRIMARY/SECONDARY/UNREACHABLE) | `catalog.cluster_stats()["replicas"]` (погляд mongos: `connPoolStats`); у консолі — `python -m scripts.cluster status` (`rs.status()` кожного replica set, з відставанням secondary в секундах) |
| cache hits / misses / hit rate | `catalog.cache_stats()` (лічильники в Redis — спільні для всіх воркерів); скинути: `catalog.cache.reset_stats()` |
| скільки документів чекає дозапису в ES | `catalog.health()["search_index_pending"]` |
| кількість творів | `catalog.count()` (миттєво з метаданих) |

`health()` при відкритому breaker не чекає таймаут — UI можна опитувати раз на секунду. `cluster_stats()` важчий —
раз на 3–5 с.

## 10. Сценарії відмови та відновлення

Механізми: (1) **реплікація** MongoDB — 3 вузли на шарду, вибори primary; (2) **шардінг** hashed(`_id`) — дані
розподілені, втрата однієї шарди не зупиняє інші; (3) **окремий пошуковий рушій** ES — читання/пошук, коли MongoDB
частково недоступна; (4) **circuit breaker + короткі таймаути** — немає нескінченного очікування; (5) **ідемпотентний
upsert** — повтор будь-якого батча безпечний, тому збій = «повторити», а не «втрата».

Очікувана поведінка нижче — з семантики MongoDB/ES та коду; **на кластері ще НЕ перевірена**. Кожен рядок
перевіряється командою `python -m scripts.cluster failover <ціль>`: вона пише N документів, паралельно читає за id
і шукає в ES, у потрібний момент вимикає ціль, вмикає назад, чекає відновлення, перевіряє «втрачено: 0» і розподіл по
шардах, а посекундну статистику (запис/читання/пошук, p95) зберігає в `database/results/*.csv` для графіків звіту.

| Ціль (команда) | Що відбувається | Запис | Читання / пошук | Відновлення |
|---|---|---|---|---|
| **1. Одна репліка-secondary** `replica:srvC-sh1` | у sh1 лишається 2 з 3 | без пауз (w=majority = 2 вузли) | без змін | вузол стає SECONDARY і доганяє дані з oplog |
| **1а. Репліка-PRIMARY** `primary:sh1` | вибори в sh1 (~10–12 с) | пауза лише для документів sh1; клієнт чекає (retryWrites, таймаут 20 с) | читання за id з secondary (secondaryPreferred/primaryPreferred) | вузол повертається SECONDARY, доганяє oplog; через priority 2 потім знову забирає PRIMARY (ще одна коротка пауза) |
| **2. Цілий сервер** `server:B` (srvB-sh1, srvB-sh2, srvB-cfg) | мінус по 1 вузлу в sh1, sh2, cfg; sh3 не зачеплено | короткі паузи там, де на B був primary (за замовчуванням sh2), далі повний запис | працює | усі вузли сервера доганяють oplog; «втрачено: 0» |
| **3. Ціла шарда** `shard:sh2` (усі 3 вузли) | ≈1/3 даних недоступна | 2/3 документів пишуться далі; документи sh2 — у черзі повторів скрипта (у бекенді — retry Арсенія) | читання за id з sh1/sh3 працює; списки → ES (повні дані, `degraded`); якщо ES теж лежить → `partial` лише з sh1+sh3; **пошук ES — повністю** | sh2 стартує з тими ж даними (volumes), обирає primary, черга дописується; «втрачено: 0» |
| два сервери A і C | у sh1 лишається 1 з 3 → **немає primary** | запис на sh1 стоїть | читання з вцілілого secondary sh1 **ще працює** (на відміну від сценарію 3) | після повернення одного з серверів — вибори |
| `service:mongos-a` | — | pymongo переходить на mongos-b (обидва в `MONGO_URI`) | так само | — (у lite mongos один — там це єдина точка відмови) |
| `service:elasticsearch` | — | Mongo пише далі; ES-частина — `pending` | пошук → MongoDB `$text` (без морфології, `degraded`, не кешується) | `resync_if_needed()` дозаписує пропущене; після рестарту бекенду pending губиться → `resync_search_index(since=…)` або `full=True` |
| `service:redis` | — | без змін | без кешу: усі запити в БД; breaker 5 с, тож без затримок | кеш наповнюється знову |

**Чому сценарії 1, 2 і 3 різні (для захисту):** втрата репліки чи сервера знімає **по одному вузлу** з replica set —
більшість (2 з 3) лишається, тож шарда далі приймає запис після виборів і даних не втрачено (кожен підтверджений
w=majority запис є мінімум на 2 вузлах). Недоступна **ціла шарда** — це втрата всіх копій частини даних: ні запис, ні
читання цих документів неможливі, поки вона не повернеться; система лише продовжує працювати з рештою (інші шарди + ES).
Розклад full (sh1: A,B,C · sh2: B,C,D · sh3: A,C,D · cfg: A,B,D) гарантує, що жоден **один** сервер не забирає більшість
жодного replica set (перевірено тестом `test_topology.py`); два сервери — уже можуть (там же, чесний тест межі).

## 11. Реальні результати тестування

Середовище: Linux, Python 3.13.18, pymongo 4.20.3, elasticsearch-py 8.19.3, redis-py 8.2.1, mongomock 4.3.0,
redis-server 7.0.15. Команда `python -m pytest -q` у `database/`: **105 passed, 10 skipped** (skipped — інтеграційні).

| Файл | Тестів | Що перевіряє |
|---|---|---|
| `test_normalize.py` | 22 | відмінки/порядок слів/регістр → один ключ; ключ змінюється від КОЖНОГО параметра (запит, кожен фільтр, sort, page, page_size); ліміти пагінації й сортування |
| `test_cache.py` | 15 | справжній Redis: hit/miss, TTL, версія, single-flight (8 потоків → 1 обчислення), швидкий fail-open, breaker, деградовані відповіді не кешуються |
| `test_mongo_store.py` | 22 | mongomock: `_id` = id бекенду, повторний запис того самого id (без дублів, перезапис), 8 паралельних писачів (200 унікальних id, без втрат), часткова помилка bulk і write concern, фільтри змінюють total і pages, стабільне сортування, update/delete, довідники, рекомендації, агрегація, розбір `$collStats` і `connPoolStats` |
| `test_search_query.py` | 16 | побудова ES-запиту (нормалізований текст, cross_fields AND, фільтри без регістру, 6 варіантів сортування з `id`), розбір відповіді, екранування HTML, мапінг = поля моделі |
| `test_catalog.py` | 16 | фасад: ES лежить → пошук у MongoDB; MongoDB лежить → списки й картка з ES; ціла шарда → `partial`; усе лежить → `ServiceUnavailable`; update/delete оновлюють ES і кеш; запис при лежачому ES + дозапис після відновлення; Redis лежить → відповіді без затримки |
| `test_topology.py` | 11 | compose ↔ `cluster.py`; втрата будь-якого одного сервера лишає більшість; два сервери — ні |
| `test_config.py` | 3 | змінні середовища, `.env`, узгоджені назви |
| `test_integration.py` | 10 | **пропущено** — потрібен кластер |

Додатково виміряно (справжні клієнти pymongo/ES/Redis на порт, де нічого немає): перший запит `get_artwork` —
**2.01 с** → `ServiceUnavailable` (межа = `MONGO_READ_TIMEOUT_S`), наступні `search` — 0.04 с, `list_artworks` і
`health` — 0.00 с (breaker'и). Тести кешу також пройдено на окремому Redis (БД 15) без `redis-server` у PATH —
шлях для Windows (31 passed, БД 0 не зачеплено). `docker compose --profile full|lite config` — валідний
(16 / 7 сервісів). JS, що `cluster.py` надсилає в mongosh, і `indexes.js` — перевірено на синтаксис (node).
`cluster.py --dry-run init` друкує очікувані команди. pyflakes — без зауважень.

**[НЕ ПЕРЕВІРЕНО]** (немає образів у середовищі розробки): запуск compose, `cluster.py init`, ES з плагіном і мапінг,
10 інтеграційних тестів, усі сценарії відмов, бенчмарк 1 vs 3 шарди, explain агрегації, розбір `connPoolStats`
на справжньому mongos, споживання ОЗП/CPU. Перший запуск може потребувати дрібних правок — найімовірніше в
`cluster.py init` (очікування/таймінги) і в мапінгу ES.

## 12. Що ще не реалізовано / відкриті питання

- Результати на живому кластері (розділ 11) — перше, що треба зробити; цифри внести у звіт із `database/results/`.
- **Завдання №14:** я трактував його як «агрегація даних з кількох шард» (`aggregate_by` + `explain_aggregation`:
  часткові `$group` на кожній шарді, злиття на mongos). Якщо в методичці інше формулювання — уточніть.
- Neo4j (графова БД для зв'язків/рекомендацій, бонус +5 за >3 БД) — не додавав; зараз ці запити закриває MongoDB.
- Власне консистентне хешування (бонус) — ні; використано вбудований hashed-шардінг MongoDB.
- Сортування за назвою — за кодами Unicode (`Є`, `І`, `Ї` стоять не за абеткою). Виправлення: collation `uk` у
  MongoDB і плагін ICU в ES.
- Навантажувальні тести (Locust є в залежностях бекенду), «останні пошукові запити» для UI — частина бекенду.
- `pending` для дозапису ES живе в пам'яті процесу бекенду (після рестарту — `resync_search_index(full=True)`).
- Автентифікація/TLS для MongoDB, ES, Redis — немає (локальний навчальний стенд).

## 13. Архітектурні рішення (для захисту)

- **Polyglot persistence.** MongoDB — джерело істини й швидке читання за ключем; ES — повнотекстовий пошук
  (інвертований індекс, морфологія, підсвічування); Redis — кеш нормалізованих запитів. Кожна БД — під свій тип запиту.
- **Ключ шардування hashed(`_id`).** Генератор пише монотонно; hashed рівномірно розкидає запис по 3 шардах (немає
  «гарячої» шарди), читання за id — на одну шарду. Ціна: фільтри й списки — scatter-gather по всіх шардах (паралельно).
  Альтернатива `{style, _id}` дала б цільові запити за стилем, але перекіс (10 стилів, нерівна кількість творів).
- **Реплікація 3 вузли на шарду.** 3 — мінімум для більшості (2 з 3) після втрати одного вузла; 2 вузли не
  обирають primary без арбітра. Запис іде лише в PRIMARY; secondary отримують його **асинхронно** з oplog. Запис
  `w=majority, j=true` повертає «ОК» лише після підтвердження 2 вузлами — такий запис не відкотиться після виборів.
  Читання: списки/пошук/агрегації — `secondaryPreferred` (розвантаження primary, читання навіть без primary;
  eventual consistency — відставання на мілісекунди); картка твору — `primaryPreferred` (свіжа після редагування).
- **CAP.** Шарда MongoDB — CP: під час виборів (~10 с) запис на неї недоступний, зате без розходження даних. ES із
  кешем — ближче до AP: відповідає завжди, але може трохи відставати від Mongo (refresh 1 с, pending після збою).
- **Розміщення реплік на 4 «серверах».** Кожен replica set — на 3 різних серверах, бажані primary шард — на різних
  серверах (A, B, D), щоб запис навантажував різні машини.
- **Індекси за правилом ESR** (Equality → Sort → Range) + `_id` як стабільний ключ сортування. Кожен індекс
  сповільнює запис — тому їх мінімум; `bench --indexes` показує ціну.
- **Ідемпотентний upsert за детермінованим id.** Повтор батча після будь-якого збою не створює дублів — основа
  «жодних втрат» при відмовах. `unordered` bulk: помилка одного документа (напр. недоступна шарда) не зупиняє решту.
- **Нормалізація для кешу і пошуку:** нижній регістр, апострофи, стоп-слова, лематизація pymorphy3, сортування лем.
  У ES йде **той самий** нормалізований рядок, тож однаковий ключ кешу ⇒ гарантовано однакова відповідь.
- **Кеш:** ключ = запит + усі фільтри + сортування + сторінка; версія для миттєвої інвалідації за O(1) після
  update/delete; single-flight проти stampede; TTL 60 с з розкидом; деградовані відповіді не кешуються.
- **Відмовостійкість читання:** ланцюжки ES → Mongo `$text` → Mongo partial та Mongo → ES → Mongo partial; circuit
  breaker; таймаути через `pymongo.timeout` (читання 2 с, запис 20 с — переживає вибори primary).
- **Узгодженість Mongo ↔ ES:** спершу Mongo, в ES — лише записане; збій ES → pending → `resync`.
- **ES: 1 шард, 0 реплік** — один вузол; шарди ES дають виграш лише на кількох вузлах, а для 10⁵–10⁶ коротких
  документів одного шарда досить (і оцінки релевантності точніші).
- **Глибина пагінації ≤ 10 000** (ліміт ES `max_result_window`; у Mongo `skip` теж дорогий) → 400.
- **Синхронний API + `asyncio.to_thread`** у бекенді: простіше й надійніше, ніж два набори драйверів; пул потоків
  asyncio достатній для ~10³ запитів/с; асинхронні драйвери (motor, AsyncElasticsearch) — можливе покращення.
- **Профілі full / lite:** full — для демонстрації реплікації й відмов серверів; lite — щоб розробка й шардінг
  (3 шарди) працювали на ноутбуці з 8 ГБ.
- **1 шарда vs 3 шарди на одному ноутбуці** (`bench`): шарди ділять ті самі CPU й диск, а mongos додає маршрутизацію,
  тож виграш може бути малим або навіть від'ємним; шардінг масштабує запис, коли шарди на різних машинах.

---

### Передати Арсенію (бекенд)
1. Закріпити в `backend/requirements.txt`: `elasticsearch[async]>=8.12,<9` — клієнт 9.x не працює з сервером ES 8.13.
2. Підключення: `sys.path` + `from artdb import ArtCatalog`; при старті `catalog.setup()`, `upsert_artists/museums`
   з `generator/data.py`; виклики через `asyncio.to_thread` (розділ 5).
3. `_write_all` → `save_and_index`; фонова `resync_if_needed` раз на 10 с; retry батчів при `PyMongoError` безпечний.
4. `ValueError` → 400, `ServiceUnavailable` → 503; `None` з `get_*` → 404.
5. `/api/stats` і `/api/health`: `health()`, `cache_stats()`, `cluster_stats()`, `count()` (розділ 9).
6. Не викликати `invalidate_cache()` на кожен батч генератора (hit rate → 0); фасад сам робить це на update/delete.

### Передати Миколі (фронтенд)
1. Відповіді списку й пошуку: `items`, `total`, `page`, `page_size`, `pages`, `sort`, `source`, `degraded`, `partial`.
2. `title_html`, `artist_name_html`, `museum_name_html`, `snippets` — безпечний HTML з `<mark>`; решту полів — як текст.
3. `degraded: true` → показати «спрощений режим»; `partial: true` → «частина даних тимчасово недоступна», `total` = null.
4. Сортування: `relevance` (лише з текстом), `year`, `-year`, `title`, `-title`; сторінки з 1; `page_size` ≤ 100;
   `page × page_size ≤ 10000`.
5. Фільтри `style`, `material`, `country` — без урахування регістру; `year_from`/`year_to` — включно.
