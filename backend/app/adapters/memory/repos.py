import re
from typing import Any

from app.domain.models import Artist, Artwork, Museum
from app.ports.repositories import ArtworkWriteRepo, CachePort, GraphRepo, SearchRepo


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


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
        self, style, year_from, year_to, material, country, sort, page, page_size
    ) -> tuple[list[Artwork], int]:
        items = list(self._data.values())
        if style:
            items = [a for a in items if a.style.lower() == style.lower()]
        if material:
            items = [a for a in items if a.material.lower() == material.lower()]
        if country:
            items = [a for a in items if a.country.lower() == country.lower()]
        if year_from is not None:
            items = [a for a in items if a.year >= year_from]
        if year_to is not None:
            items = [a for a in items if a.year <= year_to]
        reverse = sort.startswith("-")
        key = sort.lstrip("-") or "year"
        items.sort(key=lambda a: getattr(a, key, a.year), reverse=reverse)
        total = len(items)
        start = (page - 1) * page_size
        return items[start : start + page_size], total

    async def count(self) -> int:
        return len(self._data)


class MemorySearchRepo(SearchRepo):
    def __init__(self) -> None:
        self._docs: dict[str, Artwork] = {}

    async def index_batch(self, artworks: list[Artwork]) -> int:
        for a in artworks:
            self._docs[a.id] = a
        return len(artworks)

    async def search(
        self, query: str, page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]:
        words = _tokens(query)
        if not words:
            return [], 0
        hits = []
        for a in self._docs.values():
            text = f"{a.title} {a.description} {a.artist_name}".lower()
            if all(w in text for w in words):
                snippet = a.description[:150]
                for w in words:
                    snippet = re.sub(f"(?i)({re.escape(w)})", r"<em>\1</em>", snippet)
                hits.append({"id": a.id, "title": a.title, "snippet": snippet})
        total = len(hits)
        start = (page - 1) * page_size
        return hits[start : start + page_size], total


class MemoryGraphRepo(GraphRepo):
    def __init__(self) -> None:
        self._artworks: dict[str, Artwork] = {}
        self._artists: dict[str, Artist] = {}
        self._museums: dict[str, Museum] = {}

    async def link_batch(self, artworks: list[Artwork]) -> int:
        for a in artworks:
            self._artworks[a.id] = a
            self._artists.setdefault(
                a.artist_id,
                Artist(
                    id=a.artist_id, name=a.artist_name, country=a.country,
                    style=a.style, birth_year=a.year - 40, biography="",
                ),
            )
            self._museums.setdefault(
                a.museum_id,
                Museum(id=a.museum_id, name=a.museum_name, city="", country=a.country),
            )
        return len(artworks)

    async def get_artist(self, artist_id: str) -> Artist | None:
        return self._artists.get(artist_id)

    async def get_artist_artworks(self, artist_id: str) -> list[Artwork]:
        items = [a for a in self._artworks.values() if a.artist_id == artist_id]
        return sorted(items, key=lambda a: a.title)

    async def get_museum_artworks(self, museum_id: str) -> list[Artwork]:
        items = [a for a in self._artworks.values() if a.museum_id == museum_id]
        return sorted(items, key=lambda a: a.title)

    async def recommend(self, artwork_id: str, limit: int) -> list[Artwork]:
        base = self._artworks.get(artwork_id)
        if base is None:
            return []
        similar = [
            a for a in self._artworks.values()
            if a.id != base.id and (a.style == base.style or a.artist_id == base.artist_id)
        ]
        return similar[:limit]

    async def get_museum(self, museum_id: str) -> Museum | None:
        return self._museums.get(museum_id)


class MemoryCache(CachePort):
    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def get(self, key: str) -> Any | None:
        return self._data.get(key)

    async def set(self, key: str, value: Any, ttl_seconds: int = 60) -> None:
        self._data[key] = value  # TTL у пам'яті поки не емулюємо
