"""Шар кешування (Redis). Відмовостійкий: якщо Redis недоступний — запит іде в БД (fail-open).

* TTL з розкидом ±10% (щоб ключі не «протухали» одночасно);
* single-flight: при промаху лише один потік рахує значення, інші чекають (захист від cache stampede);
* версія кешу: invalidate_all() миттєво «знецінює» всі ключі за O(1), без KEYS *;
  версія читається ОДИН раз на виклик get_or_compute — пізніший invalidate не дозволить записати старе значення під новою версією;
* lock має токен власника (compare-and-delete), тому довгий compute не знімає чужий lock;
* лічильники hits/misses у Redis (спільні для всіх процесів бекенду): miss = лише потік, що реально звертається до БД;
* circuit breaker: після помилки Redis кеш вимикається на `cooldown` секунд; короткі таймаути з'єднання (0.3/0.5 с);
* `cacheable(value)` — можна не кешувати відповідь (напр., деградовану відповідь із запасного рушія пошуку).
invalidate_all() викликається після update/delete; НЕ викликайте його на кожен батч генератора (hit rate впаде до нуля).
"""
import json
import logging
import random
import time
import uuid
from typing import Callable

import redis

from .breaker import Breaker

log = logging.getLogger("artdb.cache")

_UNLOCK = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


def make_client(url: str) -> redis.Redis:
    """Клієнт з короткими таймаутами й без повторів: недоступний Redis не повинен гальмувати запити."""
    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=0.3, socket_timeout=0.5,
                                retry=None, health_check_interval=30)


class QueryCache:
    def __init__(self, client: redis.Redis, ttl: int = 60, prefix: str = "art", lock_ttl: int = 10,
                 wait_s: float = 2.0, cooldown: float = 5.0):
        self.r, self.ttl, self.p, self.lock_ttl, self.wait_s = client, ttl, prefix, lock_ttl, wait_s
        self.breaker = Breaker("redis", cooldown)

    def _up(self) -> bool:
        return self.breaker.allow()

    def _fail(self, e) -> None:
        self.breaker.fail(e)

    # --- ключі (версія передається явно)
    def _version(self) -> str:
        if not self._up():
            return "0"
        try:
            return self.r.get(f"{self.p}:ver") or "0"
        except redis.RedisError as e:
            self._fail(e)
            return "0"

    def _k(self, ver: str, key: str) -> str:
        return f"{self.p}:{ver}:{key}"

    def _count(self, name: str):
        if not self._up():
            return
        try:
            self.r.incr(f"{self.p}:stat:{name}")
        except redis.RedisError as e:
            self._fail(e)

    def _get(self, ver: str, key: str):
        if not self._up():
            return None
        try:
            raw = self.r.get(self._k(ver, key))
        except redis.RedisError as e:
            self._fail(e)
            return None
        return json.loads(raw) if raw is not None else None

    def _set(self, ver: str, key: str, value) -> None:
        if not self._up():
            return
        ttl = int(self.ttl * random.uniform(0.9, 1.1))
        try:
            self.r.set(self._k(ver, key), json.dumps(value, ensure_ascii=False, default=str), ex=max(ttl, 1))
        except redis.RedisError as e:
            self._fail(e)

    # --- публічне API
    def get(self, key: str):
        return self._get(self._version(), key)

    def set(self, key: str, value) -> None:
        self._set(self._version(), key, value)

    def get_or_compute(self, key: str, compute: Callable[[], object],
                       cacheable: Callable[[object], bool] | None = None):
        if not self._up():                       # Redis «лежить» — без блокувань, одразу в БД
            return compute()
        ver = self._version()                    # одна версія на весь виклик
        hit = self._get(ver, key)
        if hit is not None:
            self._count("hit")
            return hit
        lock_key, token, got_lock = self._k(ver, key) + ":lock", uuid.uuid4().hex, False
        try:
            got_lock = bool(self.r.set(lock_key, token, nx=True, ex=self.lock_ttl))
        except redis.RedisError as e:
            self._fail(e)
            return compute()
        if not got_lock:                         # хтось уже рахує — чекаємо на його результат
            deadline = time.time() + self.wait_s
            while time.time() < deadline and self._up():
                time.sleep(0.02)
                hit = self._get(ver, key)
                if hit is not None:
                    self._count("hit")           # відповідь отримано без звернення до БД
                    return hit
        self._count("miss")                      # у БД ходить лише цей потік
        try:
            value = compute()
            if cacheable is None or cacheable(value):
                self._set(ver, key, value)
            return value
        finally:
            if got_lock and self._up():
                try:
                    self.r.eval(_UNLOCK, 1, lock_key, token)
                except redis.RedisError as e:
                    self._fail(e)

    def invalidate_all(self) -> None:
        if not self._up():
            return
        try:
            self.r.incr(f"{self.p}:ver")
        except redis.RedisError as e:
            self._fail(e)

    def reset_stats(self) -> None:
        if self._up():
            try:
                self.r.delete(f"{self.p}:stat:hit", f"{self.p}:stat:miss")
            except redis.RedisError as e:
                self._fail(e)

    def ping_ms(self) -> float:
        """Затримка PING у мс; кидає redis.RedisError, якщо Redis недоступний."""
        t0 = time.perf_counter()
        self.r.ping()
        return round((time.perf_counter() - t0) * 1000, 2)

    def stats(self) -> dict:
        out = {"hits": 0, "misses": 0, "hit_rate": 0.0, "available": False, "breaker": self.breaker.state()}
        if not self._up():
            return out
        try:
            hits = int(self.r.get(f"{self.p}:stat:hit") or 0)
            misses = int(self.r.get(f"{self.p}:stat:miss") or 0)
        except redis.RedisError as e:
            self._fail(e)
            out["breaker"] = self.breaker.state()
            return out
        total = hits + misses
        out.update(hits=hits, misses=misses, hit_rate=round(hits / total, 3) if total else 0.0, available=True)
        return out
