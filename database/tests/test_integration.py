"""Інтеграційні тести на ЖИВОМУ кластері (без RUN_INTEGRATION пропускаються).
PowerShell:  $env:RUN_INTEGRATION="1"; python -m pytest -m integration -v
Потрібно: docker compose --profile full|lite up -d --build  і  python -m scripts.cluster init.
Тестові документи мають id з префіксом itest- і видаляються після тестів; ES — окремий тимчасовий індекс."""
import os
import threading
import uuid

import pytest

from artdb import ArtCatalog, Settings
from artdb import mongo_store as ms
from artdb.search import ArtSearch, make_client as make_es

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not os.getenv("RUN_INTEGRATION"), reason="потрібен запущений кластер")]
RUN = uuid.uuid4().hex[:6]


def doc(i, **kw):
    d = {"id": f"itest-{RUN}-{i}", "title": f"Тестовий твір {i}", "year": 1800 + i % 200, "style": "Бароко",
         "material": "Олія", "country": "Нідерланди", "description": "Пейзажі з каналами та вітряками.",
         "artist_id": "a004", "artist_name": "Рембрандт", "museum_id": "m003", "museum_name": "Рейксмузеум",
         "created_at": "2026-12-18T10:00:00+00:00"}
    d.update(kw)
    return d


@pytest.fixture(scope="module")
def cat():
    s = Settings()
    c = ArtCatalog.from_settings(s)
    c.es = ArtSearch(make_es(s.es_url, 10), f"artworks_itest_{RUN}", s.es_analyzer)
    c.setup()
    c.cache.reset_stats()
    yield c
    c.db.artworks.delete_many({"_id": {"$regex": f"^itest-{RUN}-"}})
    c.es.drop_index()


def test_three_shards_registered(cat):
    assert sorted(s["_id"] for s in cat.db.client.config.shards.find()) == ["sh1", "sh2", "sh3"]


def test_artworks_sharded_by_hashed_id(cat):
    c = cat.db.client.config.collections.find_one({"_id": f"{cat.db.name}.artworks"})
    assert c and c["key"] == {"_id": "hashed"}


def test_bulk_write_spreads_over_all_shards_without_loss(cat):
    docs = [doc(i) for i in range(3000)]
    r = cat.save_and_index(docs)
    assert r["ok"] == 3000 and r["errors"] == 0 and r["indexed"] == 3000
    assert cat.db.artworks.count_documents({"_id": {"$regex": f"^itest-{RUN}-"}}) == 3000
    per = {s["shard"]: s["count"] for s in ms.shard_distribution(cat.db)["shards"]}
    assert len(per) == 3 and all(c and c > 0 for c in per.values()), per


def test_same_id_twice_does_not_duplicate(cat):
    cat.save_artworks([doc(5000), doc(5001)])
    r = cat.save_artworks([doc(5000, title="Перезаписано"), doc(5001)])
    assert r["upserted"] == 0 and r["ok"] == 2
    assert cat.db.artworks.count_documents({"_id": {"$in": [doc(5000)["id"], doc(5001)["id"]]}}) == 2
    assert cat.get_artwork(doc(5000)["id"])["title"] == "Перезаписано"


def test_concurrent_writers(cat):
    errors = []

    def work(k):
        try:
            for j in range(10):
                cat.save_artworks([doc(6000 + (k * 37 + j * 11 + x) % 400) for x in range(50)])
        except Exception as e:
            errors.append(e)
    ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    n = cat.db.artworks.count_documents({"_id": {"$in": [doc(6000 + i)["id"] for i in range(400)]}})
    assert n == 400


def test_search_positive_marker_morphology_and_negative(cat):
    marker = f"маркер{RUN}"
    cat.save_and_index([doc(7000, title=f"Унікальний {marker}", description="Зимові пейзажі на полотні.")])
    cat.es.es.indices.refresh(index=cat.es.index)
    found = cat.search(marker)
    assert found["total"] == 1 and found["items"][0]["id"] == doc(7000)["id"] and not found["degraded"]
    assert "<mark>" in found["items"][0]["title_html"]
    morph = cat.search(f"{marker} пейзаж")                     # у тексті «пейзажі» — інша словоформа
    assert morph["total"] == 1 and any("<mark>" in s for s in morph["items"][0]["snippets"])
    empty = cat.search(f"неіснуючиймаркер{uuid.uuid4().hex}")
    assert empty["total"] == 0 and empty["items"] == [] and empty["pages"] == 0


def test_filters_change_total_and_pages(cat):
    cat.save_and_index([doc(8000 + i, style="Модерн" if i % 3 == 0 else "Бароко", year=1900 + i) for i in range(30)])
    cat.es.es.indices.refresh(index=cat.es.index)
    cat.invalidate_cache()
    a = cat.search("", style="модерн", year_from=1900, year_to=1929, page_size=4)
    b = cat.search("", style="модерн", year_from=1915, year_to=1929, page_size=4)
    assert a["total"] == 10 and a["pages"] == 3 and b["total"] == 5 and b["pages"] == 2
    years = [i["year"] for i in cat.search("", style="модерн", year_from=1900, sort="-year", page_size=10)["items"]]
    assert years == sorted(years, reverse=True)
    m = cat.list_artworks(style="МОДЕРН", year_from=1900, year_to=1929, page_size=4)
    assert m["total"] == 10 and m["source"] == "mongo"


def test_update_and_delete_reach_es_and_cache(cat):
    cat.save_and_index([doc(9000, style="Рококо")])
    cat.es.es.indices.refresh(index=cat.es.index)
    assert cat.search("", style="Рококо")["total"] == 1
    cat.update_artwork(doc(9000)["id"], {"style": "Класицизм"})
    assert cat.search("", style="Рококо")["total"] == 0 and cat.search("", style="Класицизм")["total"] == 1
    cat.delete_artwork(doc(9000)["id"])
    assert cat.search("", style="Класицизм")["total"] == 0 and cat.get_artwork(doc(9000)["id"]) is None


def test_aggregation_runs_on_all_shards(cat):
    rows = cat.aggregate_by("style")
    assert sum(r["count"] for r in rows) >= 3000
    ex = ms.explain_aggregation(cat.db, "style")
    assert ex["shards"] == ["sh1", "sh2", "sh3"] and "$group" in ex["shards_part"]


def test_metrics(cat):
    h = cat.health()
    assert h["status"] == "ok", h
    rs = cat.cluster_stats()["replicas"]
    assert {"sh1", "sh2", "sh3"} <= set(rs) and all(rs[n]["has_primary"] for n in ("sh1", "sh2", "sh3")), rs
    st = cat.cache_stats()
    assert st["available"] and st["hits"] + st["misses"] > 0
