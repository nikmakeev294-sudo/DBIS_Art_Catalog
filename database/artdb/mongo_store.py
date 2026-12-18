"""MongoDB: основне сховище творів (шардований кластер, ключ hashed(_id)), довідники художників і музеїв, метрики шард.

СИНХРОННИЙ модуль (pymongo). Бекенд на asyncio викликає його через `await asyncio.to_thread(...)`.
Документ у колекції artworks = модель Artwork бекенду, де `id` → `_id` (той самий рядок, що в ES та API),
плюс службові поля style_lc / material_lc / country_lc (нижній регістр: фільтри без урахування регістру).
Назовні (to_api) службові поля прибираються, `_id` → `id`, дати → ISO 8601.
"""
import html
import logging
import time
from datetime import datetime, timezone

from pymongo import ASCENDING, TEXT, MongoClient, ReadPreference, ReplaceOne, ReturnDocument
from pymongo.errors import BulkWriteError, PyMongoError

from .normalize import STOP_WORDS, canon, normalize_query, page_params, pages_for, tokens

log = logging.getLogger("artdb.mongo")

ARTWORKS, ARTISTS, MUSEUMS = "artworks", "artists", "museums"
ARTWORK_FIELDS = ("title", "year", "style", "material", "country", "description",
                  "artist_id", "artist_name", "museum_id", "museum_name", "created_at")
ARTIST_FIELDS = ("name", "country", "style", "birth_year", "death_year", "biography")
MUSEUM_FIELDS = ("name", "city", "country")
LC_FIELDS = ("style", "material", "country")              # точні фільтри без урахування регістру
UPDATABLE = frozenset(ARTWORK_FIELDS) - {"created_at"}
_SORT_FIELD = {"year": "year", "title": "title"}

# Індекси (правило ESR: Equality → Sort → Range). _id у кінці — стабільний додатковий ключ сортування.
ARTWORK_INDEXES = [
    ([("style_lc", 1), ("year", 1), ("_id", 1)], "style_year"),        # фільтр за стилем (епохою) + роки + сортування year
    ([("year", 1), ("_id", 1)], "year_id"),                            # без фільтра / лише роки; сортування ±year
    ([("title", 1), ("_id", 1)], "title_id"),                          # сортування ±title
    ([("artist_id", 1), ("title", 1)], "artist_title"),                # усі твори художника за назвою
    ([("museum_id", 1), ("title", 1)], "museum_title"),                # усі твори музею за назвою
    ([("created_at", 1)], "created_at"),                               # дозапис в ES після збою (resync since)
]
# Запасний повнотекстовий пошук, коли Elasticsearch недоступний. Мова "none": без стемінгу (Mongo не має української),
# тому шукаємо і за словоформами, і за лемами. Ціна — додаткові записи в індекс на кожне слово опису.
TEXT_INDEX = ([("title", TEXT), ("artist_name", TEXT), ("museum_name", TEXT), ("description", TEXT)], "text_search",
              {"weights": {"title": 10, "artist_name": 5, "museum_name": 5, "description": 1}, "default_language": "none"})
GROUP_BY = {"style": "$style", "material": "$material", "country": "$country", "artist": "$artist_name",
            "museum": "$museum_name", "decade": {"$multiply": [{"$floor": {"$divide": ["$year", 10]}}, 10]}}


def connect(uri: str, write_timeout_s: float = 20.0) -> MongoClient:
    """Запис: w=majority + журнал (підтверджено більшістю репліки, не губиться при падінні primary), wtimeout 10 с.
    retryWrites/retryReads — автоматичний повтор після перевиборів. Межу очікування КОЖНОЇ операції задає
    pymongo.timeout(...) у фасаді (catalog.py): читання — 2 с, запис — 20 с."""
    return MongoClient(uri, w="majority", journal=True, wTimeoutMS=10_000, retryWrites=True, retryReads=True,
                       serverSelectionTimeoutMS=int(write_timeout_s * 1000), connectTimeoutMS=2000,
                       tz_aware=True, appname="artdb")


def ensure_indexes(db) -> None:
    for keys, name in ARTWORK_INDEXES:
        db[ARTWORKS].create_index(keys, name=name)
    try:
        keys, name, opts = TEXT_INDEX
        db[ARTWORKS].create_index(keys, name=name, **opts)
    except NotImplementedError:          # mongomock (юніт-тести) не підтримує текстові індекси
        pass
    db[ARTISTS].create_index([("name", ASCENDING)], name="name")
    db[MUSEUMS].create_index([("name", ASCENDING)], name="name")


