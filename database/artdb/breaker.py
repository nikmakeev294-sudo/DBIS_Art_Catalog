"""Простий circuit breaker: після помилки компонент пропускається `cooldown` секунд, потім пробуємо знову.

Мета — не чекати таймаут на КОЖЕН запит, коли компонент уже відомо що лежить (Redis, Elasticsearch, MongoDB-читання).
"""
import logging
import threading
import time

log = logging.getLogger("artdb.breaker")


class Breaker:
    def __init__(self, name: str, cooldown: float = 5.0):
        self.name, self.cooldown = name, cooldown
        self._open_until, self.failures, self.last_error = 0.0, 0, None
        self._lock = threading.Lock()

    def allow(self) -> bool:
        return time.time() >= self._open_until

    def fail(self, err) -> None:
        with self._lock:
            self.failures += 1
            self.last_error = f"{type(err).__name__}: {err}"[:300]
            self._open_until = time.time() + self.cooldown
        log.warning("%s unavailable, skipped for %.0fs: %s", self.name, self.cooldown, self.last_error)

    def state(self) -> dict:
        left = max(0.0, self._open_until - time.time())
        return {"state": "open" if left else "closed", "open_for_s": round(left, 1),
                "failures": self.failures, "last_error": self.last_error}
