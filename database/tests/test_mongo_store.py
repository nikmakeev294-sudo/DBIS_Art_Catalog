"""Логіка репозиторію MongoDB на mongomock (без кластера). Шардований кластер — tests/test_integration.py."""
import threading

import pytest
from pymongo.errors import BulkWriteError

from artdb import mongo_store as ms
from conftest import art


def test_indexes_created(mdb):
    names = set(mdb.artworks.index_information())
    assert {"style_year", "year_id", "title_id", "artist_title", "museum_title", "created_at"} <= names


def test_id_is_the_same_string_as_backend_id(mdb):
    ms.save_artworks(mdb, [art(1)])
    raw = mdb.artworks.find_one({"_id": "id0001"})
    assert raw is not None and "id" not in raw                    # _id = id бекенду, без дубля поля
    api = ms.get_artwork(mdb, "id0001")
    assert api["id"] == "id0001" and "_id" not in api and "style_lc" not in api
    assert set(api) == {"id", *ms.ARTWORK_FIELDS}                  # рівно поля моделі Artwork
    assert api["created_at"].startswith("2026-12-17T10:00:00") and api["created_at"].endswith("+00:00")


def test_accepts_pydantic_like_objects(mdb):
    class Model:
        def __init__(self, d): self.d = d
        def model_dump(self): return dict(self.d)
    r = ms.save_artworks(mdb, [Model(art(7))])
    assert r["ok"] == 1 and ms.get_artwork(mdb, "id0007")["title"] == "Твір 0007"


def test_repeated_write_of_same_id_is_idempotent_and_overwrites(mdb):
    first = ms.save_artworks(mdb, [art(1), art(2)])
    assert first["ok"] == 2 and first["upserted"] == 2
    again = ms.save_artworks(mdb, [art(1, title="Нова назва"), art(2)])
    assert again["ok"] == 2 and again["upserted"] == 0
    assert mdb.artworks.count_documents({}) == 2
    assert ms.get_artwork(mdb, "id0001")["title"] == "Нова назва"


def test_duplicates_inside_one_batch_collapse(mdb):
    r = ms.save_artworks(mdb, [art(1, title="a"), art(1, title="b")])
    assert r["received"] == 1 and mdb.artworks.count_documents({}) == 1
    assert ms.get_artwork(mdb, "id0001")["title"] == "b"


def test_empty_batch(mdb):
    r = ms.save_artworks(mdb, [])
    assert r["ok"] == 0 and r["errors"] == 0 and r["ok_ids"] == []


def test_missing_id_rejected(mdb):
    with pytest.raises(ValueError):
        ms.save_artworks(mdb, [{"title": "без id"}])


def test_concurrent_writers_no_duplicates_no_loss(mdb):
    """8 потоків одночасно пишуть перехресні діапазони id (кожен id — 4 рази)."""
    errors = []

    def work(k):
        try:
            for start in range(0, 200, 50):
                ms.save_artworks(mdb, [art(i, title=f"w{k}") for i in range(start + k % 4, start + 50, 4)] +
                                 [art(i) for i in range(start, start + 50) if i % 4 == k % 4])
        except Exception as e:        # pragma: no cover
            errors.append(e)
    ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    ids = [d["_id"] for d in mdb.artworks.find({}, {"_id": 1})]
    assert len(ids) == len(set(ids)) == 200


def test_partial_bulk_failure_reports_ok_and_failed_ids(mdb, monkeypatch):
    details = {"writeErrors": [{"index": 1, "code": 133, "errmsg": "shard sh2 not available"}],
               "writeConcernErrors": [], "nInserted": 0, "nUpserted": 2, "nMatched": 0, "nModified": 0,
               "nRemoved": 0, "upserted": []}

    def boom(*a, **k):
        raise BulkWriteError(details)
    monkeypatch.setattr(mdb.artworks.__class__, "bulk_write", boom)
    r = ms.save_artworks(mdb, [art(1), art(2), art(3)])
    assert r["ok_ids"] == ["id0001", "id0003"] and r["failed_ids"] == ["id0002"] and r["errors"] == 1


def test_write_concern_errors_are_reported(mdb, monkeypatch):
    details = {"writeErrors": [], "writeConcernErrors": [{"code": 64, "errmsg": "waiting for replication timed out"}],
               "nInserted": 0, "nUpserted": 2, "nMatched": 0, "nModified": 0, "nRemoved": 0, "upserted": []}

    def boom(*a, **k):
        raise BulkWriteError(details)
    monkeypatch.setattr(mdb.artworks.__class__, "bulk_write", boom)
    r = ms.save_artworks(mdb, [art(1), art(2)])
    assert r["errors"] == 1 and r["write_concern_errors"] == 1 and r["ok"] == 2


