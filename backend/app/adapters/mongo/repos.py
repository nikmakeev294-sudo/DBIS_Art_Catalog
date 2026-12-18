"""MongoDB (шардований кластер Артема, mongos). Асинхронний драйвер pymongo (AsyncMongoClient).
База art_catalog; колекції artworks (shard key hashed(_id)), artists, museums."""
import asyncio
import logging
from typing import Any

from pymongo import ASCENDING, DESCENDING, TEXT, AsyncMongoClient, ReadPreference, ReplaceOne
from pymongo.errors import BulkWriteError, PyMongoError

from app.domain.filters import Filters
from app.domain.models import Artist, Artwork, Museum
from app.infra.config import settings
from app.ports.repositories import ArtworkWriteRepo, GraphRepo

log = logging.getLogger("app.mongo")

SORTS = {"year": ("year", ASCENDING), "-year": ("year", DESCENDING),
         "title": ("title", ASCENDING), "-title": ("title", DESCENDING)}

# Спільна схема індексів з database/artdb/mongo_store.py.
LC_FIELDS = ("style", "material", "country")
ARTWORK_INDEXES = [
    ([("style_lc", 1), ("year", 1), ("_id", 1)], "style_year"),        # фільтр за стилем (епохою) + роки + сортування year
    ([("year", 1), ("_id", 1)], "year_id"),                            # без фільтра / лише роки; сортування ±year
    ([("title", 1), ("_id", 1)], "title_id"),                          # сортування ±title
    ([("artist_id", 1), ("title", 1)], "artist_title"),                # усі твори художника за назвою
    ([("museum_id", 1), ("title", 1)], "museum_title"),                # усі твори музею за назвою
    ([("created_at", 1)], "created_at"),                               # дозапис в ES після збою (resync since)
]
# Запасний повнотекстовий пошук, коли Elasticsearch недоступний. Мова "none": без стемінгу (Mongo не має української),
# тому шукаємо і за словоформами, і за лемами. Ціна — додаткові записи в індекс на кожне слово опису.
TEXT_INDEX = ([("title", TEXT), ("artist_name", TEXT), ("museum_name", TEXT), ("description", TEXT)], "text_search",
              {"weights": {"title": 10, "artist_name": 5, "museum_name": 5, "description": 1}, "default_language": "none"})


def to_doc(a: Artwork) -> dict:
    d = a.model_dump()
    d["_id"] = d.pop("id")
    d.update({f + "_lc": d[f].strip().lower() for f in LC_FIELDS})
    return d


def from_doc(d: dict) -> Artwork:
    d = dict(d)
    d["id"] = str(d.pop("_id"))
    return Artwork(**d)


def build_query(f: Filters) -> dict:
    q: dict[str, Any] = {}
    for field in ("style", "material", "country"):
        if getattr(f, field) is not None:
            q[field + "_lc"] = getattr(f, field).strip().lower()
    years = {}
    if f.year_from is not None:
        years["$gte"] = f.year_from
    if f.year_to is not None:
        years["$lte"] = f.year_to
    if years:
        q["year"] = years
    return q


def sort_spec(sort: str) -> list[tuple[str, int]]:
    field, direction = SORTS.get(sort, SORTS["-year"])
    return [(field, direction), ("_id", direction)]  # _id: стабільна пагінація


class MongoStore:
    """Клієнт і колекції. Короткі таймаути; запис w=majority + журнал (як у налаштуваннях Артема)."""

    def __init__(self, uri: str | None = None, db_name: str | None = None) -> None:
        self.client = AsyncMongoClient(
            uri or settings.mongo_uri, tz_aware=True, w="majority", journal=True,
            retryWrites=True, retryReads=True,
            serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, socketTimeoutMS=10000,
        )
        self.db = self.client[db_name or settings.mongo_db]
        self.artworks = self.db[settings.mongo_artworks]
        # читання списків з вторинних вузлів: розвантажує primary під час активного запису
        self.artworks_read = self.artworks.with_options(read_preference=ReadPreference.SECONDARY_PREFERRED)
        self.artists = self.db[settings.mongo_artists]
        self.museums = self.db[settings.mongo_museums]

    async def ensure_indexes(self) -> None:
        for keys, name in ARTWORK_INDEXES:
            await self.artworks.create_index(keys, name=name)
        keys, name, opts = TEXT_INDEX
        await self.artworks.create_index(keys, name=name, **opts)
        await self.artists.create_index([("name", ASCENDING)], name="name")
        await self.museums.create_index([("name", ASCENDING)], name="name")

    async def close(self) -> None:
        await self.client.close()


