"""Повнотекстовий пошук (Elasticsearch): мапінг, індексація, запити, підсвічування (snippets)."""
import html
import json
import logging
from pathlib import Path

from elasticsearch import Elasticsearch, NotFoundError
from elasticsearch import helpers

from .normalize import canon_genres

log = logging.getLogger("bookdb.search")
MAPPING_PATH = Path(__file__).resolve().parent.parent / "infra" / "es" / "books_index.json"
MAX_PAGE_SIZE = 100
MAX_RESULT_WINDOW = 10_000      # ліміт ES: from + size ≤ 10000


def build_search_body(query: str, genres=None, year_from=None, year_to=None, page: int = 1, size: int = 10) -> dict:
    page, size = max(int(page), 1), min(max(int(size), 1), MAX_PAGE_SIZE)
    if (page - 1) * size + size > MAX_RESULT_WINDOW:
        raise ValueError(f"занадто глибока сторінка: (page*size) має бути ≤ {MAX_RESULT_WINDOW}; уточніть запит")
    filters = []
    if genres:
        filters.append({"terms": {"genres": canon_genres(genres)}})
    rng = {}
    if year_from is not None:
        rng["gte"] = int(year_from)
    if year_to is not None:
        rng["lte"] = int(year_to)
    if rng:
        filters.append({"range": {"year": rng}})
    text = (query or "").strip()
    must = ([{"multi_match": {"query": text, "fields": ["title^3", "authors^2", "synopsis"],
                              "type": "best_fields", "fuzziness": "AUTO", "operator": "or"}}]
            if text else [{"match_all": {}}])
    body = {
        "query": {"bool": {"must": must, "filter": filters}},
        "from": (page - 1) * size,
        "size": size,
        "_source": ["title", "authors", "genres", "year"],
    }
    if text:
        body["highlight"] = {
            "pre_tags": ["<mark>"], "post_tags": ["</mark>"],
            "encoder": "html",                    # текст екранується, лишаються тільки наші <mark>
            "fields": {"synopsis": {"fragment_size": 160, "number_of_fragments": 2},
                       "title": {"number_of_fragments": 0}},
        }
    return body


class BookSearch:
    def __init__(self, client: Elasticsearch, index: str = "books"):
        self.es, self.index = client, index

    def ensure_index(self) -> bool:
        if self.es.indices.exists(index=self.index):
            return False
        cfg = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
        self.es.indices.create(index=self.index, settings=cfg["settings"], mappings=cfg["mappings"])
        log.info("created index %s", self.index)
        return True

    def index_books(self, books: list[dict]) -> tuple[int, int]:
        """bulk-індексація. Повертає (успішно, помилок). id документа = _id із MongoDB."""
        actions = ({"_op_type": "index", "_index": self.index, "_id": str(b["_id"]),
                    "_source": {"title": b.get("title", ""), "authors": b.get("author_names", []),
                                "synopsis": b.get("synopsis", ""), "genres": canon_genres(b.get("genres")),
                                "year": b.get("year"), "awards": b.get("awards", [])}} for b in books)
        ok, errors = helpers.bulk(self.es, actions, raise_on_error=False, stats_only=False)
        if errors:
            log.error("bulk index errors: %d (first: %s)", len(errors), errors[0])
        return ok, len(errors)

    def search(self, query: str, genres=None, year_from=None, year_to=None, page: int = 1, size: int = 10) -> dict:
        body = build_search_body(query, genres, year_from, year_to, page, size)
        params = {"index": self.index, "query": body["query"], "from_": body["from"], "size": body["size"],
                  "source": body["_source"]}
        if "highlight" in body:
            params["highlight"] = body["highlight"]
        try:
            resp = self.es.search(**params)
        except NotFoundError:
            return {"total": 0, "page": page, "size": size, "took_ms": 0, "hits": []}
        hits = []
        for h in resp["hits"]["hits"]:
            hl = h.get("highlight", {})
            hits.append({"id": h["_id"], "score": h.get("_score"), **h["_source"],
                         "title_html": (hl.get("title") or [html.escape(h["_source"].get("title", ""))])[0],
                         "snippets": hl.get("synopsis", [])})
        total = resp["hits"]["total"]
        return {"total": total["value"] if isinstance(total, dict) else total,
                "page": page, "size": size, "took_ms": resp.get("took"), "hits": hits}
