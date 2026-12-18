"""Черга між генератором і сховищами: обмежена черга -> батчер -> writer.

Гарантії:
  * черга обмежена (queue_max_size): при заповненні submit() чекає, тиск іде на генератор;
  * якщо запис не вдався (після повторів у writer), пачка йде на ДИСК (SpillStore), а не губиться;
  * якщо диск-буфер заповнений, батчер перестає читати чергу -> черга росте -> backpressure гальмує генератор;
  * graceful shutdown: поточна пачка дописується, залишок черги зберігається (в БД, а якщо вона
    недоступна - на диск). Нічого не скасовується посеред пачки."""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.domain.models import Artwork
from app.infra.config import settings
from app.infra.metrics import RateCounter
from app.infra.spill import SpillStore

log = logging.getLogger("app.pipeline")

Writer = Callable[[list[Artwork]], Awaitable[None]]


class Pipeline:
    def __init__(self, writer: Writer, spill: SpillStore | None = None, capacity: int | None = None) -> None:
        self.capacity = capacity or settings.queue_max_size
        self._queue: asyncio.Queue[Artwork] = asyncio.Queue(maxsize=self.capacity)
        self._writer = writer
        self._spill = spill
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._inflight: list[Artwork] = []  # пачка, яку батчер зараз пише
        self.accepted = 0   # прийнято в чергу
        self.saved = 0      # записано в основне сховище
        self.failed = 0     # пачки, які не вдалося записати одразу (пішли на диск)
        self.lost = 0       # записи, що не збереглися НІДЕ (немає диск-буфера або диск недоступний)
        self.spill_full = False
        self._writes = RateCounter()

    # --- метрики ---
    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def fill_ratio(self) -> float:
        return self._queue.qsize() / self.capacity

    @property
    def is_overloaded(self) -> bool:
        return self.fill_ratio >= settings.backpressure_high_watermark

    def write_rps(self) -> float:
        return self._writes.rate()

    # --- вхід (його викликає генератор) ---
    async def submit(self, batch: list[Artwork]) -> None:
        for a in batch:
            await self._queue.put(a)  # якщо черга повна, чекаємо (природний backpressure)
            self.accepted += 1

    # --- батчер ---
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping = False
            self._task = asyncio.create_task(self._run())
            log.info("Батчер запущено")

    async def stop(self, timeout: float = 30.0) -> None:
        """Graceful shutdown. Задачу НЕ скасовуємо: просимо зупинитись і чекаємо завершення пачки."""
        self._stopping = True
        if self._task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout)
            except asyncio.TimeoutError:
                log.error("Батчер не зупинився за %s с, скасовуємо; пачку в польоті збережемо на диск", timeout)
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
                if self._inflight:
                    await self._spill_batch(self._inflight)  # повторний запис ідемпотентний
            self._task = None
        await self._drain()
        log.info("Батчер зупинено: збережено %s, на диску %s, втрачено %s",
                 self.saved, self._spill.pending() if self._spill else 0, self.lost)

    async def _drain(self) -> None:
        """Залишок черги: у БД, а після першої невдачі - відразу на диск."""
        spill_only = False
        while not self._queue.empty():
            n = min(settings.batch_size, self._queue.qsize())
            batch = [self._queue.get_nowait() for _ in range(n)]
            if not await self._write(batch, spill_only):
                spill_only = True

    async def _collect(self) -> list[Artwork]:
        """Збирає пачку: до batch_size елементів або до batch_max_wait_ms після першого."""
        batch: list[Artwork] = []
        deadline = 0.0
        while len(batch) < settings.batch_size:
            timeout = 0.2 if not batch else deadline - time.monotonic()
            if batch and timeout <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._queue.get(), timeout))
            except asyncio.TimeoutError:
                if batch or self._stopping:
                    break
                continue
            if len(batch) == 1:
                deadline = time.monotonic() + settings.batch_max_wait_ms / 1000
            if self._stopping:  # неповну пачку віддаємо на запис, а не губимо
                break
        return batch

    async def _write(self, batch: list[Artwork], spill_only: bool = False) -> bool:
        if not batch:
            return True
        if not spill_only:
            try:
                await self._writer(batch)
                self.saved += len(batch)
                self._writes.add(len(batch))
                log.info("Збережено %s документів (черга: %s)", len(batch), self.queue_size)
                return True
            except Exception as e:
                log.error("Запис пачки з %s документів не вдався: %s", len(batch), e)
        self.failed += 1
        await self._spill_batch(batch)
        return False

    async def _spill_batch(self, batch: list[Artwork]) -> None:
        if self._spill is not None and await self._spill.append("primary", batch):
            return
        self.lost += len(batch)
        log.error("ДАНІ ВТРАЧЕНО: %s записів (немає куди відкласти)", len(batch))

    async def _run(self) -> None:
        while not self._stopping:
            if self._spill is not None and self._spill.is_full():
                if not self.spill_full:
                    log.error("Диск-буфер заповнено: батчер призупинено, тиск передається генератору")
                self.spill_full = True
                await asyncio.sleep(0.2)
                continue
            self.spill_full = False
            batch = await self._collect()
            if batch:
                self._inflight = batch
                await self._write(batch)
                self._inflight = []