def test_update_and_delete(mdb):
    ms.save_artworks(mdb, [art(1, style="Бароко")])
    doc = ms.update_artwork(mdb, "id0001", {"style": "Імпресіонізм", "year": "1901"})
    assert doc["style"] == "Імпресіонізм" and doc["year"] == 1901
    assert mdb.artworks.find_one({"_id": "id0001"})["style_lc"] == "імпресіонізм"     # фільтр бачить нове значення
    assert ms.update_artwork(mdb, "nope", {"title": "x"}) is None
    with pytest.raises(ValueError):
        ms.update_artwork(mdb, "id0001", {"_id": "hack"})
    assert ms.delete_artwork(mdb, "id0001") is True and ms.delete_artwork(mdb, "id0001") is False
    assert ms.get_artwork(mdb, "id0001") is None


def test_count(mdb):
    ms.save_artworks(mdb, [art(i) for i in range(5)])
    assert ms.count(mdb) == ms.count(mdb, exact=True) == 5


@pytest.fixture
def catalog_data(mdb):
    data = [art(1, "Бароко", 1650, material="Олія", country="Нідерланди", title="Нічна варта"),
            art(2, "Бароко", 1660, material="Олія", country="Нідерланди", title="Єврейська наречена"),
            art(3, "Імпресіонізм", 1872, material="Олія", country="Франція", title="Враження"),
            art(4, "Імпресіонізм", 1899, material="Пастель", country="Франція", title="Арка"),
            art(5, "Імпресіонізм", 1899, material="Олія", country="Франція", title="Бухта"),
            art(6, "Модерн", 1907, material="Олія", country="Австрія", title="Поцілунок")]
    ms.save_artworks(mdb, data)
    return mdb


def test_filters_change_results_and_pages(catalog_data):
    allr = ms.list_artworks(catalog_data, page_size=2)
    assert allr["total"] == 6 and allr["pages"] == 3
    imp = ms.list_artworks(catalog_data, style="ІМПРЕСІОНІЗМ", page_size=2)           # без урахування регістру
    assert imp["total"] == 3 and imp["pages"] == 2 and {i["style"] for i in imp["items"]} == {"Імпресіонізм"}
    oil = ms.list_artworks(catalog_data, style="імпресіонізм", material="олія", year_from=1890, page_size=2)
    assert [i["id"] for i in oil["items"]] == ["id0005"] and oil["total"] == 1 and oil["pages"] == 1
    assert ms.list_artworks(catalog_data, country="Франція", year_to=1880)["total"] == 1
    assert ms.list_artworks(catalog_data, style="Кубізм")["total"] == 0


def test_sorting_is_stable_with_id_tiebreaker(catalog_data):
    ids = lambda **kw: [i["id"] for i in ms.list_artworks(catalog_data, **kw)["items"]]
    assert ids(sort="year") == ["id0001", "id0002", "id0003", "id0004", "id0005", "id0006"]
    assert ids(sort="-year") == ["id0006", "id0005", "id0004", "id0003", "id0002", "id0001"]   # рівні роки: id спадає
    titles = [i["title"] for i in ms.list_artworks(catalog_data, sort="title")["items"]]
    assert titles == sorted(titles)
    pages = [ids(sort="year", page=p, page_size=4) for p in (1, 2)]
    assert pages[0] + pages[1] == ids(sort="year") and not set(pages[0]) & set(pages[1])


def test_allow_partial_flag(catalog_data):
    r = ms.list_artworks(catalog_data, allow_partial=True)
    assert r["partial"] is True and r["total"] is None and r["pages"] is None and len(r["items"]) == 6


def test_text_query_builder_uses_word_forms_and_lemmas():
    q, terms = ms.build_text_query("Пейзажі Моне та портрети", style="Бароко", year_from=1600)
    assert {"пейзажі", "пейзаж", "моне", "портрети", "портрет"} <= set(terms) and "та" not in terms
    assert q["$text"]["$search"] == " ".join(terms) and q["style_lc"] == "бароко" and q["year"] == {"$gte": 1600}
    assert "$text" not in ms.build_text_query("  ")[0]


def test_text_search_without_words_is_a_filtered_list(catalog_data):
    r = ms.text_search(catalog_data, "", style="Модерн")
    assert r["total"] == 1 and r["items"][0]["title"] == "Поцілунок"


