"""Таймаути, Circuit Breaker і повторні спроби (exponential backoff + jitter)."""
import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

log = logging.getLogger("app.resilience")
T = TypeVar("T")


class ComponentUnavailable(Exception):
    def __init__(self, component: str, reason: str = "недоступний", circuit_open: bool = False) -> None:
        super().__init__(f"{component}: {reason}")
        self.component, self.reason, self.circuit_open = component, reason, circuit_open


class ComponentTimeout(ComponentUnavailable):
    pass


class CircuitBreaker:
    """closed -> (N помилок підряд) -> open -> (через reset_timeout) -> half_open -> один пробний виклик."""

    def __init__(self, name: str, failure_threshold: int, reset_timeout: float) -> None:
        self.name, self.failure_threshold, self.reset_timeout = name, failure_threshold, reset_timeout
        self.state = "closed"
        self.failures = 0
        self._opened_at = 0.0
        self._trial = False

    def allow(self) -> bool:
        if self.state == "closed":
            return True
        if self.state == "open":
            if time.monotonic() - self._opened_at < self.reset_timeout:
                return False
            self.state, self._trial = "half_open", False
            log.info("Breaker %s: half_open, пробний виклик", self.name)
        if self._trial:  # у half_open пропускаємо лише один виклик
            return False
        self._trial = True
        return True

    def success(self) -> None:
        if self.state != "closed":
            log.info("Breaker %s: closed (компонент відновився)", self.name)
        self.state, self.failures, self._trial = "closed", 0, False

    def failure(self) -> None:
        self.failures += 1
        if self.state == "half_open" or self.failures >= self.failure_threshold:
            if self.state != "open":
                log.warning("Breaker %s: open після %s помилок", self.name, self.failures)
            self.state, self._opened_at, self._trial = "open", time.monotonic(), False

    def cancelled(self) -> None:
        self._trial = False


class ComponentGuard:
    """Обгортка для виклику зовнішнього компонента: breaker + таймаут."""

    def __init__(self, name: str, timeout: float, failure_threshold: int, reset_timeout: float) -> None:
        self.name, self.timeout = name, timeout
        self.breaker = CircuitBreaker(name, failure_threshold, reset_timeout)
        self.last_error: str | None = None

    async def call(self, func: Callable[[], Awaitable[T]], timeout: float | None = None) -> T:
        if not self.breaker.allow():
            raise ComponentUnavailable(self.name, "circuit breaker відкритий", circuit_open=True)
        try:
            result = await asyncio.wait_for(func(), timeout or self.timeout)
        except asyncio.TimeoutError:
            self.breaker.failure()
            self.last_error = "таймаут"
            raise ComponentTimeout(self.name, "таймаут") from None
        except asyncio.CancelledError:
            self.breaker.cancelled()
            raise
        except Exception as e:
            self.breaker.failure()
            self.last_error = f"{type(e).__name__}: {e}"[:200]
            log.debug("%s: помилка виклику: %s", self.name, self.last_error)
            raise ComponentUnavailable(self.name, type(e).__name__) from e
        self.breaker.success()
        return result


async def with_retry(
    func: Callable[[], Awaitable[T]],
    attempts: int,
    base_delay: float,
    max_delay: float,
    on_retry: Callable[[], None] | None = None,
) -> T:
    """Обмежена кількість спроб; пауза = випадкове число від 0 до min(max, base * 2^n) ('full jitter').
    Якщо breaker відкритий, повторювати марно: виняток одразу."""
    for attempt in range(1, attempts + 1):
        try:
            return await func()
        except ComponentUnavailable as e:
            if attempt == attempts or e.circuit_open:
                raise
            if on_retry:
                on_retry()
            delay = random.uniform(0, min(max_delay, base_delay * 2 ** (attempt - 1)))
            log.warning("Спроба %s/%s не вдалася (%s), повтор через %.2f с", attempt, attempts, e, delay)
            await asyncio.sleep(delay)
    raise RuntimeError("unreachable")