def _read(db, name, pref=ReadPreference.SECONDARY_PREFERRED):
    """Списки, пошук, агрегації — з вторинних вузлів, якщо вони є (розвантажує primary під час запису
    і працює навіть тоді, коли в шарді тимчасово немає primary)."""
    return db[name].with_options(read_preference=pref)


# ---------------------------------------------------------------- перетворення
def _plain(a) -> dict:
    return a.model_dump() if hasattr(a, "model_dump") else dict(a)


def _id_of(a: dict) -> str:
    v = a.get("id", a.get("_id"))
    if v in (None, ""):
        raise ValueError("документ без id")
    return str(v)


def _as_dt(v):
    if isinstance(v, str):
        v = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def to_doc(a) -> dict:
    """Artwork (pydantic-модель або dict з id) → документ MongoDB."""
    a = _plain(a)
    d = {k: a[k] for k in ARTWORK_FIELDS if k in a}
    d["_id"] = _id_of(a)
    d["created_at"] = _as_dt(d.get("created_at"))
    if "year" in d:
        d["year"] = int(d["year"])
    for f in LC_FIELDS:
        d[f + "_lc"] = canon(d.get(f, ""))
    return d


def to_api(doc):
    """Документ MongoDB → dict у форматі моделей бекенду (id замість _id, без службових полів, дати ISO)."""
    if doc is None:
        return None
    out = {"id": str(doc["_id"])}
    for k, v in doc.items():
        if k == "_id" or k.endswith("_lc") or k.startswith("_"):
            continue
        if isinstance(v, datetime):
            v = (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
        out[k] = v
    return out


def _ref_doc(a, fields) -> dict:
    a = _plain(a)
    return {"_id": _id_of(a), **{k: a.get(k) for k in fields}}


# ---------------------------------------------------------------- запис
def save_artworks(db, items) -> dict:
    """Ідемпотентний пакетний запис: upsert за _id, unordered (помилка одного документа не зупиняє інші).
    Повторний запис того самого id ПЕРЕЗАПИСУЄ документ — дублів немає (як в in-memory репозиторії бекенду).
    ok_ids — документи, що реально записані: лише їх слід індексувати в Elasticsearch.
    Повна недоступність кластера → виняток PyMongoError (повторити пізніше безпечно: запис ідемпотентний)."""
    docs = list({d["_id"]: d for d in (to_doc(a) for a in items)}.values())   # дублікати в батчі: останній перемагає
    res = {"received": len(docs), "ok": 0, "upserted": 0, "modified": 0, "errors": 0, "write_concern_errors": 0,
           "ok_ids": [], "failed_ids": []}
    if not docs:
        return res
    failed, wc = set(), []
    try:
        r = db[ARTWORKS].bulk_write([ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in docs], ordered=False)
        det = r.bulk_api_result
    except BulkWriteError as e:
        det = e.details
        failed = {x["index"] for x in det.get("writeErrors", [])}
        wc = det.get("writeConcernErrors", [])
        log.warning("bulk write: ok=%d failed=%d write_concern_errors=%d first=%s", len(docs) - len(failed),
                    len(failed), len(wc), (det.get("writeErrors") or wc or [{}])[0].get("errmsg"))
    res.update(ok=len(docs) - len(failed), upserted=det.get("nUpserted", 0), modified=det.get("nModified", 0),
               errors=len(failed) + len(wc), write_concern_errors=len(wc),
               ok_ids=[d["_id"] for i, d in enumerate(docs) if i not in failed],
               failed_ids=[docs[i]["_id"] for i in sorted(failed)])
    return res


def update_artwork(db, artwork_id, fields: dict):
    """Часткове оновлення. Повертає оновлений документ (to_api) або None, якщо такого id немає."""
    bad = set(fields) - UPDATABLE
    if bad:
        raise ValueError(f"ці поля не можна змінювати: {sorted(bad)}")
    upd = dict(fields)
    if "year" in upd:
        upd["year"] = int(upd["year"])
    for f in LC_FIELDS:
        if f in upd:
            upd[f + "_lc"] = canon(upd[f])
    if not upd:
        return get_artwork(db, artwork_id)
    doc = db[ARTWORKS].find_one_and_update({"_id": str(artwork_id)}, {"$set": upd},
                                           return_document=ReturnDocument.AFTER)
    return to_api(doc)


def delete_artwork(db, artwork_id) -> bool:
    return db[ARTWORKS].delete_one({"_id": str(artwork_id)}).deleted_count == 1


# ---------------------------------------------------------------- читання
def get_artwork(db, artwork_id):
    """Читання за ключем — один шард (hashed(_id) → цільовий запит). primaryPreferred: свіжі дані після update,
    а якщо в шарді немає primary (перевибори) — читаємо з secondary."""
    return to_api(_read(db, ARTWORKS, ReadPreference.PRIMARY_PREFERRED).find_one({"_id": str(artwork_id)}))


def count(db, exact: bool = False) -> int:
    """exact=False — миттєво з метаданих (сума по шардах); exact=True — точний підрахунок (повільніше на великій колекції)."""
    c = _read(db, ARTWORKS)
    return c.count_documents({}) if exact else c.estimated_document_count()


def build_filter(style=None, material=None, country=None, year_from=None, year_to=None) -> dict:
    q = {}
    for f, v in (("style", style), ("material", material), ("country", country)):
        if v is not None and str(v).strip():
            q[f + "_lc"] = canon(v)
    yr = {}
    if year_from is not None:
        yr["$gte"] = int(year_from)
    if year_to is not None:
        yr["$lte"] = int(year_to)
    if yr:
        q["year"] = yr
    return q


def sort_spec(sort) -> list:
    """year | -year | title | -title (+ _id у тому ж напрямку — стабільний порядок і використання індексу)."""
    sort = sort or "year"
    direction = -1 if sort.startswith("-") else 1
    return [(_SORT_FIELD[sort.lstrip("-")], direction), ("_id", direction)]


def page_result(items, total, page, size, sort, source, **extra) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": size, "pages": pages_for(total, size),
            "sort": sort, "source": source, "degraded": False, "partial": False, **extra}


