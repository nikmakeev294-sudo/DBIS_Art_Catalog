"""Фонове («shadow») читання: імітує користувачів, щоб показати читання під час запису.
Швидкість змінюється з UI. Не більше ~20% запитів повторюються (кеш)."""
import asyncio
import logging
import random
from collections.abc import Callable

from app.adapters.generator.data import KEYWORDS, MATERIALS
from app.adapters.generator.factory import make_id
from app.adapters.generator.rate_limiter import TokenBucket
from app.domain.filters import Filters
from app.infra.config import settings

log = logging.getLogger("app.reader")
STYLES = ["Імпресіонізм", "Бароко", "Сюрреалізм", "Кубізм", "Модерн", "Ренесанс"]
SORTS = ["year", "-year", "title", "-title"]
REPEAT_SHARE = 0.2


class ShadowReader:
    def __init__(self, catalog, generated: Callable[[], int], max_in_flight: int = 50) -> None:
        self.catalog, self._generated = catalog, generated
        self._bucket = TokenBucket(settings.reader_default_rate)
        self._sem = asyncio.Semaphore(max_in_flight)  # обмежена кількість одночасних запитів
        self._task: asyncio.Task | None = None
        self._jobs: set[asyncio.Task] = set()
        self._recent: list[tuple] = []
        self.done = 0
        self.errors = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def rate(self) -> float:
        return self._bucket.rate

    def set_rate(self, per_second: int) -> int:
        applied = max(1, min(settings.reader_max_rate, per_second))
        self._bucket.set_rate(applied)
        log.info("Швидкість фонового читання: %s запитів/с", applied)
        return applied

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._run())
            log.info("Фонове читання запущено")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, *self._jobs, return_exceptions=True)
            self._task = None
            log.info("Фонове читання зупинено: виконано %s, помилок %s", self.done, self.errors)

    async def _run(self) -> None:
        while True:
            await self._bucket.acquire(1)
            await self._sem.acquire()
            job = asyncio.create_task(self._one())
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)

    def _next_query(self) -> tuple:
        if self._recent and random.random() < REPEAT_SHARE:
            return random.choice(self._recent)
        r = random.random()
        if r < 0.4:
            q = ("list", Filters.make(style=random.choice(STYLES)), random.choice(SORTS), random.randint(1, 5))
        elif r < 0.8:
            q = ("search", random.choice(KEYWORDS) + " " + random.choice(KEYWORDS), None, 1)
        else:
            q = ("get", make_id(random.randint(1, max(1, self._generated())), "run1"), None, 1)
        self._recent = (self._recent + [q])[-50:]
        return q

    async def _one(self) -> None:
        try:
            kind, arg, sort, page = self._next_query()
            if kind == "list":
                await self.catalog.list_artworks(None, arg, sort, page, settings.default_page_size)
            elif kind == "search":
                await self.catalog.search(arg, Filters(), sort, page, settings.default_page_size, record=False)
            else:
                await self.catalog.get_artwork(arg)
            self.done += 1
        except Exception as e:  # недоступність БД не повинна зупиняти читача
            self.errors += 1
            log.debug("фонове читання: %s", e)
        finally:
            self._sem.release()
