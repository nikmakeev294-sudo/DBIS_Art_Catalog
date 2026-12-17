import pytest

from bookdb.search import BookSearch, MAX_PAGE_SIZE, build_search_body


def test_text_query_has_boosts_and_highlight():
    b = build_search_body("війна")
    mm = b["query"]["bool"]["must"][0]["multi_match"]
    assert mm["fields"] == ["title^3", "authors^2", "synopsis"] and mm["fuzziness"] == "AUTO"
    assert b["highlight"]["pre_tags"] == ["<mark>"]
    assert b["highlight"]["fields"]["synopsis"]["number_of_fragments"] == 2


def test_empty_query_is_match_all_without_highlight():
    b = build_search_body("   ")
    assert b["query"]["bool"]["must"] == [{"match_all": {}}] and "highlight" not in b


def test_filters():
    b = build_search_body("x", genres=["роман"], year_from=1990, year_to=2000)
    assert {"terms": {"genres": ["роман"]}} in b["query"]["bool"]["filter"]
    assert {"range": {"year": {"gte": 1990, "lte": 2000}}} in b["query"]["bool"]["filter"]


def test_pagination_and_limits():
    assert build_search_body("x", page=3, size=10)["from"] == 20
    assert build_search_body("x", page=0, size=0)["from"] == 0 and build_search_body("x", page=0, size=0)["size"] == 1
    assert build_search_body("x", size=10_000)["size"] == MAX_PAGE_SIZE


class FakeIndices:
    def exists(self, index): return False


class FakeES:
    """Заглушка клієнта ES 8: перевіряє, що BookSearch розбирає відповідь і передає параметри."""
    def __init__(self, resp): self.resp, self.calls, self.indices = resp, [], FakeIndices()

    def search(self, **kw):
        self.calls.append(kw); return self.resp


def test_search_parses_hits_and_highlights():
    resp = {"took": 4, "hits": {"total": {"value": 1}, "hits": [
        {"_id": "42", "_score": 3.1, "_source": {"title": "Війна і мир", "authors": ["Толстой"], "genres": ["роман"], "year": 1869},
         "highlight": {"synopsis": ["про <mark>війну</mark>"], "title": ["<mark>Війна</mark> і мир"]}}]}}
    es = FakeES(resp)
    out = BookSearch(es, "books").search("війну", page=2, size=5)
    assert es.calls[0]["from_"] == 5 and es.calls[0]["size"] == 5 and es.calls[0]["index"] == "books"
    assert out["total"] == 1 and out["took_ms"] == 4
    assert out["hits"][0]["snippets"] == ["про <mark>війну</mark>"]
    assert out["hits"][0]["title_html"].startswith("<mark>")


def test_search_without_highlight_falls_back_to_plain_title():
    resp = {"hits": {"total": {"value": 1}, "hits": [{"_id": "1", "_score": 1.0, "_source": {"title": "Т"}}]}}
    out = BookSearch(FakeES(resp)).search("")
    assert out["hits"][0]["title_html"] == "Т" and out["hits"][0]["snippets"] == []


def test_genres_are_canonicalised_in_query():
    b = build_search_body("x", genres=["Роман", "роман"])
    assert {"terms": {"genres": ["роман"]}} in b["query"]["bool"]["filter"]


def test_highlight_uses_html_encoder():
    assert build_search_body("x")["highlight"]["encoder"] == "html"


def test_deep_pagination_rejected():
    build_search_body("x", page=100, size=100)                 # from=9900, size=100 → рівно 10000: можна
    with pytest.raises(ValueError):
        build_search_body("x", page=101, size=100)


def test_fallback_title_is_html_escaped():
    resp = {"hits": {"total": {"value": 1}, "hits": [{"_id": "1", "_score": 1.0,
            "_source": {"title": "<script>alert(1)</script> & co"}}]}}
    out = BookSearch(FakeES(resp)).search("")
    assert out["hits"][0]["title_html"] == "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"


def test_not_found_index_returns_full_shape():
    from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
    from elasticsearch import NotFoundError

    class Missing(FakeES):
        def search(self, **kw):
            meta = ApiResponseMeta(404, "1.1", HttpHeaders(), 0.0, NodeConfig("http", "x", 9200))
            raise NotFoundError("no index", meta, {})
    out = BookSearch(Missing({})).search("x", page=2, size=5)
    assert out == {"total": 0, "page": 2, "size": 5, "took_ms": 0, "hits": []}
