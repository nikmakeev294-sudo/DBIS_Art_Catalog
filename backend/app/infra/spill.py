"""Диск-буфер: тут лежать дані, які не вдалося записати (або проіндексувати) одразу.
Кожна пачка = окремий файл JSONL (одна картина в рядку). Запис атомарний (tmp + rename).

Види (kind):
  primary  - пачка НЕ записана в основне сховище (MongoDB);
  index    - записана в MongoDB, але не проіндексована в Elasticsearch;
  unindex  - видалена з MongoDB, але ще не видалена з Elasticsearch.
Усі операції повторювані (ідемпотентні): запис за тим самим id просто перезаписує документ."""
import asyncio
import logging
import time
import uuid
from pathlib import Path

from app.domain.models import Artwork

log = logging.getLogger("app.spill")
KINDS = ("primary", "index", "unindex")


class SpillStore:
    def __init__(self, directory: str, max_records: int) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_records = max_records
        self.lost = 0  # записи, які не вдалося зберегти навіть на диск
        self._counts = {k: 0 for k in KINDS}
        for kind in KINDS:  # після перезапуску відновлюємо лічильники з файлів
            for path in self.files(kind):
                self._counts[kind] += sum(1 for _ in path.open("rb"))

    def files(self, kind: str) -> list[Path]:
        return sorted(self.dir.glob(f"{kind}-*.jsonl"))  # ім'я містить час: спершу найстаріші

    def pending(self, kind: str | None = None) -> int:
        return self._counts[kind] if kind else sum(self._counts.values())

    def is_full(self) -> bool:
        """Для primary: Pipeline перестає читати чергу, і тиск іде на генератор."""
        return self._counts["primary"] >= self.max_records

    async def append(self, kind: str, artworks: list[Artwork]) -> bool:
        if not artworks:
            return True
        if kind != "primary" and self._counts[kind] >= self.max_records:
            log.error("Буфер '%s' переповнено (%s), %s записів не збережено", kind,
                      self._counts[kind], len(artworks))
            self.lost += len(artworks)
            return False
        try:
            await asyncio.to_thread(self._write, kind, artworks)
        except OSError:
            log.exception("Не вдалося записати буфер '%s' на диск, втрачено %s записів", kind, len(artworks))
            self.lost += len(artworks)
            return False
        self._counts[kind] += len(artworks)
        log.warning("На диск (%s) відкладено %s записів; очікують: %s", kind, len(artworks), self._counts[kind])
        return True

    def _write(self, kind: str, artworks: list[Artwork]) -> None:
        name = f"{kind}-{time.time_ns():020d}-{uuid.uuid4().hex[:6]}.jsonl"
        tmp = self.dir / (name + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for a in artworks:
                f.write(a.model_dump_json() + "\n")
        tmp.replace(self.dir / name)

    async def read(self, path: Path) -> list[Artwork]:
        return await asyncio.to_thread(self._read, path)

    def _read(self, path: Path) -> list[Artwork]:
        items = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                items.append(Artwork.model_validate_json(line))
            except ValueError:
                log.error("Пошкоджений рядок у %s пропущено", path.name)
                self.lost += 1
        return items

    async def remove(self, kind: str, path: Path, n: int) -> None:
        await asyncio.to_thread(path.unlink, missing_ok=True)
        self._counts[kind] = max(0, self._counts[kind] - n)
