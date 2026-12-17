import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

from app.adapters.generator.factory import make_artwork
from app.adapters.generator.rate_limiter import TokenBucket
from app.domain.models import Artwork
from app.infra.config import settings

log = logging.getLogger("app.generator")

Sink = Callable[[list[Artwork]], Awaitable[None]]


class Generator:
    def __init__(self, sink: Sink, run_id: str = "run1") -> None:
        self._sink = sink
        self._run_id = run_id
        self._bucket = TokenBucket(settings.generator_default_rate)
        self._seq = 0
        self._generated = 0
        self._task: asyncio.Task | None = None
        self._rng = random.Random()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def rate(self) -> float:
        return self._bucket.rate

    @property
    def generated(self) -> int:
        return self._generated

    def set_rate(self, per_second: int) -> int:
        clamped = max(settings.generator_min_rate,
                      min(settings.generator_max_rate, per_second))
        self._bucket.set_rate(clamped)
        log.info("Швидкість генератора: %s док/с", clamped)
        return clamped

    def start(self) -> None:
        if self.running:
            return
        self._task = asyncio.create_task(self._run())
        log.info("Генератор запущено")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        log.info("Генератор зупинено, всього: %s", self._generated)

    async def _run(self) -> None:
        while True:
            # розмір пачки: приблизно 1/10 секунди роботи, від 1 до 100
            n = max(1, min(100, int(self._bucket.rate / 10)))
            await self._bucket.acquire(n)
            batch = []
            for _ in range(n):
                self._seq += 1
                batch.append(make_artwork(self._seq, self._run_id, self._rng))
            await self._sink(batch)
            self._generated += n
