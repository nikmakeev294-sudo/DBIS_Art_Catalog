"""Повнотекстовий пошук (Elasticsearch): мапінг, індексація, запити з фільтрами, сортуванням і підсвічуванням.

СИНХРОННИЙ клієнт elasticsearch 8.x (сервер 8.13; клієнт 9.x з ним НЕ сумісний — див. requirements.txt).
id документа в ES = id твору (= _id у MongoDB). Морфологія: аналізатор `ukrainian` (плагін analysis-ukrainian).
"""
import html
import json
import logging
from pathlib import Path

from elasticsearch import Elasticsearch, NotFoundError, helpers

from .normalize import canon, normalize_query, page_params, pages_for

log = logging.getLogger("artdb.search")
MAPPING_PATH = Path(__file__).resolve().parent.parent / "infra" / "es" / "artworks_index.json"
SOURCE_FIELDS = ("title", "year", "style", "material", "country", "description",
                 "artist_id", "artist_name", "museum_id", "museum_name", "created_at")
TEXT_FIELDS = ["title^3", "artist_name^2", "museum_name^2", "description"]
_SORT_FIELD = {"year": "year", "title": "title.raw"}


def make_client(url: str, timeout_s: float = 2.0) -> Elasticsearch:
    """Короткий таймаут і один повтор: недоступний ES не має «підвішувати» запити бекенду."""
    return Elasticsearch(url, request_timeout=timeout_s, max_retries=1, retry_on_timeout=False)


def to_es(a) -> dict:
    """Artwork (модель/dict з id або документ Mongo з _id) → документ ES."""
    a = a.model_dump() if hasattr(a, "model_dump") else dict(a)
    src = {k: a.get(k) for k in SOURCE_FIELDS}
    src["id"] = str(a.get("id", a.get("_id")))
    ca = src.get("created_at")
    if ca is not None and not isinstance(ca, str):
        src["created_at"] = ca.isoformat()
    return src


def build_search_body(query: str = "", *, style=None, material=None, country=None, year_from=None, year_to=None,
                      sort=None, page: int = 1, page_size: int = 20) -> dict:
    """Запит у ES отримує НОРМАЛІЗОВАНИЙ текст (леми без стоп-слів, відсортовані) — той самий, з якого будується
    ключ кешу. cross_fields + operator=and: кожне слово має бути хоча б в одному з полів (назва, художник, музей,
    опис), тож «моне пейзаж» = твори Моне, в описі яких є «пейзаж»."""
    page, size = page_params(page, page_size)
    text = normalize_query(query)
    filters = [{"term": {f: canon(v)}} for f, v in (("style", style), ("material", material), ("country", country))
               if v is not None and str(v).strip()]
    rng = {}
    if year_from is not None:
        rng["gte"] = int(year_from)
    if year_to is not None:
        rng["lte"] = int(year_to)
    if rng:
        filters.append({"range": {"year": rng}})
    must = ([{"multi_match": {"query": text, "type": "cross_fields", "fields": TEXT_FIELDS, "operator": "and"}}]
            if text else [{"match_all": {}}])
    if sort in (None, "", "relevance"):
        sort = "relevance" if text else "year"
    if sort == "relevance":
        sort_body = [{"_score": {"order": "desc"}}, {"id": {"order": "asc"}}]
    else:
        order = "desc" if sort.startswith("-") else "asc"
        sort_body = [{_SORT_FIELD[sort.lstrip("-")]: {"order": order}}, {"id": {"order": order}}]
    body = {"query": {"bool": {"must": must, "filter": filters}}, "from": (page - 1) * size, "size": size,
            "sort": sort_body, "track_total_hits": True, "_sort_name": sort, "_text": text}
    if text:
        body["highlight"] = {
            "pre_tags": ["<mark>"], "post_tags": ["</mark>"],
            "encoder": "html",                    # текст екранується, лишаються тільки наші <mark>
            "require_field_match": False,
            "fields": {"description": {"fragment_size": 160, "number_of_fragments": 2},
                       "title": {"number_of_fragments": 0},
                       "artist_name": {"number_of_fragments": 0},
                       "museum_name": {"number_of_fragments": 0}},
        }
    return body