class MongoArtworkRepo(ArtworkWriteRepo):
    def __init__(self, store: MongoStore) -> None:
        self.s = store

    async def save_batch(self, artworks: list[Artwork]) -> int:
        if not artworks:
            return 0
        try:
            await self.s.artworks.insert_many([to_doc(a) for a in artworks], ordered=False)
        except BulkWriteError as e:
            # Дублі id (11000) = цей документ уже записано раніше (повтор) -> не помилка.
            errors = e.details.get("writeErrors", [])
            if e.details.get("writeConcernErrors") or any(x.get("code") != 11000 for x in errors):
                raise
            log.debug("дублі при записі пропущено: %s", len(errors))
        return len(artworks)

    async def get_by_id(self, artwork_id: str) -> Artwork | None:
        d = await self.s.artworks.find_one({"_id": artwork_id})  # primary: без затримки реплікації
        return from_doc(d) if d else None

    async def update(self, artwork_id: str, fields: dict[str, Any]) -> bool:
        updates = dict(fields)
        updates.update({f + "_lc": fields[f].strip().lower() for f in LC_FIELDS if f in fields})
        res = await self.s.artworks.update_one({"_id": artwork_id}, {"$set": updates})
        return res.matched_count == 1

    async def delete(self, artwork_id: str) -> bool:
        return (await self.s.artworks.delete_one({"_id": artwork_id})).deleted_count == 1

    async def list_filtered(self, filters: Filters, sort: str, page: int, page_size: int):
        q = build_query(filters)
        coll = self.s.artworks_read
        cursor = coll.find(q).sort(sort_spec(sort)).skip((page - 1) * page_size).limit(page_size)
        # без фільтрів total береться з метаданих (швидко), з фільтрами - count_documents по індексу
        total_coro = coll.count_documents(q) if q else coll.estimated_document_count()
        docs, total = await asyncio.gather(cursor.to_list(length=page_size), total_coro)
        return [from_doc(d) for d in docs], total

    async def count(self) -> int:
        return await self.s.artworks.estimated_document_count()

    async def ping(self) -> bool:
        await self.s.client.admin.command("ping")
        return True

    async def shard_stats(self) -> list[dict] | None:
        try:
            cursor = await self.s.artworks.aggregate([{"$collStats": {"storageStats": {}}}])
            docs = await cursor.to_list()
            rows = [{"shard": d.get("shard", "standalone"),
                     "documents": d["storageStats"]["count"], "available": True} for d in docs]
        except PyMongoError:
            res = await self.s.client.admin.command("listShards")
            rows = [{"shard": s["_id"], "documents": None, "available": None} for s in res.get("shards", [])]
        try:
            pool = (await self.s.client.admin.command("connPoolStats")).get("replicaSets", {})
            for row in rows:
                hosts = pool.get(row["shard"], {}).get("hosts", [])
                row["replicas"] = [
                    {"name": h.get("addr"),
                     "role": "Primary" if h.get("ismaster") else "Secondary" if h.get("secondary") else "Unknown",
                     "status": "up" if h.get("ok") else "down"}
                    for h in hosts
                ]
        except PyMongoError:
            pass  # Дані про репліки можуть бути тимчасово недоступні.
        return rows


class MongoGraphRepo(GraphRepo):
    """Довідники та зв'язки через MongoDB: твори художника / музею = запит за artist_id / museum_id."""

    def __init__(self, store: MongoStore) -> None:
        self.s = store

    async def save_reference(self, artists: list[Artist], museums: list[Museum]) -> None:
        def doc(m):
            d = m.model_dump()
            d["_id"] = d.pop("id")
            return d

        if artists:
            await self.s.artists.bulk_write([ReplaceOne({"_id": a.id}, doc(a), upsert=True) for a in artists])
        if museums:
            await self.s.museums.bulk_write([ReplaceOne({"_id": m.id}, doc(m), upsert=True) for m in museums])

    async def link_batch(self, artworks: list[Artwork]) -> int:
        return len(artworks)  # окремого запису зв'язків не потрібно: вони обчислюються запитами

    async def _one(self, coll, model, _id: str):
        d = await coll.find_one({"_id": _id})
        if not d:
            return None
        d = dict(d)
        d["id"] = str(d.pop("_id"))
        return model(**d)

    async def get_artist(self, artist_id: str) -> Artist | None:
        return await self._one(self.s.artists, Artist, artist_id)

    async def get_museum(self, museum_id: str) -> Museum | None:
        return await self._one(self.s.museums, Museum, museum_id)

    async def _by_field(self, field: str, value: str, page: int, page_size: int):
        coll = self.s.artworks_read
        q = {field: value}
        cursor = coll.find(q).sort([("title", ASCENDING), ("_id", ASCENDING)]) \
                    .skip((page - 1) * page_size).limit(page_size)
        docs, total = await asyncio.gather(cursor.to_list(length=page_size), coll.count_documents(q))
        return [from_doc(d) for d in docs], total

    async def get_artist_artworks(self, artist_id: str, page: int, page_size: int):
        return await self._by_field("artist_id", artist_id, page, page_size)

    async def get_museum_artworks(self, museum_id: str, page: int, page_size: int):
        return await self._by_field("museum_id", museum_id, page, page_size)

    async def recommend(self, artwork_id: str, limit: int) -> list[Artwork]:
        """Спершу твори того ж художника, потім того ж стилю (новіші першими). Два обмежені запити по індексах."""
        base = await self.s.artworks.find_one({"_id": artwork_id})
        if not base:
            return []
        coll = self.s.artworks_read
        same_artist = await coll.find({"artist_id": base["artist_id"], "_id": {"$ne": artwork_id}}) \
                                .sort([("title", ASCENDING)]).limit(limit).to_list(length=limit)
        rest = limit - len(same_artist)
        same_style = []
        if rest > 0:
            same_style = await coll.find({"style_lc": base["style"].strip().lower(), "artist_id": {"$ne": base["artist_id"]}}) \
                                   .sort([("year", DESCENDING)]).limit(rest).to_list(length=rest)
        return [from_doc(d) for d in same_artist + same_style]
