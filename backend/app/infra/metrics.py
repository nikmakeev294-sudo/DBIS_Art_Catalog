import time
from collections import deque


class RateCounter:
    """Лічильник подій зі ковзним вікном (за замовчуванням 5 с) -> події на секунду."""

    def __init__(self, window: int = 5) -> None:
        self.window = window
        self.total = 0
        self._buckets: deque[list[int]] = deque()  # [секунда, кількість]
        self._start = time.monotonic()

    def add(self, n: int = 1) -> None:
        sec = int(time.monotonic())
        self.total += n
        if self._buckets and self._buckets[-1][0] == sec:
            self._buckets[-1][1] += n
        else:
            self._buckets.append([sec, n])
        self._trim(sec)

    def _trim(self, now_sec: int) -> None:
        while self._buckets and self._buckets[0][0] <= now_sec - self.window:
            self._buckets.popleft()

    def rate(self) -> float:
        now = time.monotonic()
        self._trim(int(now))
        elapsed = min(float(self.window), max(now - self._start, 1.0))
        return round(sum(c for _, c in self._buckets) / elapsed, 1)
