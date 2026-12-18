"""Elasticsearch: повнотекстовий пошук по title / artist_name / description (аналізатор ukrainian).
Документ в індексі = усі поля Artwork (id = _id документа), тому пошук працює навіть без MongoDB."""
import html
import json
import logging
from pathlib import Path

from elasticsearch import AsyncElasticsearch, NotFoundError
from elasticsearch.helpers import async_bulk

from app.application.query_normalizer import normalize_query
from app.domain.filters import Filters
from app.domain.models import Artwork
from app.infra.config import settings
from app.ports.repositories import SearchRepo

log = logging.getLogger("app.elastic")
DEFAULT_MAPPING = Path(__file__).with_name("artworks_index.json")
ES_SORTS = {"year": [{"year": "asc"}], "-year": [{"year": "desc"}],
            "title": [{"title.raw": "asc"}], "-title": [{"title.raw": "desc"}]}


def build_search_body(query: str, page: int, page_size: int,
                      filters: Filters | None = None, sort: str | None = None) -> dict:
    filters = filters or Filters()
    flt = [{"term": {f: getattr(filters, f).strip().lower()}} for f in ("style", "material", "country")
           if getattr(filters, f) is not None]
    years = {}
    if filters.year_from is not None:
        years["gte"] = filters.year_from
    if filters.year_to is not None:
        years["lte"] = filters.year_to
    if years:
        flt.append({"range": {"year": years}})
    text = normalize_query(query)
    body = {
        "query": {"bool": {
            "must": [{"multi_match": {"query": text, "fields": ["title^3", "artist_name^2", "museum_name^2", "description"],
                                      "type": "cross_fields", "operator": "and"}}] if text else [{"match_none": {}}],
            "filter": flt}},
        "from": (page - 1) * page_size,
        "size": page_size,
        "track_total_hits": True,
        "highlight": {"pre_tags": ["<mark>"], "post_tags": ["</mark>"], "encoder": "html",
                      "fields": {"description": {"fragment_size": 160, "number_of_fragments": 2},
                                 "title": {"number_of_fragments": 0}}},
    }
    if sort:
        body["sort"] = ES_SORTS[sort] + [{"id": "desc" if sort.startswith("-") else "asc"}]
    else:
        body["sort"] = [{"_score": "desc"}, {"id": "asc"}]
    return body


def parse_hits(resp: dict) -> tuple[list[dict], int]:
    items = []
    for h in resp["hits"]["hits"]:
        art = Artwork(**{**h["_source"], "id": h["_id"]}).model_dump(mode="json")
        hl = h.get("highlight", {})
        items.append({**art, "snippets": hl.get("description", []),
                      "title_html": (hl.get("title") or [html.escape(art["title"])])[0]})
    total = resp["hits"]["total"]
    return items, total["value"] if isinstance(total, dict) else total


class ElasticSearchRepo(SearchRepo):
    def __init__(self, client: AsyncElasticsearch | None = None) -> None:
        self.es = client or AsyncElasticsearch(settings.es_url, request_timeout=3, max_retries=0)
        self.index = settings.es_index

    async def ensure_index(self) -> None:
        if await self.es.indices.exists(index=self.index):
            return
        raw = Path(settings.es_mapping_path or DEFAULT_MAPPING).read_text(encoding="utf-8")
        cfg = json.loads(raw.replace('"analyzer": "ukrainian"', f'"analyzer": "{settings.es_analyzer}"'))
        await self.es.indices.create(index=self.index, settings=cfg["settings"], mappings=cfg["mappings"])
        log.info("Створено індекс %s", self.index)

    async def index_batch(self, artworks: list[Artwork]) -> int:
        actions = ({"_op_type": "index", "_index": self.index, "_id": a.id,
                    "_source": a.model_dump(mode="json")}
                   for a in artworks)
        ok, errors = await async_bulk(self.es, actions, raise_on_error=False, stats_only=False)
        if errors:  # частковий збій: помилка -> усю пачку проіндексуємо повторно (ідемпотентно)
            raise RuntimeError(f"bulk index: {len(errors)} помилок, перша: {errors[0]}")
        return ok

    async def search(self, query: str, page: int, page_size: int,
                     filters: Filters | None = None, sort: str | None = None):
        body = build_search_body(query, page, page_size, filters, sort)
        try:
            resp = await self.es.search(index=self.index, body=body, allow_partial_search_results=False)
        except NotFoundError as exc:  # індекс відсутній: не видаємо помилку за порожній результат
            raise RuntimeError("Індекс Elasticsearch ще не готовий") from exc
        return parse_hits(resp)

    async def delete(self, artwork_id: str) -> bool:
        try:
            await self.es.delete(index=self.index, id=artwork_id)
            return True
        except NotFoundError:
            return False

    async def ping(self) -> bool:
        if not await self.es.ping():  # клієнт повертає False замість винятку
            raise ConnectionError("Elasticsearch не відповідає")
        return True

    async def close(self) -> None:
        await self.es.close()
