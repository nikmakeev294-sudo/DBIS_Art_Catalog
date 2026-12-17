"""Шар кешування (Redis). Відмовостійкий: якщо Redis недоступний — запит іде в БД (fail-open).

* TTL з розкидом ±10% (щоб ключі не «протухали» одночасно);
* single-flight: при промаху лише один потік рахує значення, інші чекають (захист від cache stampede);
* версія кешу: invalidate_all() миттєво «знецінює» всі ключі за O(1), без KEYS *;
  версія читається ОДИН раз на виклик get_or_compute — пізніший invalidate не дозволить записати старе значення під новою версією;
* lock має токен власника (compare-and-delete), тому довгий compute не знімає чужий lock;
* лічильники hit/miss у Redis: miss = лише потік, що реально звертається до БД; той, хто дочекався чужого результату, — hit;
* circuit breaker: після помилки Redis кеш вимикається на `cooldown` секунд.
НЕ викликайте invalidate_all() на кожен батч генератора: hit ratio впаде майже до нуля.
"""
import json
import logging
import random
import time
import uuid
from typing import Callable

import redis

log = logging.getLogger("bookdb.cache")

_UNLOCK = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


def make_client(url: str) -> redis.Redis:
    """Клієнт з короткими таймаутами й без повторів: недоступний Redis не повинен гальмувати запити."""
    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=0.3, socket_timeout=0.5,
                                retry=None, health_check_interval=30)


class QueryCache:
    def __init__(self, client: redis.Redis, ttl: int = 300, prefix: str = "bs", lock_ttl: int = 10,
                 wait_s: float = 2.0, cooldown: float = 5.0):
        self.r, self.ttl, self.p, self.lock_ttl, self.wait_s = client, ttl, prefix, lock_ttl, wait_s
        self.cooldown, self._down_until = cooldown, 0.0

    # --- circuit breaker
    def _up(self) -> bool:
        return time.time() >= self._down_until

    def _fail(self, e) -> None:
        self._down_until = time.time() + self.cooldown
        log.warning("redis unavailable, cache bypassed for %.0fs: %s", self.cooldown, e)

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
            self.r.set(self._k(ver, key), json.dumps(value, ensure_ascii=False), ex=max(ttl, 1))
        except redis.RedisError as e:
            self._fail(e)

    # --- публічне API
    def get(self, key: str):
        return self._get(self._version(), key)

    def set(self, key: str, value) -> None:
        self._set(self._version(), key, value)

    def get_or_compute(self, key: str, compute: Callable[[], object]):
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

    def stats(self) -> dict:
        if not self._up():
            return {"hit": 0, "miss": 0, "ratio": 0.0, "available": False}
        try:
            hit = int(self.r.get(f"{self.p}:stat:hit") or 0)
            miss = int(self.r.get(f"{self.p}:stat:miss") or 0)
        except redis.RedisError as e:
            self._fail(e)
            return {"hit": 0, "miss": 0, "ratio": 0.0, "available": False}
        total = hit + miss
        return {"hit": hit, "miss": miss, "ratio": round(hit / total, 3) if total else 0.0, "available": True}
