"""Redis-кеш. Fail-open: якщо Redis недоступний, get повертає None, set нічого не робить,
запити йдуть у БД. Після помилки кеш вимикається на cooldown секунд (простий breaker, як у Артема)."""
import json
import logging
import random
import time
import uuid
from typing import Any

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.infra.config import settings
from app.ports.repositories import CachePort

log = logging.getLogger("app.cache")
PREFIX = "art:backend"


class RedisCache(CachePort):
    def __init__(self, client: aioredis.Redis | None = None, cooldown: float = 5.0) -> None:
        self.r = client or aioredis.Redis.from_url(
            settings.redis_url, decode_responses=True, socket_connect_timeout=0.3, socket_timeout=0.5)
        self.prefix = f"{PREFIX}:{uuid.uuid4().hex}"  # не читаємо старі сторінки після перезапуску
        self.cooldown = cooldown
        self._down_until = 0.0
        self.hits = 0
        self.misses = 0

    def _up(self) -> bool:
        return time.monotonic() >= self._down_until

    def _fail(self, e: Exception) -> None:
        self._down_until = time.monotonic() + self.cooldown
        log.warning("Redis недоступний, кеш обходиться %.0f с: %s", self.cooldown, e)

    async def get(self, key: str) -> Any | None:
        if not self._up():
            return None
        try:
            raw = await self.r.get(f"{self.prefix}:{key}")
        except (RedisError, OSError) as e:
            self._fail(e)
            return None
        if raw is None:
            self.misses += 1
            return None
        self.hits += 1
        return json.loads(raw)

    async def set(self, key: str, value: Any, ttl_seconds: int = 60) -> None:
        if not self._up():
            return
        ttl = max(1, int(ttl_seconds * random.uniform(0.9, 1.1)))  # розкид, щоб ключі не «протухали» разом
        try:
            await self.r.set(f"{self.prefix}:{key}", json.dumps(value, ensure_ascii=False), ex=ttl)
        except (RedisError, OSError) as e:
            self._fail(e)

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "available": self._up()}

    async def ping(self) -> bool:
        try:
            return bool(await self.r.ping())
        except (RedisError, OSError):
            return False

    async def close(self) -> None:
        await self.r.aclose()
