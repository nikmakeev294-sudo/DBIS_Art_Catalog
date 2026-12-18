"""Командна частина (CQRS): запис. Основне сховище обов'язкове (повтори + breaker), пошуковий
індекс - другорядний: якщо Elasticsearch недоступний, дані лишаються в MongoDB, а потреба
в індексації зберігається на диску (SpillStore 'index') і виконується пізніше."""
import logging
import uuid

from app.domain.models import Artwork
from app.infra.config import settings
from app.infra.resilience import ComponentGuard, ComponentUnavailable, with_retry
from app.infra.spill import KINDS, SpillStore
from app.ports.repositories import ArtworkWriteRepo, SearchRepo

log = logging.getLogger("app.write")


class WriteService:
    def __init__(self, artworks: ArtworkWriteRepo, search: SearchRepo, spill: SpillStore,
                 mongo: ComponentGuard, es: ComponentGuard,
                 attempts: int | None = None, base_delay: float | None = None,
                 max_delay: float | None = None) -> None:
        self.artworks, self.search, self.spill = artworks, search, spill
        self.mongo, self.es = mongo, es
        self.attempts = attempts or settings.retry_attempts
        self.base_delay = settings.retry_base_delay_s if base_delay is None else base_delay
        self.max_delay = settings.retry_max_delay_s if max_delay is None else max_delay
        self.retry_count = 0
        self.replayed = 0
        self.index_backlog_events = 0

    def _count_retry(self) -> None:
        self.retry_count += 1

    async def _save_primary(self, batch: list[Artwork]) -> None:
        # Повтор усієї пачки безпечний: запис ідемпотентний (той самий id не дублюється).
        await with_retry(
            lambda: self.mongo.call(lambda: self.artworks.save_batch(batch), settings.write_timeout_s),
            self.attempts, self.base_delay, self.max_delay, self._count_retry,
        )

    async def _index(self, batch: list[Artwork]) -> None:
        try:
            await self.es.call(lambda: self.search.index_batch(batch), settings.write_timeout_s)
        except ComponentUnavailable as e:
            self.index_backlog_events += 1
            log.warning("Індексація відкладена (%s): %s записів чекають на диску", e, len(batch))
            await self.spill.append("index", batch)

    async def write_batch(self, batch: list[Artwork]) -> None:
        """Шлях Pipeline. Виняток = пачку не записано (Pipeline відкладе її на диск)."""
        await self._save_primary(batch)
        await self._index(batch)

    # --- CRUD (API) ---
    async def create(self, artwork: Artwork) -> Artwork:
        await self._save_primary([artwork])
        await self._index([artwork])
        return artwork

    async def update(self, artwork_id: str, fields: dict) -> Artwork | None:
        updated = await self.mongo.call(lambda: self.artworks.update(artwork_id, fields))
        if not updated:
            return None
        art = await self.mongo.call(lambda: self.artworks.get_by_id(artwork_id))
        if art is not None:
            await self._index([art])
        return art

    async def delete(self, artwork_id: str) -> bool:
        art = await self.mongo.call(lambda: self.artworks.get_by_id(artwork_id))
        if art is None:
            return False
        deleted = await self.mongo.call(lambda: self.artworks.delete(artwork_id))
        if deleted:
            try:
                await self.es.call(lambda: self.search.delete(artwork_id))
            except ComponentUnavailable:
                log.warning("Видалення з індексу відкладено для %s", artwork_id)
                await self.spill.append("unindex", [art])
        return deleted

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:16]

    # --- відновлення після повернення БД ---
    async def replay(self) -> dict[str, int]:
        """Дописує відкладене з диска. Викликається фоновим циклом; один збій зупиняє цей вид до наступного разу."""
        done = {k: 0 for k in KINDS}
        for kind in KINDS:
            for path in self.spill.files(kind):
                try:
                    items = await self.spill.read(path)
                    if kind == "primary":
                        await self.mongo.call(lambda: self.artworks.save_batch(items), settings.write_timeout_s)
                        await self._index(items)
                    elif kind == "index":
                        await self.es.call(lambda: self.search.index_batch(items), settings.write_timeout_s)
                    else:
                        for a in items:
                            await self.es.call(lambda a=a: self.search.delete(a.id))
                except ComponentUnavailable:
                    break
                await self.spill.remove(kind, path, len(items))
                done[kind] += len(items)
                self.replayed += len(items)
                log.info("Відновлено з диска (%s): %s записів", kind, len(items))
        return done
