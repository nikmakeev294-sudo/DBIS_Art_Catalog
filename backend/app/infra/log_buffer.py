"""Кільцевий буфер останніх записів лога для GET /api/logs та SSE-потоку /api/logs/stream.
Повний лог лежить у файлі logs/app.log (ротація), при старті буфер підвантажується з його кінця."""
import asyncio
import logging
import re
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_SECRET = re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization)\b(\s*[=:]\s*)\S+")
_URL_CRED = re.compile(r"(?<=://)[^/\s:@]+:[^@\s]+@")
_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),(\d{3}) \| (\w+)\s*\| (\S+) \| (.*)$")


def sanitize(text: str) -> str:
    """Не віддаємо в браузер паролі, токени, логін:пароль у URL."""
    return _URL_CRED.sub("***:***@", _SECRET.sub(r"\1\2***", text))


def make_entry(ts: datetime, level: str, name: str, message: str) -> dict:
    return {"timestamp": ts.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": level, "source": name.removeprefix("app."), "message": sanitize(message)}


def matches(entry: dict, levels: set[str] | None, q: str | None) -> bool:
    if levels and entry["level"] not in levels:
        return False
    return not q or q.lower() in (entry["message"] + " " + entry["source"]).lower()


class LogBuffer(logging.Handler):
    def __init__(self, capacity: int = 2000) -> None:
        super().__init__(logging.DEBUG)
        self.entries: deque[dict] = deque(maxlen=capacity)
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.loaded = False

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if record.exc_info and record.exc_info[0]:
            msg += f" | {record.exc_info[0].__name__}: {record.exc_info[1]}"
        entry = make_entry(datetime.fromtimestamp(record.created, timezone.utc), record.levelname, record.name, msg)
        self.entries.append(entry)
        if self._loop is not None:
            for q in list(self._subs):
                self._loop.call_soon_threadsafe(self._push, q, entry)

    @staticmethod
    def _push(q: asyncio.Queue, entry: dict) -> None:
        try:
            q.put_nowait(entry)
        except asyncio.QueueFull:  # повільний клієнт пропускає записи
            pass

    def subscribe(self) -> asyncio.Queue:
        self._loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def query(self, levels: set[str] | None = None, q: str | None = None, limit: int = 200) -> list[dict]:
        found = [e for e in self.entries if matches(e, levels, q)]
        return found[-limit:]  # від старих до нових

    def load_file(self, path: Path, max_bytes: int = 256_000) -> int:
        """Підвантажує кінець файлу логів (так логи видно і після перезапуску контейнера)."""
        self.loaded = True
        if not path.exists():
            return 0
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - max_bytes))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
        n = 0
        for line in lines:
            m = _LINE.match(line)
            if m:  # рядки трейсбеків пропускаються
                d, t, ms, level, name, msg = m.groups()
                ts = datetime.fromisoformat(f"{d}T{t}.{ms}+00:00")  # у логах час UTC
                self.entries.append(make_entry(ts, level, name, msg))
                n += 1
        return n


LOG_BUFFER = LogBuffer()