def list_artworks(db, *, style=None, material=None, country=None, year_from=None, year_to=None,
                  sort="year", page=1, page_size=20, allow_partial=False) -> dict:
    """Список з фільтрами, сортуванням і пагінацією. allow_partial=True — якщо ціла шарда недоступна, повернути
    документи з доступних шард (total=None, partial=True) замість помилки."""
    page, size = page_params(page, page_size)
    sort = sort or "year"
    q = build_filter(style, material, country, year_from, year_to)
    c = _read(db, ARTWORKS)
    cur = c.find(q, allow_partial_results=allow_partial).sort(sort_spec(sort)).skip((page - 1) * size).limit(size)
    items = [to_api(d) for d in cur]
    total = None if allow_partial else (c.count_documents(q) if q else c.estimated_document_count())
    return page_result(items, total, page, size, sort, "mongo", partial=allow_partial)


def build_text_query(query: str, **filters) -> tuple[dict, list[str]]:
    """$text-запит для запасного пошуку: словоформи + леми (у $text пробіл = АБО)."""
    terms = sorted({t for t in tokens(query) if t not in STOP_WORDS} | set(normalize_query(query).split()))
    q = build_filter(**filters)
    if terms:
        q["$text"] = {"$search": " ".join(terms)}
    return q, terms


def text_search(db, query: str, *, style=None, material=None, country=None, year_from=None, year_to=None,
                sort=None, page=1, page_size=20, allow_partial=False) -> dict:
    """Запасний повнотекстовий пошук у MongoDB (коли Elasticsearch недоступний). Формат відповіді — як у ES-пошуку,
    але без морфології та підсвічування (snippets — початок опису)."""
    page, size = page_params(page, page_size)
    q, terms = build_text_query(query, style=style, material=material, country=country,
                                year_from=year_from, year_to=year_to)
    if not terms:
        return list_artworks(db, style=style, material=material, country=country, year_from=year_from,
                             year_to=year_to, sort=sort if sort != "relevance" else None, page=page,
                             page_size=size, allow_partial=allow_partial)
    c = _read(db, ARTWORKS)
    if sort in (None, "relevance"):
        spec, sort = [("score", {"$meta": "textScore"}), ("_id", 1)], "relevance"
    else:
        spec = sort_spec(sort)
    cur = (c.find(q, {"score": {"$meta": "textScore"}}, allow_partial_results=allow_partial)
           .sort(spec).skip((page - 1) * size).limit(size))
    items = []
    for d in cur:
        a = to_api(d)
        a.update(title_html=html.escape(a.get("title", "")), artist_name_html=html.escape(a.get("artist_name", "")),
                 museum_name_html=html.escape(a.get("museum_name", "")),
                 snippets=[html.escape((a.get("description") or "")[:160])])
        items.append(a)
    total = None if allow_partial else c.count_documents(q)
    return page_result(items, total, page, size, sort, "mongo", partial=allow_partial)


