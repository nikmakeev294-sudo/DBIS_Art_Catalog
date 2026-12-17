"""Інтеграційні тести на ЖИВОМУ кластері. Запуск:  RUN_INTEGRATION=1 pytest -m integration
(потрібні docker compose up, init-cluster.sh і scripts.setup_es). Без RUN_INTEGRATION пропускаються."""
import os
import time
import uuid

import pytest

from bookdb.config import Settings

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not os.getenv("RUN_INTEGRATION"), reason="потрібен запущений кластер")]


@pytest.fixture(scope="module")
def mongo():
    from bookdb import mongo_store as ms
    s = Settings()
    client = ms.connect(s.mongo_uri)
    db = client[s.mongo_db]
    yield db
    db.books.delete_many({"_test": True})


def test_three_shards_registered(mongo):
    assert len(list(mongo.client.config.shards.find())) == 3


def test_books_collection_sharded_by_hashed_id(mongo):
    c = mongo.client.config.collections.find_one({"_id": f"{mongo.name}.books"})
    assert c and c["key"] == {"_id": "hashed"} and not c.get("dropped")


def test_bulk_write_spreads_over_all_shards(mongo):
    from bookdb import mongo_store as ms
    docs = [{"title": f"t{i}", "author_ids": [1], "author_names": ["a"], "genres": ["роман"], "year": 2000 + i % 20,
             "awards": [], "synopsis": "x", "_test": True} for i in range(3000)]
    r = ms.bulk_insert_books(mongo, docs)
    assert r["inserted"] == 3000
    stats = mongo.command("collStats", "books")
    counts = {k: v["count"] for k, v in stats["shards"].items()}
    assert len(counts) == 3 and all(c > 0 for c in counts.values()), counts


def test_es_morphology_and_highlight():
    from elasticsearch import Elasticsearch
    from bookdb.search import BookSearch
    s = Settings()
    es = Elasticsearch(s.es_url)
    idx = "books_test_" + uuid.uuid4().hex[:6]
    bs = BookSearch(es, idx)
    try:
        bs.ensure_index()
        bs.index_books([{"_id": 1, "title": "Війна і мир", "author_names": ["Лев Толстой"], "genres": ["роман"],
                         "year": 1869, "synopsis": "Роман про війну 1812 року та долі людей."},
                        {"_id": 2, "title": "Кобзар", "author_names": ["Тарас Шевченко"], "genres": ["поезія"],
                         "year": 1840, "synopsis": "Збірка віршів."}])
        es.indices.refresh(index=idx)
        res = bs.search("війну")                       # інша словоформа
        assert res["total"] >= 1 and res["hits"][0]["id"] == "1"
        assert any("<mark>" in sn for sn in res["hits"][0]["snippets"])
        assert bs.search("війну", genres=["поезія"])["total"] == 0
    finally:
        es.indices.delete(index=idx, ignore_unavailable=True)
