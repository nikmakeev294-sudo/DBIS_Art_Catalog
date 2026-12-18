"""Фасад ArtCatalog: запасні шляхи при відмові компонентів, кеш, актуальність ES і кешу після update/delete.
MongoDB — mongomock, Elasticsearch — FakeSearch (можна «вимкнути»), Redis — справжній redis-server."""
import time

import pytest
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError

from artdb import ArtCatalog, ServiceUnavailable, Settings
from artdb.cache import QueryCache, make_client
from conftest import FakeSearch, art


@pytest.fixture
def cat(mdb, rclient, monkeypatch, tmp_path):
    monkeypatch.setenv("ARTDB_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("BREAKER_COOLDOWN_S", "0.2")
    c = ArtCatalog(mdb, FakeSearch(), QueryCache(rclient, ttl=60, cooldown=0.2), Settings())
    c.save_and_index([art(1, "Бароко", 1650, title="Нічна варта"),
                      art(2, "Імпресіонізм", 1872, title="Враження"),
                      art(3, "Імпресіонізм", 1899, title="Бухта", material="Пастель")])
    return c


def mongo_down(monkeypatch, cat):
    """Імітація недоступного MongoDB для читань (усі колекції кидають ServerSelectionTimeoutError)."""
    def boom(*a, **k):
        raise ServerSelectionTimeoutError("mongos unreachable")
    for name in ("find", "find_one", "count_documents", "estimated_document_count", "aggregate"):
        monkeypatch.setattr(cat.db.artworks.__class__, name, boom)


def test_save_and_index_writes_both_stores(cat):
    assert cat.count() == 3 and len(cat.es.docs) == 3
    assert cat.get_artwork("id0002")["title"] == "Враження"


def test_search_uses_es_and_is_cached(cat):
    r1 = cat.search("враження")
    r2 = cat.search("ВРАЖЕННЯ!")                       # інший запис, той самий нормалізований ключ
    assert r1["source"] == "elasticsearch" and r1 == r2 and len(cat.es.calls) == 1
    st = cat.cache_stats()
    assert st["hits"] == 1 and st["misses"] == 1


def test_cache_key_includes_filters_sort_and_page(cat):
    cat.search("", style="Імпресіонізм")
    cat.search("", style="Бароко")
    cat.search("", style="Бароко", sort="-year")
    cat.search("", style="Бароко", sort="-year", page=2)
    cat.search("", style="Бароко", sort="-year", page=2, page_size=5)
    assert len(cat.es.calls) == 5


def test_invalid_params_rejected_before_any_io(cat):
    with pytest.raises(ValueError):
        cat.search("x", sort="price")
    with pytest.raises(ValueError):
        cat.list_artworks(page=1000, page_size=100)
    assert cat.es.calls == []


def test_es_down_search_falls_back_to_mongo_and_is_not_cached(cat, monkeypatch):
    cat.es.down = True
    from artdb import mongo_store as ms
    calls = []
    monkeypatch.setattr(ms, "text_search", lambda db, q, **kw: calls.append(q) or ms.list_artworks(
        db, **{k: v for k, v in kw.items() if k != "sort"}))
    r = cat.search("бухта")
    assert r["degraded"] is True and r["source"] == "mongo"
    cat.search("бухта")
    assert len(calls) == 2                             # деградована відповідь не кешується
    assert cat.health()["breakers"]["elasticsearch"]["state"] == "open"
    assert cat.counters["fallback_mongo_search"] == 2


def test_es_breaker_skips_es_quickly_then_recovers(cat, monkeypatch):
    from artdb import mongo_store as ms
    monkeypatch.setattr(ms, "text_search", lambda db, q, **kw: ms.list_artworks(db, sort=kw.get("sort")))
    cat.es.down = True
    cat.list_artworks()                                # не чіпає ES
    cat.search("бухта", sort="year")                   # ES впав → breaker відкрито
    cat.es.down = False
    n = len(cat.es.calls)
    cat.search("нічна", sort="year")                   # breaker ще відкритий → одразу MongoDB
    assert len(cat.es.calls) == n
    time.sleep(0.25)
    assert cat.search("варта", sort="year")["source"] == "elasticsearch"


def test_mongo_down_list_falls_back_to_es(cat, monkeypatch):
    mongo_down(monkeypatch, cat)
    r = cat.list_artworks(style="Імпресіонізм")
    assert r["source"] == "elasticsearch" and r["degraded"] is True and r["total"] == 2
    assert cat.get_artwork("id0001")["title"] == "Нічна варта"        # картка — з ES
    assert cat.count() == 3


def test_everything_down_raises_service_unavailable_fast(cat, monkeypatch):
    mongo_down(monkeypatch, cat)
    cat.es.down = True
    t0 = time.time()
    with pytest.raises(ServiceUnavailable):
        cat.search("бухта")
    with pytest.raises(ServiceUnavailable):
        cat.get_artist("a001")
    assert time.time() - t0 < 1


def test_partial_results_when_whole_shard_unavailable(cat, monkeypatch):
    """Звичайний запит падає (немає шарди), ES теж лежить → MongoDB з allow_partial_results."""
    cat.es.down = True
    orig = cat.db.artworks.__class__.find

    def find(self, *a, allow_partial_results=False, **k):
        if not allow_partial_results:
            raise PyMongoError("Could not find host matching read preference for shard sh2")
        return orig(self, *a, **k)
    monkeypatch.setattr(cat.db.artworks.__class__, "find", find)
    r = cat.list_artworks()
    assert r["partial"] is True and r["degraded"] is True and r["total"] is None and len(r["items"]) == 3


def test_update_refreshes_es_and_invalidates_cache(cat):
    before = cat.search("", style="Бароко")
    assert before["total"] == 1
    cat.update_artwork("id0002", {"style": "Бароко"})
    assert cat.es.docs["id0002"]["style"] == "Бароко"
    after = cat.search("", style="Бароко")
    assert after["total"] == 2                          # кеш знецінено, відповідь свіжа
    assert cat.update_artwork("missing", {"title": "x"}) is None


def test_delete_removes_from_mongo_es_and_cache(cat):
    assert cat.list_artworks()["total"] == 3
    assert cat.delete_artwork("id0003") is True
    assert cat.get_artwork("id0003") is None and "id0003" not in cat.es.docs
    assert cat.list_artworks()["total"] == 2


def test_writes_continue_when_es_down_and_resync_catches_up(cat):
    cat.es.down = True
    r = cat.save_and_index([art(10), art(11)])
    assert r["ok"] == 2 and r["indexed"] == 0 and r["es_available"] is False
    cat.update_artwork("id0001", {"title": "Нова назва"})
    cat.delete_artwork("id0002")
    pend = cat.health()["search_index_pending"]
    assert pend["ids"] == 2 and pend["since"]
    assert cat.resync_if_needed() is None              # ES ще лежить / breaker відкритий
    cat.es.down = False
    time.sleep(0.25)
    res = cat.resync_if_needed()
    assert res["indexed"] >= 3 and res["deleted"] == 1
    assert {"id0010", "id0011"} <= set(cat.es.docs) and "id0002" not in cat.es.docs
    assert cat.es.docs["id0001"]["title"] == "Нова назва"
    assert cat.health()["search_index_pending"] == {"ids": 0, "since": None}


def test_redis_down_requests_still_served_quickly(mdb, monkeypatch, tmp_path):
    monkeypatch.setenv("ARTDB_ENV_FILE", str(tmp_path / "none.env"))
    c = ArtCatalog(mdb, FakeSearch(), QueryCache(make_client("redis://127.0.0.1:1/0")), Settings())
    c.save_and_index([art(1)])
    t0 = time.time()
    for _ in range(5):
        assert c.search("твір")["total"] == 1
    assert time.time() - t0 < 2
    h = c.health()
    assert h["components"]["redis"]["available"] is False and h["status"] == "degraded"
    assert c.cache_stats()["available"] is False


def test_artists_museums_recommend_and_aggregate(cat):
    cat.upsert_artists([{"id": "a001", "name": "Х", "country": "У", "style": "Бароко", "birth_year": 1600,
                         "death_year": None, "biography": ""}])
    cat.upsert_museums([{"id": "m001", "name": "М", "city": "К", "country": "У"}])
    assert cat.get_artist("a001")["death_year"] is None and cat.get_museum("m001")["name"] == "М"
    assert cat.artworks_by_artist("a001")["total"] == 3 and cat.artworks_by_museum("m001")["total"] == 3
    assert [r["id"] for r in cat.recommend("id0002")][0] == "id0003"
    assert {r["key"]: r["count"] for r in cat.aggregate_by("style")} == {"Імпресіонізм": 2, "Бароко": 1}


def test_health_reports_components(cat):
    h = cat.health()
    assert h["status"] == "ok"
    assert set(h["components"]) == {"mongodb", "elasticsearch", "redis"}
    assert all(v["available"] for v in h["components"].values())
    assert set(h["breakers"]) == {"mongodb-read", "elasticsearch", "redis"}


def test_all_real_clients_pointing_at_dead_ports_fail_fast(monkeypatch, tmp_path):
    """Справжні pymongo / elasticsearch / redis-клієнти, але на порт, де нічого немає:
    кожна операція має завершитися помилкою за обмежений час, а не висіти."""
    monkeypatch.setenv("ARTDB_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("MONGO_URI", "mongodb://127.0.0.1:1/")
    monkeypatch.setenv("ES_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("MONGO_READ_TIMEOUT_S", "1")
    c = ArtCatalog.from_settings(Settings())
    t0 = time.time()
    with pytest.raises(ServiceUnavailable):
        c.get_artwork("x")
    first = time.time() - t0
    with pytest.raises(ServiceUnavailable):
        c.search("пейзаж")                             # breaker'и вже відкриті → майже миттєво
    h = c.health()
    total = time.time() - t0
    assert h["status"] == "down" and not any(v["available"] for v in h["components"].values())
    assert first < 4 and total < 8, (first, total)