def test_refs_and_artist_museum_pages(catalog_data):
    assert ms.upsert_artists(catalog_data, [{"id": "a001", "name": "Рембрандт", "country": "Нідерланди",
                                             "style": "Бароко", "birth_year": 1606, "death_year": 1669,
                                             "biography": "..."}]) == 1
    assert ms.upsert_museums(catalog_data, [{"id": "m001", "name": "Рейксмузеум", "city": "Амстердам",
                                             "country": "Нідерланди"}]) == 1
    a = ms.get_artist(catalog_data, "a001")
    assert a == {"id": "a001", "name": "Рембрандт", "country": "Нідерланди", "style": "Бароко", "birth_year": 1606,
                 "death_year": 1669, "biography": "..."}
    assert ms.get_museum(catalog_data, "m001")["city"] == "Амстердам" and ms.get_museum(catalog_data, "x") is None
    assert [m["id"] for m in ms.list_museums(catalog_data)] == ["m001"]
    ms.save_artworks(catalog_data, [art(9, artist="a777", title="Б"), art(8, artist="a777", title="А")])
    page = ms.artworks_by_artist(catalog_data, "a777")
    assert [i["title"] for i in page["items"]] == ["А", "Б"] and page["total"] == 2
    assert ms.artworks_by_museum(catalog_data, "m001")["total"] == 8


def test_recommend_prefers_same_artist_then_style_then_close_year(mdb):
    ms.save_artworks(mdb, [
        art(1, "Бароко", 1650, artist="a1"),
        art(2, "Бароко", 1700, artist="a1"),      # той самий художник і стиль → 3
        art(3, "Модерн", 1900, artist="a1"),      # той самий художник → 2
        art(4, "Бароко", 1651, artist="a2"),      # той самий стиль, рік ближчий → 1
        art(5, "Бароко", 1600, artist="a3"),      # той самий стиль, рік далі → 1
        art(6, "Кубізм", 1910, artist="a9"),      # нічого спільного
    ])
    assert [r["id"] for r in ms.recommend(mdb, "id0001", limit=10)] == ["id0002", "id0003", "id0004", "id0005"]
    assert ms.recommend(mdb, "unknown") == []


def test_aggregate_by_groups_and_counts(catalog_data):
    rows = ms.aggregate_by(catalog_data, "style")
    assert rows[0] == {"key": "Імпресіонізм", "count": 3, "year_min": 1872, "year_max": 1899}
    assert sum(r["count"] for r in rows) == 6
    assert {r["key"]: r["count"] for r in ms.aggregate_by(catalog_data, "decade")}[1890] == 2
    assert ms.aggregate_by(catalog_data, "country", country="франція")[0]["count"] == 3
    with pytest.raises(ValueError):
        ms.aggregation_pipeline("price")


def test_parse_collstats_and_conn_pool():
    shards = ms.parse_collstats([{"shard": "sh1", "count": 10, "storageStats": {"size": 100}},
                                 {"shard": "sh3", "count": 7, "storageStats": {"size": 70}}],
                                {"sh1": "sh1/a:1", "sh2": "sh2/b:1", "sh3": "sh3/c:1"})
    assert shards == [{"shard": "sh1", "count": 10, "size_bytes": 100, "host": "sh1/a:1"},
                      {"shard": "sh2", "count": None, "size_bytes": None, "host": "sh2/b:1"},
                      {"shard": "sh3", "count": 7, "size_bytes": 70, "host": "sh3/c:1"}]
    rs = ms.parse_conn_pool({"sh1": {"hosts": [
        {"addr": "srvA-sh1:27018", "ok": True, "ismaster": True, "secondary": False, "pingTimeMillis": 1},
        {"addr": "srvB-sh1:27018", "ok": False, "ismaster": False, "secondary": False},
        {"addr": "srvC-sh1:27018", "ok": True, "ismaster": False, "secondary": True, "pingTimeMillis": 2}]}})
    assert [m["state"] for m in rs["sh1"]["members"]] == ["PRIMARY", "UNREACHABLE", "SECONDARY"]
    assert rs["sh1"]["has_primary"] and rs["sh1"]["available"] == 2 and rs["sh1"]["total"] == 3


def test_shard_distribution_on_unsharded_mock(mdb):
    d = ms.shard_distribution(mdb)                  # mongomock: немає config.* і $collStats → не падає
    assert d["sharded"] is False and d["namespace"] == "art_catalog.artworks"
