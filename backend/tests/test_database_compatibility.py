"""Targeted interop checks; no network or live database."""
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.adapters.elastic.search_repo import DEFAULT_MAPPING, ElasticSearchRepo, build_search_body, parse_hits
from app.adapters.generator.factory import make_artwork
from app.adapters.mongo.repos import ARTWORK_INDEXES, TEXT_INDEX, MongoArtworkRepo, to_doc
from app.domain.filters import Filters


def test_es_document_matches_strict_mapping():
    art = make_artwork(1).model_dump(mode="json")
    mapping = json.loads(DEFAULT_MAPPING.read_text(encoding="utf-8"))
    fields = mapping["mappings"]["properties"]
    assert set(art) == set(fields)
    assert all(fields[f]["normalizer"] == "lc" for f in ("style", "material", "country"))
    art["title"] = "<b>Title</b>"
    items, total = parse_hits({"hits": {"total": {"value": 1}, "hits": [{"_id": art["id"], "_source": art}]}})
    assert total == 1 and items[0]["title_html"] == "&lt;b&gt;Title&lt;/b&gt;"


async def test_compatible_es_write_and_search():
    art = make_artwork(1)
    client = AsyncMock()
    repo = ElasticSearchRepo(client=client)
    async def bulk(es, actions, **kwargs):
        for action in actions:
            assert action["_source"]["id"] == action["_id"] == art.id
        return 1, []
    with patch("app.adapters.elastic.search_repo.async_bulk", bulk):
        assert await repo.index_batch([art]) == 1
    client.search.return_value = {"hits": {"total": {"value": 1}, "hits": [
        {"_id": art.id, "_source": art.model_dump(mode="json")}]}}
    items, total = await repo.search("пейзаж", 2, 20)
    assert total == 1 and items[0]["id"] == art.id
    assert client.search.call_args.kwargs["body"]["from"] == 20
    assert client.search.call_args.kwargs["body"]["track_total_hits"] is True


async def test_mongo_update_keeps_filter_fields():
    store = AsyncMock()
    store.artworks.update_one.return_value.matched_count = 1
    repo = MongoArtworkRepo(store)
    assert await repo.update("a123", {"style": "Бароко", "description": "Тест"})
    assert store.artworks.update_one.call_args.args[1]["$set"] == {
        "style": "Бароко", "style_lc": "бароко", "description": "Тест"}


def test_schema_matches_database_package_if_present():
    database = Path(__file__).resolve().parents[2] / "database"
    if not database.exists():
        pytest.skip("database package is not present")
    import ast
    module = ast.parse((database / "artdb/mongo_store.py").read_text(encoding="utf-8"))
    assignment = next(n for n in module.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "ARTWORK_INDEXES" for t in n.targets))
    assert ARTWORK_INDEXES == ast.literal_eval(assignment.value)
    assert DEFAULT_MAPPING.read_bytes() == (database / "infra/es/artworks_index.json").read_bytes()
