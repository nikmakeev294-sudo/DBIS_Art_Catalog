"""Запитова частина (CQRS): каталог, пошук, художники, музеї, рекомендації.
Кожен виклик: таймаут + circuit breaker (ComponentGuard). Недоступність -> ComponentUnavailable (API: 503/504)."""
import math
from collections import deque
from datetime import datetime, timezone

from app.application.query_normalizer import cache_key
from app.domain.filters import Filters, InvalidQuery
from app.infra.config import settings
from app.infra.metrics import RateCounter
from app.infra.resilience import ComponentGuard
from app.infra.spill import SpillStore
from app.ports.repositories import ArtworkWriteRepo, CachePort, GraphRepo, SearchRepo


def make_page(items: list[dict], total: int, page: int, page_size: int) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "total_pages": math.ceil(total / page_size) if total else 0}


def dump(artworks) -> list[dict]:
    return [a.model_dump(mode="json") for a in artworks]


class CatalogService:
    def __init__(self, artworks: ArtworkWriteRepo, search: SearchRepo, graph: GraphRepo, cache: CachePort,
                 mongo: ComponentGuard, es: ComponentGuard, spill: SpillStore, reads: RateCounter) -> None:
        self.artworks, self.search_repo, self.graph, self.cache = artworks, search, graph, cache
        self.mongo, self.es, self.spill, self.reads = mongo, es, spill, reads
        self.recent: deque[dict] = deque(maxlen=50)  # останні пошукові запити користувачів
        self.cache_version = 0  # входить у ключ кешу; CRUD збільшує його і так «скидає» старі відповіді

    def invalidate_cache(self) -> None:
        self.cache_version += 1

    def _with_warnings(self, page: dict, kind: str, what: str) -> dict:
        """partial=true, якщо частина даних ще не потрапила в це сховище (лежить на диску)."""
        n = self.spill.pending(kind)
        warnings = [f"{n} записів ще очікують {what}; вони можуть бути відсутні у видачі"] if n else []
        return {**page, "partial": bool(warnings), "warnings": warnings}

    async def _cached(self, key: str, load):
        page = await self.cache.get(key)  # недоступний Redis -> None, звертаємось у БД
        if page is None:
            page = await load()
            await self.cache.set(key, page, settings.cache_ttl)
        return page

    # --- каталог і пошук ---
    def _remember(self, q: str, total: int) -> None:
        self.recent.append({"timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                            "query": q, "status": "Знайдено" if total else "Пусто", "total": total})

    def recent_searches(self, limit: int) -> list[dict]:
        return list(self.recent)[::-1][:limit]  # новіші першими

    async def list_artworks(self, q: str | None, filters: Filters, sort: str | None, page: int, page_size: int) -> dict:
        if q and q.strip():
            self.reads.add()
            res = await self._search(q, filters, sort, page, page_size)
            self._remember(q, res["total"])
            return res
        return await self._list(filters, sort or "-year", page, page_size)

    async def search(self, q: str, filters: Filters, sort: str | None, page: int, page_size: int,
                     record: bool = True) -> dict:
        self.reads.add()
        res = await self._search(q, filters, sort, page, page_size)
        if record:  # фоновий читач (record=False) не потрапляє в «останні запити користувачів»
            self._remember(q, res["total"])
        return res

    async def _list(self, filters: Filters, sort: str, page: int, page_size: int) -> dict:
        self.reads.add()

        async def load():
            items, total = await self.mongo.call(lambda: self.artworks.list_filtered(filters, sort, page, page_size))
            return make_page(dump(items), total, page, page_size)

        key = f"v{self.cache_version}:" + cache_key("list", "", filters.as_key(), sort, page, page_size)
        return self._with_warnings(await self._cached(key, load), "primary", "запису в MongoDB")

    async def _search(self, q: str, filters: Filters, sort: str | None, page: int, page_size: int) -> dict:
        if page * page_size > settings.es_max_window:
            raise InvalidQuery(f"занадто глибока сторінка: page * page_size має бути не більше {settings.es_max_window}")

        async def load():
            items, total = await self.es.call(lambda: self.search_repo.search(q, page, page_size, filters, sort))
            return make_page(items, total, page, page_size)

        key = f"v{self.cache_version}:" + cache_key("search", q, filters.as_key(), sort or "", page, page_size)
        return self._with_warnings(await self._cached(key, load), "index", "індексації в Elasticsearch")

    # --- окремі сутності ---
    async def get_artwork(self, artwork_id: str) -> dict | None:
        self.reads.add()
        a = await self.mongo.call(lambda: self.artworks.get_by_id(artwork_id))
        return a.model_dump(mode="json") if a else None

    async def get_artist(self, artist_id: str):
        self.reads.add()
        return await self.mongo.call(lambda: self.graph.get_artist(artist_id))

    async def get_museum(self, museum_id: str):
        return await self.mongo.call(lambda: self.graph.get_museum(museum_id))

    async def artist_artworks(self, artist_id: str, page: int, page_size: int) -> dict | None:
        if await self.get_artist(artist_id) is None:
            return None
        items, total = await self.mongo.call(lambda: self.graph.get_artist_artworks(artist_id, page, page_size))
        return self._with_warnings(make_page(dump(items), total, page, page_size), "primary", "запису в MongoDB")

    async def museum_artworks(self, museum_id: str, page: int, page_size: int) -> dict | None:
        self.reads.add()
        if await self.get_museum(museum_id) is None:
            return None
        items, total = await self.mongo.call(lambda: self.graph.get_museum_artworks(museum_id, page, page_size))
        return self._with_warnings(make_page(dump(items), total, page, page_size), "primary", "запису в MongoDB")

    async def recommendations(self, artwork_id: str, limit: int) -> dict | None:
        self.reads.add()
        if await self.mongo.call(lambda: self.artworks.get_by_id(artwork_id)) is None:
            return None
        items = await self.mongo.call(lambda: self.graph.recommend(artwork_id, limit))
        page = make_page(dump(items), len(items), 1, limit)
        page["total_pages"] = 1 if items else 0
        return self._with_warnings(page, "primary", "запису в MongoDB")

    async def resolve_refs(self, artist_id: str, museum_id: str):
        artist, museum = await self.get_artist(artist_id), await self.get_museum(museum_id)
        if artist is None:
            raise InvalidQuery(f"Невідомий художник artist_id={artist_id}")
        if museum is None:
            raise InvalidQuery(f"Невідомий музей museum_id={museum_id}")
        return artist, museum
