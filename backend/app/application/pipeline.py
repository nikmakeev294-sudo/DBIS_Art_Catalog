import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.domain.models import Artwork
from app.infra.config import settings

log = logging.getLogger("app.pipeline")

Writer = Callable[[list[Artwork]], Awaitable[None]]


class Pipeline:
    def __init__(self, writer: Writer) -> None:
        self._queue: asyncio.Queue[Artwork] = asyncio.Queue(maxsize=settings.queue_max_size)
        self._writer = writer
        self._task: asyncio.Task | None = None
        self.accepted = 0   # прийнято в чергу
        self.saved = 0      # записано в сховище
        self.failed = 0     # пачки, що не вдалося записати
        self._write_times: list[tuple[float, int]] = []  # (час, кількість) для write RPS

    # --- метрики ---
    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def fill_ratio(self) -> float:
        return self._queue.qsize() / settings.queue_max_size

    @property
    def is_overloaded(self) -> bool:
        return self.fill_ratio >= settings.backpressure_high_watermark

    def write_rps(self, window: float = 5.0) -> float:
        now = time.monotonic()
        self._write_times = [(t, n) for t, n in self._write_times if now - t <= window]
        return sum(n for _, n in self._write_times) / window

    # --- вхід (його викликає генератор) ---
    async def submit(self, batch: list[Artwork]) -> None:
        for a in batch:
            await self._queue.put(a)  # якщо черга повна, тут очікуємо (природний backpressure)
        self.accepted += len(batch)

    # --- батчер ---
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
            log.info("Батчер запущено")

    async def stop(self) -> None:
        """Graceful shutdown: дописуємо все, що лишилось у черзі."""
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        await self._drain()
        log.info("Батчер зупинено, збережено: %s", self.saved)

    async def _drain(self) -> None:
        rest: list[Artwork] = []
        while not self._queue.empty():
            rest.append(self._queue.get_nowait())
        for i in range(0, len(rest), settings.batch_size):
            await self._write(rest[i : i + settings.batch_size])

    async def _collect(self) -> list[Artwork]:
        batch = [await self._queue.get()]
        deadline = time.monotonic() + settings.batch_max_wait_ms / 1000
        while len(batch) < settings.batch_size:
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._queue.get(), timeout))
            except asyncio.TimeoutError:
                break
        return batch

    async def _write(self, batch: list[Artwork]) -> None:
        if not batch:
            return
        try:
            await self._writer(batch)
            self.saved += len(batch)
            self._write_times.append((time.monotonic(), len(batch)))
            log.info("Збережено %s документів (черга: %s)", len(batch), self.queue_size)
        except Exception:
            self.failed += 1
            log.exception("Помилка запису пачки з %s документів", len(batch))
            # TODO: retry, circuit breaker, spill на диск

    async def _run(self) -> None:
        while True:
            await self._write(await self._collect())
