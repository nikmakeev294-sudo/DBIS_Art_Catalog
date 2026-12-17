# DATABASE_HANDOFF — частина «Бази даних, індекси, пошук, кеш, шардінг» (Артем)

Гілка: `database`. Код — у папці [`database/`](database/), спільна конфігурація — [`.env.example`](.env.example) у корені.

## ⚠ Розбіжність теми — прочитати першим
Реалізація зроблена під тимчасову тему **«Книги та Автори»** (її припущено, коли тему ще не було обрано). Репозиторій
називається **Art Catalog** («Artworks and Artists»). Зараз у коді: колекції `books`/`authors`, поля `author_ids`, `author_names`, `genres`, `year`, `awards`,
ES-індекс `books`. Шардінг, кеш, нормалізація запитів, інфраструктура та тести від теми НЕ залежать. Щоб перейти на твори й митців, треба змінити:

| Що | Де |
|---|---|
| назви колекцій та індексів (`books`, `authors`) | `database/bookdb/mongo_store.py`, `database/infra/mongo/indexes.js`, `database/infra/es/books_index.json` (+ `ES_INDEX`) |
| поля документа (`genres`, `author_*`, `awards`, `synopsis`) | `mongo_store.py::BOOK_INDEXES`, `search.py::index_books` і мапінг ES |
| тестові дані й назви в тестах | `database/tests/` |

Це механічна заміна без зміни логіки; зробимо її після того, як бекенд (Арсеній) визначить модель даних.

## Що тут є
```
database/
  bookdb/            шар сховищ: mongo_store.py, search.py (ES), cache.py (Redis), normalize.py, config.py
  infra/             docker-compose.yml (Mongo: 3 шарди × 3 репліки + config RS + 2 mongos, Elasticsearch, Redis),
                     mongo/init-cluster.sh, mongo/indexes.js, es/books_index.json, elasticsearch/Dockerfile
  scripts/           setup_es.py, failover_demo.sh, failover_writer.py, verify_no_loss.py, rs_status.sh
  tests/             юніт-тести (без кластера) + integration (потребують кластера)
  requirements.txt, pytest.ini
.env.example         порти й рядки підключення (спільні для бекенду та інфраструктури)
```
Розклад реплік (4 «сервери» A–D): sh1 на A,B,C · sh2 на B,C,D · sh3 на A,C,D · config на A,B,D → можна вимкнути будь-який один сервер.

## Запуск
Потрібні: Docker (≈6–8 ГБ ОЗП для всього стеку), Python 3.10+.
```bash
cp .env.example .env && set -a && source .env && set +a      # порти та підключення
cd database && python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cd infra && docker compose up -d --build && ./mongo/init-cluster.sh && cd ..
python -m scripts.setup_es                                    # індекс Elasticsearch
pytest                                                        # юніт-тести (без кластера)
RUN_INTEGRATION=1 pytest -m integration                       # на живому кластері
./scripts/failover_demo.sh B 20000                            # демонстрація: вимкнути сервер B під записом
```
Windows: `.sh`-файли мають бути з LF (`database/.gitattributes` це забезпечує при клонуванні). Якщо порт 27017 зайнятий локальною MongoDB — змініть
`MONGOS_A_PORT` і `MONGO_URI` у `.env`.

## Контракт для бекенду (Арсеній) і фронтенду (Микола)
```python
from bookdb.config import Settings; from bookdb import mongo_store as ms
from bookdb.search import BookSearch; from bookdb.cache import QueryCache, make_client
from bookdb.normalize import cache_key

S = Settings(); db = ms.connect(S.mongo_uri)[S.mongo_db]; ms.ensure_indexes(db)
r = ms.bulk_insert_books(db, docs)  # {"inserted","duplicates","errors","write_concern_errors","inserted_ids"}
bs.index_books([d for d in docs if d["_id"] in set(r["inserted_ids"])])   # в ES — лише успішно записані
cache = QueryCache(make_client(S.redis_url), ttl=S.cache_ttl)
res = cache.get_or_compute(cache_key("search", q, {"genres": g}, page, size),
                           lambda: bs.search(q, g, None, None, page, size))
# res = {total, page, size, took_ms, hits:[{id, title, authors, genres, year, title_html, snippets[]}]}
cache.stats()   # {hit, miss, ratio, available}
```
Домовленості:
- Жанри зберігаються й фільтруються в нижньому регістрі (нормалізується автоматично).
- `_id`: у Mongo — `ObjectId` (або int/str як є), в API та ES — рядок; `get_book`/`books_by_author`/`recommend` приймають рядок-hex.
- `title_html` і `snippets` екрановані, містять лише `<mark>…</mark>` — фронтенд може вставляти як HTML.
- `page*size > 10000` → `ValueError` (ліміт ES); бекенд має віддати 400.
- `cache.invalidate_all()` викликати рідко (після завершення імпорту), не на кожен батч генератора — інакше hit ratio ≈ 0.
- Якщо Redis недоступний, кеш обходиться автоматично (запити йдуть у БД).

## Що перевірено, а що ні
- **Перевірено:** юніт-тести (`pytest` у `database/`): нормалізація та ключі кешу, кеш на справжньому Redis, побудова ES-запитів і розбір відповіді (на заглушці), логіка репозиторію на `mongomock`; синтаксис bash-скриптів; YAML compose; відсутність секретів.
- **НЕ запускалось (немає Docker у середовищі розробки):** docker-compose, `init-cluster.sh`, ES з плагіном `analysis-ukrainian`, 4 інтеграційні тести, `failover_demo.sh`. Перший запуск на машині з Docker може потребувати дрібних правок.

## Безпека й обмеження
- Секретів у репозиторії немає. Mongo, Elasticsearch і Redis у compose працюють **без автентифікації** — лише для локальної розробки/навчального стенду, не для публікації в мережу.
- Не зроблено (бонуси): власний consistent hashing, Neo4j; навантажувальні тести — спільна задача.