# ---------------------------------------------------------------- художники, музеї, рекомендації
def _upsert_refs(db, name, items, fields) -> int:
    docs = [_ref_doc(a, fields) for a in items]
    if not docs:
        return 0
    db[name].bulk_write([ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in docs], ordered=False)
    return len(docs)


def upsert_artists(db, artists) -> int:
    return _upsert_refs(db, ARTISTS, artists, ARTIST_FIELDS)


def upsert_museums(db, museums) -> int:
    return _upsert_refs(db, MUSEUMS, museums, MUSEUM_FIELDS)


def get_artist(db, artist_id):
    return to_api(_read(db, ARTISTS, ReadPreference.PRIMARY_PREFERRED).find_one({"_id": str(artist_id)}))


def get_museum(db, museum_id):
    return to_api(_read(db, MUSEUMS, ReadPreference.PRIMARY_PREFERRED).find_one({"_id": str(museum_id)}))


def list_artists(db) -> list[dict]:
    return [to_api(d) for d in _read(db, ARTISTS).find().sort([("name", 1), ("_id", 1)])]


def list_museums(db) -> list[dict]:
    return [to_api(d) for d in _read(db, MUSEUMS).find().sort([("name", 1), ("_id", 1)])]


def _artworks_by(db, field, value, page, page_size) -> dict:
    page, size = page_params(page, page_size)
    c, q = _read(db, ARTWORKS), {field: str(value)}
    items = [to_api(d) for d in c.find(q).sort([("title", 1), ("_id", 1)]).skip((page - 1) * size).limit(size)]
    return page_result(items, c.count_documents(q), page, size, "title", "mongo")


def artworks_by_artist(db, artist_id, page=1, page_size=50) -> dict:
    return _artworks_by(db, "artist_id", artist_id, page, page_size)


def artworks_by_museum(db, museum_id, page=1, page_size=50) -> dict:
    return _artworks_by(db, "museum_id", museum_id, page, page_size)


def recommend(db, artwork_id, limit: int = 5) -> list[dict]:
    """«Що ще подивитись»: бал = 2 × той самий художник + 1 × той самий стиль (епоха); при рівному балі — ближчі
    за роком. Бал рахується на сервері до сортування й ліміту. Сам твір виключається."""
    base = get_artwork(db, artwork_id)
    if not base:
        return []
    aid, style_lc, year = base.get("artist_id"), canon(base.get("style", "")), int(base.get("year") or 0)
    pipeline = [
        {"$match": {"_id": {"$ne": str(artwork_id)}, "$or": [{"artist_id": aid}, {"style_lc": style_lc}]}},
        {"$addFields": {"_score": {"$add": [{"$cond": [{"$eq": ["$artist_id", aid]}, 2, 0]},
                                            {"$cond": [{"$eq": ["$style_lc", style_lc]}, 1, 0]}]},
                        "_dist": {"$abs": {"$subtract": ["$year", year]}}}},
        {"$sort": {"_score": -1, "_dist": 1, "_id": 1}},
        {"$limit": int(limit)},
    ]
    return [to_api(d) for d in _read(db, ARTWORKS).aggregate(pipeline)]


# ---------------------------------------------------------------- агрегація по шардах (звіт / завдання №14)
def aggregation_pipeline(group_by: str = "style", limit: int = 50, **filters) -> list:
    if group_by not in GROUP_BY:
        raise ValueError(f"group_by: одне з {sorted(GROUP_BY)}")
    return [{"$match": build_filter(**filters)},
            {"$group": {"_id": GROUP_BY[group_by], "count": {"$sum": 1},
                        "year_min": {"$min": "$year"}, "year_max": {"$max": "$year"}}},
            {"$sort": {"count": -1, "_id": 1}},
            {"$limit": int(limit)}]


