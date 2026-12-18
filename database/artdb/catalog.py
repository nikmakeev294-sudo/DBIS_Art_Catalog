"""ArtCatalog — єдина точка входу шару БД для бекенду: MongoDB + Elasticsearch + Redis із запасними шляхами.

СИНХРОННИЙ API. З FastAPI/asyncio викликати так:  await asyncio.to_thread(catalog.search, "моне", style="Імпресіонізм")

Відмовостійкість читання (кожен крок обмежений таймаутом, недоступний компонент пропускається circuit breaker'ом):
  search(...)        Elasticsearch → MongoDB $text → MongoDB $text з доступних шард (partial)
  list_artworks(...) MongoDB → Elasticsearch → MongoDB з доступних шард (partial)
  get_artwork(id)    MongoDB (primaryPreferred) → Elasticsearch
Деградовані відповіді (degraded=True) НЕ кешуються, щоб після відновлення одразу повернулась повна якість.
Запис: MongoDB — джерело істини; в ES індексуються лише записані в Mongo документи. Якщо ES недоступний,
фасад запам'ятовує, що треба дозаписати (pending), і resync_search_index() доганяє індекс після відновлення.
"""
import logging
import threading
from collections import Counter
from datetime import datetime

import pymongo
from elasticsearch import ApiError, TransportError
from pymongo.errors import ConnectionFailure, PyMongoError
from redis import RedisError

from . import mongo_store as ms
from .breaker import Breaker
from .cache import QueryCache, make_client as make_redis
from .config import Settings
from .normalize import cache_key, check_sort, page_params
from .search import ArtSearch, make_client as make_es

log = logging.getLogger("artdb.catalog")
ES_ERRORS = (ApiError, TransportError)


class ServiceUnavailable(RuntimeError):
    """Жоден зі сховищ не зміг відповісти (бекенд → HTTP 503)."""


def _not_degraded(res) -> bool:
    return not (isinstance(res, dict) and res.get("degraded"))


