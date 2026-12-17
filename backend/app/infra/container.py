import asyncio
import logging

from app.adapters.generator.generator import Generator
from app.adapters.memory.repos import (
    MemoryArtworkRepo, MemoryCache, MemoryGraphRepo, MemorySearchRepo,
)
from app.application.pipeline import Pipeline
from app.domain.models import Artwork

log = logging.getLogger("app.container")


class Container:
    def __init__(self) -> None:
        self.artworks = MemoryArtworkRepo()
        self.search = MemorySearchRepo()
        self.graph = MemoryGraphRepo()
        self.cache = MemoryCache()
        self.pipeline = Pipeline(self._write_all)
        self.generator = Generator(self.pipeline.submit)
        self._configured_rate = self.generator.rate
        self._throttled = False
        self._watch_task: asyncio.Task | None = None

    async def _write_all(self, batch: list[Artwork]) -> None:
        # TODO: circuit breaker і retry для кожної БД
        await self.artworks.save_batch(batch)
        await self.search.index_batch(batch)
        await self.graph.link_batch(batch)

    # --- backpressure: стежимо за чергою й гальмуємо генератор ---
    async def _backpressure_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            if self.pipeline.is_overloaded and not self._throttled:
                self._configured_rate = self.generator.rate
                self.generator.set_rate(int(self._configured_rate / 2))
                self._throttled = True
                log.warning("Backpressure: черга %.0f%%, швидкість знижено",
                            self.pipeline.fill_ratio * 100)
            elif self._throttled and self.pipeline.fill_ratio < 0.3:
                self.generator.set_rate(int(self._configured_rate))
                self._throttled = False
                log.info("Backpressure знято, швидкість відновлено")

    def user_set_rate(self, per_second: int) -> int:
        self._throttled = False
        applied = self.generator.set_rate(per_second)
        self._configured_rate = applied
        return applied

    async def startup(self) -> None:
        self.pipeline.start()
        self._watch_task = asyncio.create_task(self._backpressure_loop())

    async def shutdown(self) -> None:
        if self._watch_task:
            self._watch_task.cancel()
        await self.generator.stop()
        await self.pipeline.stop()
