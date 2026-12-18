import os
import shutil
import socket
import subprocess
import time

import mongomock
import pytest
import redis
from elastic_transport import ConnectionError as ESConnectionError

from artdb import mongo_store as ms


def _shim_mongomock_bulk():
    """pymongo ≥ 4.11 передає в ReplaceOne/UpdateOne аргумент sort, якого mongomock 4.3 не знає.
    Лише для юніт-тестів: приймаємо й ігноруємо його (на справжньому MongoDB ця шпаринка не потрібна)."""
    import inspect
    from mongomock.collection import BulkOperationBuilder
    for name in ("add_replace", "add_update"):
        orig = getattr(BulkOperationBuilder, name)
        if "sort" in inspect.signature(orig).parameters:
            continue

        def wrapper(self, *a, _orig=orig, sort=None, **kw):
            return _orig(self, *a, **kw)
        setattr(BulkOperationBuilder, name, wrapper)


_shim_mongomock_bulk()


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="session")
def redis_server(tmp_path_factory):
    """Справжній Redis (тести кешу не використовують моки). Повертає kwargs для redis.Redis(...).
    1) локальний redis-server на вільному порту (Linux/macOS/WSL);
    2) інакше — Redis з docker compose (Windows): REDIS_TEST_URL, за замовчуванням redis://localhost:6379/15
       (окрема БД 15; чиститься лише вона — FLUSHDB, не FLUSHALL)."""
    exe = shutil.which("redis-server")
    if not exe:
        url = os.getenv("REDIS_TEST_URL", "redis://localhost:6379/15")
        c = redis.Redis.from_url(url, socket_connect_timeout=0.5)
        try:
            c.ping()
        except redis.RedisError:
            pytest.skip("немає redis-server і недоступний " + url)
        kw = c.connection_pool.connection_kwargs
        yield {"host": kw.get("host", "localhost"), "port": kw.get("port", 6379), "db": kw.get("db", 15)}
        return
    port = _free_port()
    proc = subprocess.Popen([exe, "--port", str(port), "--save", "", "--appendonly", "no",
                             "--dir", str(tmp_path_factory.mktemp("redis"))],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = redis.Redis(port=port, decode_responses=True)
    for _ in range(50):
        try:
            client.ping(); break
        except redis.ConnectionError:
            time.sleep(0.1)
    yield {"host": "127.0.0.1", "port": port, "db": 0}
    proc.terminate(); proc.wait(timeout=5)


@pytest.fixture
def rclient(redis_server):
    c = redis.Redis(**redis_server, decode_responses=True)
    c.flushdb()
    return c


@pytest.fixture
def mdb():
    d = mongomock.MongoClient(tz_aware=True).art_catalog
    ms.ensure_indexes(d)
    return d


def art(i, style="Імпресіонізм", year=1900, artist="a001", museum="m001", material="Олія", country="Франція",
        title=None, description="Пейзаж із мазком і колоритом."):
    return {"id": f"id{i:04d}", "title": title or f"Твір {i:04d}", "year": year, "style": style, "material": material,
            "country": country, "description": description, "artist_id": artist, "artist_name": f"Художник {artist}",
            "museum_id": museum, "museum_name": f"Музей {museum}", "created_at": "2026-12-17T10:00:00+00:00"}


class FakeSearch:
    """Заглушка ArtSearch для тестів фасаду: in-memory індекс, який можна «вимкнути» (down=True)."""
    def __init__(self):
        self.docs, self.down, self.calls = {}, False, []

    def _check(self):
        if self.down:
            raise ESConnectionError("elasticsearch is down")

    def ensure_index(self):
        self._check(); return False

    def index_artworks(self, items, refresh=False):
        self._check()
        for a in items:
            a = ms.to_api(ms.to_doc(a))
            self.docs[a["id"]] = a
        return len(items), []

    def delete(self, artwork_id, refresh="wait_for"):
        self._check(); return self.docs.pop(str(artwork_id), None) is not None

    def get(self, artwork_id):
        self._check(); return self.docs.get(str(artwork_id))

    def count(self):
        self._check(); return len(self.docs)

    def search(self, query="", **kw):
        self._check(); self.calls.append((query, kw))
        items = [d for d in self.docs.values() if not query or query.lower() in (d["title"] + d["description"]).lower()]
        if kw.get("style"):
            items = [d for d in items if d["style"].lower() == kw["style"].lower()]
        return {"items": items, "total": len(items), "page": kw.get("page", 1), "page_size": kw.get("page_size", 20),
                "pages": 1, "sort": kw.get("sort"), "source": "elasticsearch", "degraded": False, "partial": False}

    def health(self):
        self._check(); return {"status": "green"}
