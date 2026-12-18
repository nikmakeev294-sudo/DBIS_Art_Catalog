import asyncio
import time


class TokenBucket:
    def __init__(self, rate: float, burst_seconds: float = 0.2) -> None:
        self._rate = float(rate)
        self._burst_seconds = burst_seconds
        self._tokens = self._capacity()
        self._last = time.monotonic()

    def _capacity(self) -> float:
        # ємність відра: скільки жетонів накопичується за burst_seconds
        return max(1.0, self._rate * self._burst_seconds)

    @property
    def rate(self) -> float:
        return self._rate

    def set_rate(self, rate: float) -> None:
        self._refill()
        self._rate = float(rate)
        self._tokens = min(self._tokens, self._capacity())

    def _refill(self) -> None:
        now = time.monotonic()
        self._tokens = min(
            self._capacity(), self._tokens + (now - self._last) * self._rate
        )
        self._last = now

    async def acquire(self, n: int = 1) -> None:
        """Чекає, поки назбирається n жетонів, і забирає їх."""
        while True:
            self._refill()
            if self._tokens >= n:
                self._tokens -= n
                return
            deficit = n - self._tokens
            await asyncio.sleep(max(0.001, deficit / self._rate))
