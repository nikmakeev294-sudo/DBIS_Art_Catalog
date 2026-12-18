"""Заглушки для тестів відмовостійкості: репозиторії, які можна «вимкнути»."""
from app.adapters.memory.repos import MemoryArtworkRepo, MemoryCache, MemorySearchRepo


class FlakyArtworkRepo(MemoryArtworkRepo):
    def __init__(self):
        super().__init__()
        self.down = False
        self.calls = 0

    async def save_batch(self, artworks):
        self.calls += 1
        if self.down:
            raise ConnectionError("mongo down")
        return await super().save_batch(artworks)

    async def list_filtered(self, *a, **kw):
        if self.down:
            raise ConnectionError("mongo down")
        return await super().list_filtered(*a, **kw)

    async def get_by_id(self, artwork_id):
        if self.down:
            raise ConnectionError("mongo down")
        return await super().get_by_id(artwork_id)


class FlakySearchRepo(MemorySearchRepo):
    def __init__(self):
        super().__init__()
        self.down = False

    async def index_batch(self, artworks):
        if self.down:
            raise ConnectionError("es down")
        return await super().index_batch(artworks)

    async def search(self, *a, **kw):
        if self.down:
            raise ConnectionError("es down")
        return await super().search(*a, **kw)

    async def delete(self, artwork_id):
        if self.down:
            raise ConnectionError("es down")
        return await super().delete(artwork_id)


class FlakyCache(MemoryCache):
    """Redis, який «впав»: get/set мовчки нічого не роблять (так поводиться RedisCache)."""
    def __init__(self):
        super().__init__()
        self.down = False

    async def get(self, key):
        return None if self.down else await super().get(key)

    async def set(self, key, value, ttl_seconds=60):
        if not self.down:
            await super().set(key, value, ttl_seconds)

    def stats(self):
        return {**super().stats(), "available": not self.down}
