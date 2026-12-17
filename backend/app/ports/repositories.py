from abc import ABC, abstractmethod
from typing import Any

from app.domain.models import Artist, Artwork, Museum


class ArtworkWriteRepo(ABC):
    """Основне сховище (Mongo): запис і читання за ключем."""

    @abstractmethod
    async def save_batch(self, artworks: list[Artwork]) -> int:
        """Ідемпотентний запис пачки. Повертає кількість записаних."""

    @abstractmethod
    async def get_by_id(self, artwork_id: str) -> Artwork | None: ...

    @abstractmethod
    async def update(self, artwork_id: str, fields: dict[str, Any]) -> bool: ...

    @abstractmethod
    async def delete(self, artwork_id: str) -> bool: ...

    @abstractmethod
    async def list_filtered(
        self,
        style: str | None,
        year_from: int | None,
        year_to: int | None,
        material: str | None,
        country: str | None,
        sort: str,
        page: int,
        page_size: int,
    ) -> tuple[list[Artwork], int]:
        """Повертає (елементи сторінки, загальна кількість)."""

    @abstractmethod
    async def count(self) -> int: ...


class SearchRepo(ABC):
    """Пошуковий рушій (Elasticsearch)."""

    @abstractmethod
    async def index_batch(self, artworks: list[Artwork]) -> int: ...

    @abstractmethod
    async def search(
        self, query: str, page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Повертає (результати зі snippets/highlight, всього знайдено)."""


class GraphRepo(ABC):
    """Графова БД (Neo4j): зв'язки та рекомендації."""

    @abstractmethod
    async def link_batch(self, artworks: list[Artwork]) -> int: ...

    @abstractmethod
    async def get_artist(self, artist_id: str) -> Artist | None: ...

    @abstractmethod
    async def get_artist_artworks(self, artist_id: str) -> list[Artwork]: ...

    @abstractmethod
    async def get_museum_artworks(self, museum_id: str) -> list[Artwork]: ...

    @abstractmethod
    async def recommend(self, artwork_id: str, limit: int) -> list[Artwork]: ...

    @abstractmethod
    async def get_museum(self, museum_id: str) -> Museum | None: ...


class CachePort(ABC):
    """Кеш (Redis)."""

    @abstractmethod
    async def get(self, key: str) -> Any | None: ...

    @abstractmethod
    async def set(self, key: str, value: Any, ttl_seconds: int = 60) -> None: ...