def aggregate_by(db, group_by: str = "style", limit: int = 50, **filters) -> list[dict]:
    """Кількість творів і діапазон років у групах. На шардованій колекції mongos ділить конвеєр: $match і часткові
    $group виконуються на КОЖНІЙ шарді паралельно, а злиття — на mongos/primary-шарді (див. explain_aggregation)."""
    rows = _read(db, ARTWORKS).aggregate(aggregation_pipeline(group_by, limit, **filters))
    return [{"key": r["_id"], "count": r["count"], "year_min": r["year_min"], "year_max": r["year_max"]} for r in rows]


def explain_aggregation(db, group_by: str = "style", **filters) -> dict:
    """Які шарди брали участь в агрегації і як mongos розділив конвеєр (лише на реальному кластері)."""
    ex = db.command("aggregate", ARTWORKS, pipeline=aggregation_pipeline(group_by, **filters), explain=True)
    split = ex.get("splitPipeline") or {}
    return {"shards": sorted((ex.get("shards") or {}).keys()), "merge_type": ex.get("mergeType"),
            "shards_part": [next(iter(s)) for s in split.get("shardsPart", [])],
            "merger_part": [next(iter(s)) for s in split.get("mergerPart", [])]}


# ---------------------------------------------------------------- метрики кластера
def ping_ms(db) -> float:
    t0 = time.perf_counter()
    db.client.admin.command("ping")
    return round((time.perf_counter() - t0) * 1000, 2)


def parse_collstats(rows: list[dict], shard_hosts: dict) -> list[dict]:
    """Рядки $collStats (по одному на шарду) → [{shard, count, size_bytes, host}]; шарди без рядка — count=None."""
    by = {r.get("shard", "unsharded"): r for r in rows}
    names = sorted(set(shard_hosts) | set(by))
    return [{"shard": n, "count": (by[n].get("count") if n in by else None),
             "size_bytes": (by[n].get("storageStats", {}).get("size") if n in by else None),
             "host": shard_hosts.get(n)} for n in names]


def shard_distribution(db, collection: str = ARTWORKS) -> dict:
    """Скільки документів (і чанків) на кожній шарді. Якщо якась шарда недоступна — error, але список шард лишається."""
    ns = f"{db.name}.{collection}"
    cfg = db.client["config"]
    out = {"namespace": ns, "sharded": False, "shard_key": None, "shards": [], "total": None, "chunks": {},
           "error": None}
    meta = cfg.collections.find_one({"_id": ns})
    if meta:
        out.update(sharded=True, shard_key=meta.get("key"))
        if meta.get("uuid") is not None:
            out["chunks"] = {r["_id"]: r["n"] for r in cfg.chunks.aggregate(
                [{"$match": {"uuid": meta["uuid"]}}, {"$group": {"_id": "$shard", "n": {"$sum": 1}}}])}
    hosts = {s["_id"]: s.get("host") for s in cfg.shards.find()}
    rows = []
    try:
        rows = list(db[collection].aggregate([{"$collStats": {"count": {}, "storageStats": {}}}]))
    except (PyMongoError, NotImplementedError) as e:       # NotImplementedError — mongomock у юніт-тестах
        out["error"] = f"{type(e).__name__}: {e}"[:300]
    out["shards"] = parse_collstats(rows, hosts)
    counts = [s["count"] for s in out["shards"] if s["count"] is not None]
    out["total"] = sum(counts) if rows else None
    return out


def parse_conn_pool(replica_sets: dict) -> dict:
    """connPoolStats.replicaSets (погляд mongos на кожен replica set) → стани вузлів."""
    out = {}
    for name, info in sorted(replica_sets.items()):
        members = []
        for h in info.get("hosts", []):
            state = ("PRIMARY" if h.get("ismaster") else "SECONDARY" if h.get("secondary")
                     else "UNREACHABLE" if not h.get("ok") else "OTHER")
            members.append({"host": h.get("addr"), "state": state, "ok": bool(h.get("ok")),
                            "ping_ms": h.get("pingTimeMillis")})
        out[name] = {"members": members, "has_primary": any(m["state"] == "PRIMARY" for m in members),
                     "available": sum(m["ok"] for m in members), "total": len(members)}
    return out


def replica_status(db) -> dict:
    """Стан реплік кожної шарди та config RS очима mongos (без прямого підключення до вузлів у Docker-мережі)."""
    return parse_conn_pool(db.client.admin.command("connPoolStats").get("replicaSets", {}))
