"""Адаптери в оперативній пам'яті: для тестів і явного режиму розробки (ART_STORAGE_MODE=memory)."""
import re
import time
from typing import Any

from app.domain.filters import Filters
from app.domain.models import Artist, Artwork, Museum
from app.ports.repositories import ArtworkWriteRepo, CachePort, GraphRepo, SearchRepo


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _matches(a: Artwork, f: Filters) -> bool:
    return (
        (f.style is None or a.style.lower() == f.style.lower())
        and (f.material is None or a.material.lower() == f.material.lower())
        and (f.country is None or a.country.lower() == f.country.lower())
        and (f.year_from is None or a.year >= f.year_from)
        and (f.year_to is None or a.year <= f.year_to)
    )


def _sort(items: list, sort: str) -> list:
    key = sort.lstrip("-") or "year"
    return sorted(items, key=lambda a: (getattr(a, key), a.id), reverse=sort.startswith("-"))


def _page(items: list, page: int, page_size: int) -> list:
    start = (page - 1) * page_size
    return items[start : start + page_size]


class MemoryArtworkRepo(ArtworkWriteRepo):
    def __init__(self) -> None:
        self._data: dict[str, Artwork] = {}

    async def save_batch(self, artworks: list[Artwork]) -> int:
        for a in artworks:
            self._data[a.id] = a  # ідемпотентно: той самий id перезаписується
        return len(artworks)

    async def get_by_id(self, artwork_id: str) -> Artwork | None:
        return self._data.get(artwork_id)

    async def update(self, artwork_id: str, fields: dict[str, Any]) -> bool:
        a = self._data.get(artwork_id)
        if a is None:
            return False
        self._data[artwork_id] = a.model_copy(update=fields)
        return True

    async def delete(self, artwork_id: str) -> bool:
        return self._data.pop(artwork_id, None) is not None

    async def list_filtered(
        self, filters: Filters, sort: str, page: int, page_size: int
    ) -> tuple[list[Artwork], int]:
        items = _sort([a for a in self._data.values() if _matches(a, filters)], sort)
        return _page(items, page, page_size), len(items)

    async def count(self) -> int:
        return len(self._data)


class MemorySearchRepo(SearchRepo):
    def __init__(self) -> None:
        self._docs: dict[str, Artwork] = {}

    async def index_batch(self, artworks: list[Artwork]) -> int:
        for a in artworks:
            self._docs[a.id] = a
        return len(artworks)

    async def delete(self, artwork_id: str) -> bool:
        return self._docs.pop(artwork_id, None) is not None

    async def search(
        self, query: str, page: int, page_size: int,
        filters: Filters | None = None, sort: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        words = _tokens(query)
        if not words:
            return [], 0
        filters = filters or Filters()
        found = []
        for a in self._docs.values():
            text = f"{a.title} {a.description} {a.artist_name}".lower()
            if _matches(a, filters) and all(w in text for w in words):
                found.append(a)
        if sort:
            found = _sort(found, sort)
        hits = []
        for a in _page(found, page, page_size):
            snippet = a.description[:150]
            for w in words:
                snippet = re.sub(f"(?i)({re.escape(w)})", r"<mark>\1</mark>", snippet)
            hits.append({**a.model_dump(mode="json"), "snippets": [snippet], "title_html": a.title})
        return hits, len(found)


class MemoryGraphRepo(GraphRepo):
    def __init__(self, source: "MemoryArtworkRepo | None" = None) -> None:
        # source: спільний словник із сховищем картин (як у Mongo, де це одна колекція)
        self._artworks: dict[str, Artwork] = source._data if source is not None else {}
        self._artists: dict[str, Artist] = {}
        self._museums: dict[str, Museum] = {}

    async def save_reference(self, artists: list[Artist], museums: list[Museum]) -> None:
        for a in artists:
            self._artists[a.id] = a
        for m in museums:
            self._museums[m.id] = m

    async def link_batch(self, artworks: list[Artwork]) -> int:
        for a in artworks:
            self._artworks[a.id] = a
        return len(artworks)

    async def get_artist(self, artist_id: str) -> Artist | None:
        return self._artists.get(artist_id)

    async def get_museum(self, museum_id: str) -> Museum | None:
        return self._museums.get(museum_id)

    async def get_artist_artworks(self, artist_id: str, page: int, page_size: int):
        items = _sort([a for a in self._artworks.values() if a.artist_id == artist_id], "title")
        return _page(items, page, page_size), len(items)

    async def get_museum_artworks(self, museum_id: str, page: int, page_size: int):
        items = _sort([a for a in self._artworks.values() if a.museum_id == museum_id], "title")
        return _page(items, page, page_size), len(items)

    async def recommend(self, artwork_id: str, limit: int) -> list[Artwork]:
        """Спершу твори того ж художника, потім того ж стилю (новіші першими)."""
        base = self._artworks.get(artwork_id)
        if base is None:
            return []
        same_artist = _sort([a for a in self._artworks.values()
                             if a.artist_id == base.artist_id and a.id != base.id], "title")[:limit]
        rest = limit - len(same_artist)
        same_style = _sort([a for a in self._artworks.values()
                            if a.style == base.style and a.artist_id != base.artist_id], "-year")[:max(rest, 0)]
        return same_artist + same_style


class MemoryCache(CachePort):
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None or item[0] < time.monotonic():
            self.misses += 1
            return None
        self.hits += 1
        return item[1]

    async def set(self, key: str, value: Any, ttl_seconds: int = 60) -> None:
        self._data[key] = (time.monotonic() + ttl_seconds, value)

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "available": True}
