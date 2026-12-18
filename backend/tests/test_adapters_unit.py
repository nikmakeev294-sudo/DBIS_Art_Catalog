"""Перевірки адаптерів БЕЗ реальних сервісів (чисті функції та заглушки)."""
import pytest

from app.adapters.elastic.search_repo import build_search_body, parse_hits
from app.adapters.mongo.repos import build_query, from_doc, sort_spec, to_doc
from app.adapters.redis_cache.cache import RedisCache
from app.application.query_normalizer import cache_key, normalize_query
from app.domain.filters import Filters, InvalidQuery
from app.adapters.generator.factory import make_artwork


def test_mongo_query_sort_and_document_mapping():
    f = Filters.make("імпресіонізм", None, " франція ", 1870, 1900)
    assert build_query(f) == {"style_lc": "імпресіонізм", "country_lc": "франція", "year": {"$gte": 1870, "$lte": 1900}}
    assert build_query(Filters()) == {}
    assert sort_spec("-title")[0] == ("title", -1) and sort_spec("year")[1] == ("_id", 1)
    a = make_artwork(1)
    d = to_doc(a)
    assert d["_id"] == a.id and "id" not in d
    assert d["style_lc"] == a.style.lower()
    assert from_doc(d) == a


def test_year_range_validation():
    with pytest.raises(InvalidQuery):
        Filters.make(year_from=2000, year_to=1900)


def test_elasticsearch_body():
    body = build_search_body("мазок", 3, 20, Filters.make(style="бароко", year_from=1600), "-title")
    assert body["from"] == 40 and body["size"] == 20 and body["sort"] == [{"title.raw": "desc"}, {"id": "desc"}]
    flt = body["query"]["bool"]["filter"]
    assert {"term": {"style": "бароко"}} in flt and {"range": {"year": {"gte": 1600}}} in flt
    assert build_search_body("мазок", 1, 20)["sort"][0] == {"_score": "desc"}
    assert body["track_total_hits"] is True


def test_elasticsearch_response_parsing():
    a = make_artwork(1).model_dump(mode="json")
    aid = a["id"]  # схема Артема включає id в _source
    resp = {"hits": {"total": {"value": 1}, "hits": [
        {"_id": aid, "_source": a, "highlight": {"description": ["<mark>мазок</mark>"]}}]}}
    items, total = parse_hits(resp)
    assert total == 1 and items[0]["id"] == aid and items[0]["snippets"] == ["<mark>мазок</mark>"]
    assert items[0]["title_html"] == a["title"]


def test_query_normalization_for_cache_keys():
    assert normalize_query("Імпресіонізм Моне") == normalize_query("моне  ІМПРЕСІОНІЗМ!")
    assert cache_key("search", "зелена енергетика") == cache_key("search", "енергетика зелена")
    assert cache_key("search", "а б", page=1) != cache_key("search", "а б", page=2)


async def test_redis_cache_hit_miss_and_json_roundtrip():
    fakeredis = pytest.importorskip("fakeredis")
    cache = RedisCache(client=fakeredis.FakeAsyncRedis(decode_responses=True))
    assert await cache.get("k") is None
    await cache.set("k", {"items": [1, 2], "текст": "так"}, 60)
    assert await cache.get("k") == {"items": [1, 2], "текст": "так"}
    assert cache.stats() == {"hits": 1, "misses": 1, "available": True}


async def test_redis_failure_is_fail_open_and_recovers():
    import redis.exceptions as rexc

    class DeadRedis:
        async def get(self, *a, **k): raise rexc.ConnectionError("down")
        async def set(self, *a, **k): raise rexc.ConnectionError("down")
        async def ping(self): raise rexc.ConnectionError("down")

    cache = RedisCache(client=DeadRedis(), cooldown=0.05)
    assert await cache.get("k") is None             # не виняток
    await cache.set("k", {"a": 1}, 10)              # не виняток
    assert cache.stats()["available"] is False and await cache.ping() is False
    import asyncio
    await asyncio.sleep(0.06)
    assert cache.stats()["available"] is True       # після cooldown знову пробуємо