class ArtCatalog:
    def __init__(self, db, search: ArtSearch | None = None, cache: QueryCache | None = None,
                 settings: Settings | None = None):
        self.s = settings or Settings()
        self.db, self.es, self.cache = db, search, cache
        self.mongo_breaker = Breaker("mongodb-read", self.s.breaker_cooldown_s)
        self.es_breaker = Breaker("elasticsearch", self.s.breaker_cooldown_s)
        self.counters = Counter()
        self._lock = threading.Lock()
        self._pending_since = None          # найменший created_at батча, що не потрапив в ES
        self._pending_ids = set()           # id оновлених/видалених творів, яких ще немає в ES

    @classmethod
    def from_settings(cls, s: Settings | None = None) -> "ArtCatalog":
        """Створює клієнтів (підключення ліниві: конструктор не падає, якщо щось ще не запущено)."""
        s = s or Settings()
        db = ms.connect(s.mongo_uri, s.mongo_write_timeout_s)[s.mongo_db]
        search = ArtSearch(make_es(s.es_url, s.es_timeout_s), s.es_index, s.es_analyzer)
        cache = QueryCache(make_redis(s.redis_url), ttl=s.cache_ttl, cooldown=s.breaker_cooldown_s)
        return cls(db, search, cache, s)

    def setup(self) -> dict:
        """Індекси MongoDB та індекс ES (ідемпотентно). Викликати один раз при старті бекенду."""
        out = {}
        try:
            with pymongo.timeout(self.s.mongo_write_timeout_s):
                ms.ensure_indexes(self.db)
            out["mongo"] = "ok"
        except PyMongoError as e:
            out["mongo"] = f"error: {e}"
        try:
            out["elasticsearch"] = "created" if self.es.ensure_index() else "exists"
        except ES_ERRORS as e:
            out["elasticsearch"] = f"error: {e}"
        return out

    # ------------------------------------------------------------ службове
    def _count(self, name):
        with self._lock:
            self.counters[name] += 1

    def _mongo_read(self, fn, *a, **kw):
        if not self.mongo_breaker.allow():
            raise PyMongoError("mongodb-read breaker open")
        try:
            with pymongo.timeout(self.s.mongo_read_timeout_s):
                return fn(self.db, *a, **kw)
        except PyMongoError as e:
            self._count("mongo_read_errors")
            if isinstance(e, ConnectionFailure):       # mongos недоступний; помилка окремої шарди breaker не відкриває
                self.mongo_breaker.fail(e)
            raise

    def _es_call(self, fn, *a, **kw):
        if self.es is None or not self.es_breaker.allow():
            raise TransportError("elasticsearch breaker open")
        try:
            return fn(*a, **kw)
        except ES_ERRORS as e:
            self._count("es_errors")
            self.es_breaker.fail(e)
            raise

    def _cached(self, key, compute):
        if self.cache is None:
            return compute()
        return self.cache.get_or_compute(key, compute, cacheable=_not_degraded)

    def _mark_pending(self, docs=(), ids=()):
        with self._lock:
            for d in docs:
                ca = ms.to_doc(d)["created_at"]
                self._pending_since = ca if self._pending_since is None else min(self._pending_since, ca)
            self._pending_ids.update(str(i) for i in ids)

    # ------------------------------------------------------------ запис
    def save_artworks(self, items) -> dict:
        """Лише MongoDB (див. ms.save_artworks). PyMongoError при повній недоступності — повторіть батч пізніше."""
        try:
            with pymongo.timeout(self.s.mongo_write_timeout_s):
                return ms.save_artworks(self.db, items)
        except PyMongoError:
            self._count("mongo_write_errors")
            raise

    def index_artworks(self, items) -> dict:
        """Лише Elasticsearch. Не кидає винятків: якщо ES недоступний, документи позначаються pending для resync."""
        items = list(items)
        try:
            ok, failed = self._es_call(self.es.index_artworks, items)
        except ES_ERRORS as e:
            self._mark_pending(docs=items)
            return {"indexed": 0, "index_errors": len(items), "es_available": False, "error": str(e)[:200]}
        if failed:
            failed_set = set(failed)
            self._mark_pending(docs=[a for a in items if ms.to_doc(a)["_id"] in failed_set])
        return {"indexed": ok, "index_errors": len(failed), "es_available": True}

    def save_and_index(self, items) -> dict:
        """Рекомендований шлях для пайплайна генератора: Mongo → в ES лише успішно записані."""
        items = list(items)
        r = self.save_artworks(items)
        ok = set(r["ok_ids"])
        r.update(self.index_artworks([a for a in items if ms.to_doc(a)["_id"] in ok]))
        return r

    def update_artwork(self, artwork_id, fields: dict):
        """Оновлює Mongo, переіндексовує документ в ES (refresh=wait_for) і знецінює кеш. None — якщо id немає."""
        with pymongo.timeout(self.s.mongo_write_timeout_s):
            doc = ms.update_artwork(self.db, artwork_id, fields)
        if doc is not None:
            try:
                self._es_call(self.es.index_artworks, [doc], refresh="wait_for")
            except ES_ERRORS:
                self._mark_pending(ids=[artwork_id])
            self.invalidate_cache()
        return doc

    def delete_artwork(self, artwork_id) -> bool:
        with pymongo.timeout(self.s.mongo_write_timeout_s):
            deleted = ms.delete_artwork(self.db, artwork_id)
        try:
            self._es_call(self.es.delete, artwork_id)
        except ES_ERRORS:
            self._mark_pending(ids=[artwork_id])
        self.invalidate_cache()
        return deleted

    def upsert_artists(self, artists) -> int:
        with pymongo.timeout(self.s.mongo_write_timeout_s):
            return ms.upsert_artists(self.db, artists)

    def upsert_museums(self, museums) -> int:
        with pymongo.timeout(self.s.mongo_write_timeout_s):
            return ms.upsert_museums(self.db, museums)

    def invalidate_cache(self) -> None:
        if self.cache is not None:
            self.cache.invalidate_all()

    def resync_search_index(self, since: datetime | None = None, full: bool = False, batch: int = 1000) -> dict:
        """Доганяє Elasticsearch після його недоступності: pending-id + усе, що створено починаючи з since
        (за замовчуванням — з першого батча, що не потрапив в ES). full=True — переіндексувати всю колекцію."""
        with self._lock:
            ids, self._pending_ids = set(self._pending_ids), set()
            since = since or self._pending_since
            self._pending_since = None
        indexed = deleted = 0
        try:
            for i in ids:
                doc = ms.get_artwork(self.db, i)
                if doc is None:
                    deleted += bool(self.es.delete(i, refresh=False))
                else:
                    indexed += self.es.index_artworks([doc])[0]
            if since is not None or full:
                q = {} if full else {"created_at": {"$gte": since}}
                buf = []
                for d in self.db[ms.ARTWORKS].find(q).sort("created_at", 1):
                    buf.append(d)
                    if len(buf) >= batch:
                        indexed += self.es.index_artworks(buf)[0]
                        buf = []
                if buf:
                    indexed += self.es.index_artworks(buf)[0]
        except (*ES_ERRORS, PyMongoError):
            with self._lock:                     # не вийшло — повертаємо позначки, спробуємо пізніше
                self._pending_ids |= ids
                if since is not None:
                    self._pending_since = since if self._pending_since is None else min(self._pending_since, since)
            raise
        return {"indexed": indexed, "deleted": deleted, "since": since.isoformat() if since else None, "full": full}

    def resync_if_needed(self):
        """Для фонової задачі бекенду (раз на 5–10 с): якщо є pending і ES знову відповідає — дозаписати."""
        with self._lock:
            pending = bool(self._pending_ids) or self._pending_since is not None
        if not pending or self.es is None or not self.es_breaker.allow():
            return None
        try:
            return self.resync_search_index()
        except (*ES_ERRORS, PyMongoError) as e:
            self.es_breaker.fail(e)
            return None

    # ------------------------------------------------------------ читання
    def get_artwork(self, artwork_id):
        try:
            return self._mongo_read(ms.get_artwork, artwork_id)
        except PyMongoError:
            pass
        try:
            self._count("fallback_es")
            return self._es_call(self.es.get, artwork_id)
        except ES_ERRORS as e:
            raise ServiceUnavailable("MongoDB і Elasticsearch недоступні") from e

    def count(self, exact: bool = False) -> int:
        try:
            return self._mongo_read(ms.count, exact)
        except PyMongoError:
            pass
        try:
            return self._es_call(self.es.count)
        except ES_ERRORS as e:
            raise ServiceUnavailable("MongoDB і Elasticsearch недоступні") from e

    @staticmethod
    def _filters(style, material, country, year_from, year_to) -> dict:
        return {"style": style, "material": material, "country": country,
                "year_from": None if year_from in (None, "") else int(year_from),
                "year_to": None if year_to in (None, "") else int(year_to)}

    def list_artworks(self, *, style=None, material=None, country=None, year_from=None, year_to=None,
                      sort="year", page=1, page_size=20) -> dict:
        """Список творів: фільтри, сортування year|-year|title|-title (+id), пагінація з 1. Кешується."""
        f = self._filters(style, material, country, year_from, year_to)
        sort = check_sort(sort) or "year"
        page, page_size = page_params(page, page_size)
        key = cache_key("list", "", f, page, page_size, sort)
        return self._cached(key, lambda: self._list_uncached(f, sort, page, page_size))

    def _list_uncached(self, f, sort, page, page_size):
        try:
            return self._mongo_read(ms.list_artworks, **f, sort=sort, page=page, page_size=page_size)
        except PyMongoError:
            pass
        try:
            res = self._es_call(self.es.search, "", **f, sort=sort, page=page, page_size=page_size)
            self._count("fallback_es")
            return {**res, "degraded": True}
        except ES_ERRORS:
            pass
        return self._partial(ms.list_artworks, **f, sort=sort, page=page, page_size=page_size)

    def search(self, query: str = "", *, style=None, material=None, country=None, year_from=None, year_to=None,
               sort=None, page=1, page_size=20) -> dict:
        """Повнотекстовий пошук (назва, опис, художник, музей) + фільтри + сортування relevance|year|-year|title|-title.
        Кешується за нормалізованим запитом і ВСІМА параметрами."""
        f = self._filters(style, material, country, year_from, year_to)
        sort = check_sort(sort, allow_relevance=True)
        page, page_size = page_params(page, page_size)
        key = cache_key("search", query, f, page, page_size, sort)
        return self._cached(key, lambda: self._search_uncached(query, f, sort, page, page_size))

    def _search_uncached(self, query, f, sort, page, page_size):
        try:
            return self._es_call(self.es.search, query, **f, sort=sort, page=page, page_size=page_size)
        except ES_ERRORS:
            pass
        self._count("fallback_mongo_search")
        try:
            res = self._mongo_read(ms.text_search, query, **f, sort=sort, page=page, page_size=page_size)
            return {**res, "degraded": True}
        except PyMongoError:
            pass
        return self._partial(ms.text_search, query, **f, sort=sort, page=page, page_size=page_size)

    def _partial(self, fn, *a, **kw):
        """Остання спроба: MongoDB з allow_partial_results (працює, коли недоступна ціла шарда).
        Якщо breaker MongoDB відкритий (mongos не відповідає взагалі) — одразу ServiceUnavailable, без очікування."""
        if not self.mongo_breaker.allow():
            raise ServiceUnavailable("пошук недоступний: MongoDB і Elasticsearch не відповідають")
        try:
            with pymongo.timeout(self.s.mongo_read_timeout_s):
                res = fn(self.db, *a, allow_partial=True, **kw)
            self._count("partial_results")
            return {**res, "degraded": True, "partial": True}
        except PyMongoError as e:
            if isinstance(e, ConnectionFailure):
                self.mongo_breaker.fail(e)
            raise ServiceUnavailable("пошук недоступний: MongoDB і Elasticsearch не відповідають") from e

    # --- художники, музеї, рекомендації, агрегації (лише MongoDB)
    def _mongo_only(self, fn, *a, **kw):
        try:
            return self._mongo_read(fn, *a, **kw)
        except PyMongoError as e:
            raise ServiceUnavailable(f"MongoDB недоступна: {e}") from e

    def get_artist(self, artist_id):
        return self._mongo_only(ms.get_artist, artist_id)

    def get_museum(self, museum_id):
        return self._mongo_only(ms.get_museum, museum_id)

    def list_artists(self) -> list[dict]:
        return self._mongo_only(ms.list_artists)

    def list_museums(self) -> list[dict]:
        return self._mongo_only(ms.list_museums)

    def artworks_by_artist(self, artist_id, page=1, page_size=50) -> dict:
        return self._mongo_only(ms.artworks_by_artist, artist_id, page, page_size)

    def artworks_by_museum(self, museum_id, page=1, page_size=50) -> dict:
        return self._mongo_only(ms.artworks_by_museum, museum_id, page, page_size)

    def recommend(self, artwork_id, limit: int = 5) -> list[dict]:
        key = cache_key("rec", str(artwork_id), None, 1, int(limit))
        return self._cached(key, lambda: self._mongo_only(ms.recommend, artwork_id, limit))

    def aggregate_by(self, group_by: str = "style", limit: int = 50, **filters) -> list[dict]:
        return self._mongo_only(ms.aggregate_by, group_by, limit, **filters)

    # ------------------------------------------------------------ метрики
    def cache_stats(self) -> dict:
        return self.cache.stats() if self.cache else {"available": False}

    def health(self) -> dict:
        """Стан компонентів (кожна перевірка обмежена таймаутом) + breaker'и, лічильники помилок, pending для ES."""
        comps = {}
        down = lambda b: {"available": False, "error": b.last_error, "breaker_open_for_s": b.state()["open_for_s"]}
        if not self.mongo_breaker.allow():          # уже відомо, що лежить: не чекаємо таймаут на кожен опит UI
            comps["mongodb"] = down(self.mongo_breaker)
        else:
            try:
                with pymongo.timeout(self.s.mongo_read_timeout_s):
                    comps["mongodb"] = {"available": True, "latency_ms": ms.ping_ms(self.db)}
            except PyMongoError as e:
                self.mongo_breaker.fail(e)
                comps["mongodb"] = {"available": False, "error": f"{type(e).__name__}: {e}"[:300]}
        if self.es is None or not self.es_breaker.allow():
            comps["elasticsearch"] = down(self.es_breaker)
        else:
            try:
                comps["elasticsearch"] = {"available": True, **self.es.health()}
            except ES_ERRORS as e:
                self.es_breaker.fail(e)
                comps["elasticsearch"] = {"available": False, "error": f"{type(e).__name__}: {e}"[:300]}
        try:
            comps["redis"] = {"available": True, "latency_ms": self.cache.ping_ms()}
        except (RedisError, AttributeError) as e:
            comps["redis"] = {"available": False, "error": f"{type(e).__name__}: {e}"[:300]}
        up = {k for k, v in comps.items() if v["available"]}
        status = "ok" if len(up) == 3 else ("down" if not up & {"mongodb", "elasticsearch"} else "degraded")
        breakers = [self.mongo_breaker, self.es_breaker] + ([self.cache.breaker] if self.cache else [])
        with self._lock:
            pending = {"ids": len(self._pending_ids),
                       "since": self._pending_since.isoformat() if self._pending_since else None}
            counters = dict(self.counters)
        return {"status": status, "components": comps, "breakers": {b.name: b.state() for b in breakers},
                "counters": counters, "search_index_pending": pending}

    def cluster_stats(self) -> dict:
        """Документи й чанки по шардах + стан реплік (очима mongos). Кожна частина — окремо, з помилкою, якщо що."""
        out = {}
        for name, fn in (("shards", ms.shard_distribution), ("replicas", ms.replica_status)):
            try:
                with pymongo.timeout(self.s.mongo_read_timeout_s * 2):
                    out[name] = fn(self.db)
            except PyMongoError as e:
                out[name] = {"error": f"{type(e).__name__}: {e}"[:300]}
        return out