class ArtSearch:
    def __init__(self, client: Elasticsearch, index: str = "artworks", analyzer: str = "ukrainian"):
        self.es, self.index, self.analyzer = client, index, analyzer

    # --- індекс
    def mapping(self) -> dict:
        raw = MAPPING_PATH.read_text(encoding="utf-8")
        if self.analyzer != "ukrainian":          # запасний варіант, якщо образ ES без плагіна
            raw = raw.replace('"analyzer": "ukrainian"', f'"analyzer": "{self.analyzer}"')
        return json.loads(raw)

    def ensure_index(self) -> bool:
        if self.es.indices.exists(index=self.index):
            return False
        cfg = self.mapping()
        self.es.indices.create(index=self.index, settings=cfg["settings"], mappings=cfg["mappings"])
        log.info("created index %s (analyzer=%s)", self.index, self.analyzer)
        return True

    def drop_index(self) -> None:
        self.es.indices.delete(index=self.index, ignore_unavailable=True)

    # --- запис
    def index_artworks(self, items, refresh=False) -> tuple[int, list[str]]:
        """bulk-індексація (операція index = ідемпотентний перезапис за id). Повертає (успішно, id з помилками).
        Недоступний ES → виняток elastic_transport.TransportError (обробляє фасад)."""
        docs = [to_es(a) for a in items]
        if not docs:
            return 0, []
        actions = ({"_op_type": "index", "_index": self.index, "_id": d["id"], "_source": d} for d in docs)
        ok, errors = helpers.bulk(self.es, actions, raise_on_error=False, raise_on_exception=True,
                                  stats_only=False, refresh=refresh)
        failed = [next(iter(e.values())).get("_id") for e in errors]
        if failed:
            log.error("bulk index errors: %d (first: %s)", len(failed), errors[0])
        return ok, failed

    def delete(self, artwork_id, refresh="wait_for") -> bool:
        try:
            self.es.delete(index=self.index, id=str(artwork_id), refresh=refresh)
            return True
        except NotFoundError:
            return False

    # --- читання
    def get(self, artwork_id):
        try:
            return self.es.get(index=self.index, id=str(artwork_id))["_source"]
        except NotFoundError:
            return None

    def count(self) -> int:
        return int(self.es.count(index=self.index)["count"])

    def search(self, query: str = "", *, style=None, material=None, country=None, year_from=None, year_to=None,
               sort=None, page: int = 1, page_size: int = 20) -> dict:
        body = build_search_body(query, style=style, material=material, country=country, year_from=year_from,
                                 year_to=year_to, sort=sort, page=page, page_size=page_size)
        params = {"index": self.index, "query": body["query"], "from_": body["from"], "size": body["size"],
                  "sort": body["sort"], "track_total_hits": True}
        if "highlight" in body:
            params["highlight"] = body["highlight"]
        resp = self.es.search(**params)            # немає індексу → NotFoundError (фасад перейде на MongoDB)
        items = []
        for h in resp["hits"]["hits"]:
            src, hl = dict(h["_source"]), h.get("highlight", {})
            src["id"] = src.get("id") or h["_id"]
            src["score"] = h.get("_score")
            for f in ("title", "artist_name", "museum_name"):
                src[f + "_html"] = (hl.get(f) or [html.escape(src.get(f) or "")])[0]
            src["snippets"] = hl.get("description", [])
            items.append(src)
        total = resp["hits"]["total"]
        total = total["value"] if isinstance(total, dict) else total
        size = body["size"]
        return {"items": items, "total": total, "page": body["from"] // size + 1, "page_size": size,
                "pages": pages_for(total, size), "sort": body["_sort_name"], "source": "elasticsearch",
                "degraded": False, "partial": False, "took_ms": resp.get("took"), "query_normalized": body["_text"]}

    def health(self) -> dict:
        h = self.es.cluster.health()
        return {"status": h.get("status"), "nodes": h.get("number_of_nodes"),
                "active_shards": h.get("active_shards"), "unassigned_shards": h.get("unassigned_shards")}
