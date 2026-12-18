import json

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import NotFoundError

from artdb.normalize import MAX_PAGE_SIZE, normalize_query
from artdb.search import MAPPING_PATH, ArtSearch, build_search_body, to_es
from conftest import art


def test_query_is_normalized_and_spans_all_text_fields():
    b = build_search_body("Пейзажі МОНЕ")
    mm = b["query"]["bool"]["must"][0]["multi_match"]
    assert mm["query"] == normalize_query("моне пейзаж") == "моне пейзаж"       # той самий текст, що в ключі кешу
    assert mm["fields"] == ["title^3", "artist_name^2", "museum_name^2", "description"]
    assert mm["type"] == "cross_fields" and mm["operator"] == "and"
    assert b["track_total_hits"] is True


def test_empty_query_is_match_all_sorted_by_year_without_highlight():
    b = build_search_body("   ")
    assert b["query"]["bool"]["must"] == [{"match_all": {}}] and "highlight" not in b
    assert b["sort"] == [{"year": {"order": "asc"}}, {"id": {"order": "asc"}}]


def test_filters_are_case_insensitive_terms_and_year_range():
    f = build_search_body("x", style=" Імпресіонізм ", material="ОЛІЯ", country="Франція",
                          year_from=1870, year_to="1900")["query"]["bool"]["filter"]
    assert {"term": {"style": "імпресіонізм"}} in f and {"term": {"material": "олія"}} in f
    assert {"term": {"country": "франція"}} in f and {"range": {"year": {"gte": 1870, "lte": 1900}}} in f
    assert build_search_body("x", style="", material=None)["query"]["bool"]["filter"] == []


@pytest.mark.parametrize("sort,expected", [
    (None, [{"_score": {"order": "desc"}}, {"id": {"order": "asc"}}]),
    ("relevance", [{"_score": {"order": "desc"}}, {"id": {"order": "asc"}}]),
    ("year", [{"year": {"order": "asc"}}, {"id": {"order": "asc"}}]),
    ("-year", [{"year": {"order": "desc"}}, {"id": {"order": "desc"}}]),
    ("title", [{"title.raw": {"order": "asc"}}, {"id": {"order": "asc"}}]),
    ("-title", [{"title.raw": {"order": "desc"}}, {"id": {"order": "desc"}}])])
def test_sorting_always_has_id_tiebreaker(sort, expected):
    assert build_search_body("пейзаж", sort=sort)["sort"] == expected


def test_pagination_from_one_and_limits():
    assert build_search_body("x", page=3, page_size=10)["from"] == 20
    b = build_search_body("x", page=0, page_size=0)
    assert b["from"] == 0 and b["size"] == 1
    assert build_search_body("x", page_size=10_000)["size"] == MAX_PAGE_SIZE
    build_search_body("x", page=100, page_size=100)              # from=9900 + 100 = 10000: можна
    with pytest.raises(ValueError):
        build_search_body("x", page=101, page_size=100)


def test_highlight_is_html_encoded_on_all_text_fields():
    h = build_search_body("x")["highlight"]
    assert h["encoder"] == "html" and h["pre_tags"] == ["<mark>"]
    assert set(h["fields"]) == {"description", "title", "artist_name", "museum_name"}


def test_mapping_fields_match_backend_model_and_analyzer_switch():
    cfg = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    props = cfg["mappings"]["properties"]
    assert set(props) == {"id", "title", "year", "style", "material", "country", "description",
                          "artist_id", "artist_name", "museum_id", "museum_name", "created_at"}
    assert props["style"]["normalizer"] == "lc" and props["title"]["analyzer"] == "ukrainian"
    alt = ArtSearch(None, analyzer="standard").mapping()["mappings"]["properties"]
    assert alt["description"]["analyzer"] == "standard"


def test_to_es_uses_same_id_and_iso_dates():
    from artdb import mongo_store as ms
    doc = ms.to_doc(art(1))                               # документ із Mongo (_id, datetime, *_lc)
    src = to_es(doc)
    assert src["id"] == "id0001" and src["created_at"].startswith("2026-12-17T10:00:00")
    assert "style_lc" not in src and "_id" not in src
    assert to_es(art(2))["id"] == "id0002"               # dict бекенду з id


class FakeIndices:
    def exists(self, index): return False


class FakeES:
    def __init__(self, resp): self.resp, self.calls, self.indices = resp, [], FakeIndices()

    def search(self, **kw):
        self.calls.append(kw); return self.resp


def _hit(i, name, **hl):
    src = dict(art(i, title=name))
    return {"_id": src["id"], "_score": 2.5, "_source": src, **({"highlight": hl} if hl else {})}


def test_search_parses_hits_highlights_and_pages():
    resp = {"took": 4, "hits": {"total": {"value": 23}, "hits": [
        _hit(1, "Враження", title=["<mark>Враження</mark>"], description=["… <mark>пейзаж</mark> …"])]}}
    es = FakeES(resp)
    out = ArtSearch(es, "artworks").search("враження", style="Імпресіонізм", page=2, page_size=5)
    call = es.calls[0]
    assert call["from_"] == 5 and call["size"] == 5 and call["index"] == "artworks" and call["track_total_hits"]
    assert out["total"] == 23 and out["pages"] == 5 and out["page"] == 2 and out["took_ms"] == 4
    it = out["items"][0]
    assert it["id"] == "id0001" and it["title_html"] == "<mark>Враження</mark>" and it["snippets"]
    assert it["artist_name_html"] == "Художник a001" and out["source"] == "elasticsearch" and not out["degraded"]


def test_fallback_html_is_escaped():
    resp = {"hits": {"total": {"value": 1}, "hits": [_hit(1, "<script>alert(1)</script> & co")]}}
    out = ArtSearch(FakeES(resp)).search("")
    assert out["items"][0]["title_html"] == "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"
    assert out["items"][0]["snippets"] == []


def test_missing_index_raises_so_facade_can_fall_back():
    class Missing(FakeES):
        def search(self, **kw):
            meta = ApiResponseMeta(404, "1.1", HttpHeaders(), 0.0, NodeConfig("http", "x", 9200))
            raise NotFoundError("no index", meta, {})
    with pytest.raises(NotFoundError):
        ArtSearch(Missing({})).search("x")
