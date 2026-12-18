from abc import ABC, abstractmethod
from typing import Any

from app.domain.filters import Filters
from app.domain.models import Artist, Artwork, Museum

# sort: "year", "-year", "title", "-title" ("-" = за спаданням)


class ArtworkWriteRepo(ABC):
    """Основне сховище (MongoDB): запис, читання за ключем, каталог з фільтрами."""

    @abstractmethod
    async def save_batch(self, artworks: list[Artwork]) -> int:
        """Ідемпотентний запис пачки (повторний id не створює дубль). Повертає кількість."""

    @abstractmethod
    async def get_by_id(self, artwork_id: str) -> Artwork | None: ...

    @abstractmethod
    async def update(self, artwork_id: str, fields: dict[str, Any]) -> bool: ...

    @abstractmethod
    async def delete(self, artwork_id: str) -> bool: ...

    @abstractmethod
    async def list_filtered(
        self, filters: Filters, sort: str, page: int, page_size: int
    ) -> tuple[list[Artwork], int]:
        """Повертає (елементи сторінки, загальна кількість)."""

    @abstractmethod
    async def count(self) -> int: ...

    async def ping(self) -> bool:
        return True

    async def shard_stats(self) -> list[dict] | None:
        """[{"shard", "documents", "available"}] або None, якщо шардів немає."""
        return None


class SearchRepo(ABC):
    """Пошуковий рушій (Elasticsearch)."""

    @abstractmethod
    async def index_batch(self, artworks: list[Artwork]) -> int: ...

    @abstractmethod
    async def search(
        self, query: str, page: int, page_size: int,
        filters: Filters | None = None, sort: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Повертає (елементи, всього). Елемент = поля Artwork + snippets + title_html.
        sort=None означає сортування за релевантністю."""

    @abstractmethod
    async def delete(self, artwork_id: str) -> bool: ...

    async def ping(self) -> bool:
        return True


class GraphRepo(ABC):
    """Довідники (художники, музеї), їх твори та рекомендації.
    Зараз реалізовано на MongoDB (запити за artist_id/museum_id). Neo4j - можлива заміна."""

    @abstractmethod
    async def save_reference(self, artists: list[Artist], museums: list[Museum]) -> None: ...

    @abstractmethod
    async def link_batch(self, artworks: list[Artwork]) -> int: ...

    @abstractmethod
    async def get_artist(self, artist_id: str) -> Artist | None: ...

    @abstractmethod
    async def get_museum(self, museum_id: str) -> Museum | None: ...

    @abstractmethod
    async def get_artist_artworks(
        self, artist_id: str, page: int, page_size: int
    ) -> tuple[list[Artwork], int]: ...

    @abstractmethod
    async def get_museum_artworks(
        self, museum_id: str, page: int, page_size: int
    ) -> tuple[list[Artwork], int]: ...

    @abstractmethod
    async def recommend(self, artwork_id: str, limit: int) -> list[Artwork]: ...


class CachePort(ABC):
    """Кеш (Redis). Недоступний кеш не повинен ламати запити: get повертає None."""

    @abstractmethod
    async def get(self, key: str) -> Any | None: ...

    @abstractmethod
    async def set(self, key: str, value: Any, ttl_seconds: int = 60) -> None: ...

    def stats(self) -> dict:
        return {"hits": 0, "misses": 0, "available": True}

    async def ping(self) -> bool:
        return True
