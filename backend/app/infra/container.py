"""Збирання системи в одному місці. Режим сховища задається ART_STORAGE_MODE:
  memory - репозиторії в пам'яті (розробка, тести);
  real   - MongoDB + Elasticsearch + Redis. Переходу на memory при падінні БД НЕМАЄ:
           недоступна БД = помилка 503, запис відкладається на диск."""
import asyncio
import logging
import time
from datetime import datetime, timezone

from app.adapters.generator.factory import reference_data
from app.adapters.generator.generator import Generator
from app.adapters.memory.repos import (
    MemoryArtworkRepo, MemoryCache, MemoryGraphRepo, MemorySearchRepo,
)
from app.application.commands.write_service import WriteService
from app.application.pipeline import Pipeline
from app.application.queries.catalog import CatalogService
from app.application.shadow_reader import ShadowReader
from app.infra.config import settings
from app.infra.metrics import RateCounter
from app.infra.resilience import ComponentGuard, ComponentUnavailable
from app.infra.spill import SpillStore

log = logging.getLogger("app.container")


class Container:
    def __init__(self, artworks=None, search=None, graph=None, cache=None,
                 spill_dir: str | None = None, mode: str | None = None) -> None:
        self.mode = mode or settings.storage_mode
        self.spill = SpillStore(spill_dir or settings.spill_dir, settings.spill_max_records)
        new_guard = lambda name: ComponentGuard(  # noqa: E731
            name, settings.read_timeout_s, settings.breaker_failures, settings.breaker_reset_s)
        self.mongo_guard, self.es_guard = new_guard("mongodb"), new_guard("elasticsearch")
        self._store = self._es_repo = None
        if self.mode == "real":
            from app.adapters.elastic.search_repo import ElasticSearchRepo
            from app.adapters.mongo.repos import MongoArtworkRepo, MongoGraphRepo, MongoStore
            from app.adapters.redis_cache.cache import RedisCache
            self._store, self._es_repo = MongoStore(), ElasticSearchRepo()
            self.artworks = artworks or MongoArtworkRepo(self._store)
            self.graph = graph or MongoGraphRepo(self._store)
            self.search = search or self._es_repo
            self.cache = cache or RedisCache()
        else:
            self.artworks = artworks or MemoryArtworkRepo()
            self.graph = graph or MemoryGraphRepo(self.artworks if isinstance(self.artworks, MemoryArtworkRepo) else None)
            self.search = search or MemorySearchRepo()
            self.cache = cache or MemoryCache()

        self.reads = RateCounter()
        self.writer = WriteService(self.artworks, self.search, self.spill, self.mongo_guard, self.es_guard)
        self.pipeline = Pipeline(self.writer.write_batch, self.spill)
        self.generator = Generator(self.pipeline.submit)
        self.catalog = CatalogService(self.artworks, self.search, self.graph, self.cache,
                                      self.mongo_guard, self.es_guard, self.spill, self.reads)
        self.reader = ShadowReader(self.catalog, lambda: self.generator.generated)

        self._configured_rate = self.generator.rate
        self._throttled = False
        self._last_throttle = 0.0
        self._boot = {"mongo": False, "es": False}
        self.snapshot: dict = {}
        self._tasks: list[asyncio.Task] = []

    # --- backpressure: стежимо за чергою й гальмуємо генератор ---
    def backpressure_tick(self) -> None:
        p, g = self.pipeline, self.generator
        now = time.monotonic()
        if p.is_overloaded:
            if not self._throttled:
                self._configured_rate = g.rate
            if now - self._last_throttle >= 1.0 and g.rate > settings.generator_min_rate:
                g.set_rate(int(g.rate / 2))  # кожну секунду перевантаження: швидкість / 2 (не нижче мінімуму)
                self._throttled, self._last_throttle = True, now
                log.warning("Backpressure: черга %.0f%%, швидкість генератора знижено до %s",
                            p.fill_ratio * 100, g.rate)
        elif self._throttled and p.fill_ratio < settings.backpressure_low_watermark:
            g.set_rate(int(self._configured_rate))
            self._throttled = False
            log.info("Backpressure знято, швидкість відновлено до %s", g.rate)

    @property
    def backpressure_active(self) -> bool:
        return self._throttled

    def user_set_rate(self, per_second: int) -> int:
        self._throttled = False
        applied = self.generator.set_rate(per_second)
        self._configured_rate = applied
        return applied

    async def _backpressure_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            self.backpressure_tick()

    # --- фоновий цикл: ініціалізація БД, відновлення з диска, знімок стану ---
    async def _bootstrap(self) -> None:
        artists, museums = reference_data()
        if self.mode == "memory":
            await self.graph.save_reference(artists, museums)
            self._boot = {"mongo": True, "es": True}
            return
        if not self._boot["mongo"]:
            try:
                await self.mongo_guard.call(self._store.ensure_indexes, 15)
                await self.mongo_guard.call(lambda: self.graph.save_reference(artists, museums), 15)
                self._boot["mongo"] = True
                log.info("MongoDB: індекси та довідники готові")
            except ComponentUnavailable as e:
                log.warning("MongoDB ще не готова: %s", e)
        if not self._boot["es"]:
            try:
                await self.es_guard.call(self._es_repo.ensure_index, 15)
                self._boot["es"] = True
            except ComponentUnavailable as e:
                log.warning("Elasticsearch ще не готовий: %s", e)

    async def _probe(self, guard: ComponentGuard, func):
        try:
            return await guard.call(func, 2.0)
        except ComponentUnavailable:
            return None

    async def refresh_status(self) -> None:
        snap = {"as_of": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
        mongo_up = await self._probe(self.mongo_guard, self.artworks.ping)
        snap["mongodb"] = "up" if mongo_up else "down"
        snap["stored_in_db"] = snap["shards"] = None
        if mongo_up:
            snap["stored_in_db"] = await self._probe(self.mongo_guard, self.artworks.count)
            snap["shards"] = await self._probe(self.mongo_guard, self.artworks.shard_stats)
        snap["elasticsearch"] = "up" if await self._probe(self.es_guard, self.search.ping) else "down"
        snap["redis"] = "up" if await self.cache.ping() else "down"
        self.snapshot = snap

    async def _maintenance_loop(self) -> None:
        while True:
            try:
                await self._bootstrap()
                if self.mode == "real":
                    await self.refresh_status()
                await self.writer.replay()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Помилка фонового обслуговування")
            await asyncio.sleep(settings.maintenance_interval_s)

    async def startup(self) -> None:
        if self.mode == "memory":
            log.warning("РЕЖИМ ПАМ'ЯТІ (ART_STORAGE_MODE=memory): дані не зберігаються після перезапуску")
        else:
            log.info("Режим real: MongoDB=%s, Elasticsearch=%s", settings.mongo_db, settings.es_index)
        await self._bootstrap()
        self.pipeline.start()
        self._tasks = [asyncio.create_task(self._backpressure_loop()),
                       asyncio.create_task(self._maintenance_loop())]

    async def shutdown(self) -> None:
        await self.reader.stop()
        await self.generator.stop()   # спершу джерело, потім черга
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.pipeline.stop()    # дописує поточну пачку і залишок черги (у БД або на диск)
        for closer in (self._store and self._store.close, self._es_repo and self._es_repo.close,
                       getattr(self.cache, "close", None)):
            if closer:
                try:
                    await closer()
                except Exception:
                    log.exception("Помилка закриття з'єднання")

    # --- дані для /api/stats та /api/system/status ---
    def _component(self, name: str) -> str:
        return "memory" if self.mode == "memory" else self.snapshot.get(name, "unknown")

    async def stats(self) -> dict:
        p, g, r = self.pipeline, self.generator, self.reader
        cs = self.cache.stats()
        total = cs["hits"] + cs["misses"]
        stored = await self.artworks.count() if self.mode == "memory" else self.snapshot.get("stored_in_db")
        return {
            "generator_running": g.running, "generator_rate": g.rate,
            "configured_rate": self._configured_rate, "generated": g.generated,
            "saved": p.saved, "failed_batches": p.failed,
            "queue_size": p.queue_size, "queue_capacity": p.capacity,
            "queue_fill_percent": round(p.fill_ratio * 100, 1),
            "write_rps": p.write_rps(), "read_rps": self.reads.rate(),
            "stored_in_db": stored,
            "backpressure_active": self._throttled,
            "retry_count": self.writer.retry_count,
            "pending_records": self.spill.pending(), "lost_records": p.lost + self.spill.lost,
            "storage_mode": self.mode,
            "mongodb": self._component("mongodb"), "elasticsearch": self._component("elasticsearch"),
            "redis": self._component("redis"),
            "shards": None if self.mode == "memory" else self.snapshot.get("shards"),
            "cache_hits": cs["hits"], "cache_misses": cs["misses"],
            "cache_hit_rate": round(cs["hits"] / total, 3) if total else None,
            "reader_running": r.running, "reader_rate": r.rate, "reader_errors": r.errors,
        }

    async def system_status(self) -> dict:
        def comp(name, guard=None):
            d = {"status": self._component(name)}
            if guard is not None:
                d.update(breaker=guard.breaker.state, last_error=guard.last_error)
            return d

        p = self.pipeline
        return {
            "storage_mode": self.mode, "as_of": self.snapshot.get("as_of"),
            "components": {"mongodb": comp("mongodb", self.mongo_guard),
                           "elasticsearch": comp("elasticsearch", self.es_guard), "redis": comp("redis")},
            "shards": None if self.mode == "memory" else self.snapshot.get("shards"),
            "queue": {"size": p.queue_size, "capacity": p.capacity, "overloaded": p.is_overloaded,
                      "spill_full": p.spill_full},
            "spill": {"primary": self.spill.pending("primary"), "index": self.spill.pending("index"),
                      "unindex": self.spill.pending("unindex"), "limit": self.spill.max_records,
                      "lost": self.spill.lost + p.lost},
            "writer": {"retry_count": self.writer.retry_count, "replayed_records": self.writer.replayed,
                       "index_backlog_events": self.writer.index_backlog_events},
            "cache": self.cache.stats(),
        }
