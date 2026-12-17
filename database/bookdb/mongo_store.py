"""MongoDB (шардований кластер, 3 шарди). Індекси, bulk-запис, читання, рекомендації."""
import logging

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, MongoClient, ReadPreference
from pymongo.errors import BulkWriteError

from .normalize import canon_genre, canon_genres

log = logging.getLogger("bookdb.mongo")

BOOK_INDEXES = [
    ([("genres", ASCENDING), ("year", DESCENDING)], "genres_year"),      # фільтр жанр + рік
    ([("year", DESCENDING)], "year"),                                    # фільтр лише за роком
    ([("author_ids", ASCENDING), ("title", ASCENDING)], "author_title"),  # сторінка автора (книги за назвою)
    ([("awards", ASCENDING)], "awards"),                                 # рекомендації за преміями
]
AUTHOR_INDEXES = [([("name", ASCENDING)], "name")]


def connect(uri: str) -> MongoClient:
    # Запис: w=majority + журнал — підтверджено більшістю репліки, не губиться при падінні primary.
    return MongoClient(uri, w="majority", journal=True, retryWrites=True, retryReads=True,
                       serverSelectionTimeoutMS=5000)


def ensure_indexes(db) -> None:
    for keys, name in BOOK_INDEXES:
        db.books.create_index(keys, name=name)
    for keys, name in AUTHOR_INDEXES:
        db.authors.create_index(keys, name=name)


def _reader(coll):
    """Читання з вторинних вузлів, якщо вони є (розвантажує primary під час активного запису)."""
    return coll.with_options(read_preference=ReadPreference.SECONDARY_PREFERRED)


def as_id(x):
    """Контракт _id: у Mongo — ObjectId (або int/str як є), в API та ES — рядок. Тут рядок-hex → ObjectId."""
    if isinstance(x, str) and ObjectId.is_valid(x):
        return ObjectId(x)
    return x


def bulk_insert_books(db, docs: list[dict]) -> dict:
    """Пакетний запис (unordered). Жанри приводяться до канонічного вигляду (нижній регістр).
    Повертає inserted_ids — ЛИШЕ їх слід відправляти в Elasticsearch (index_books).
    errors враховує і помилки запису, і помилки write concern (не підтверджено w=majority)."""
    if not docs:
        return {"inserted": 0, "duplicates": 0, "errors": 0, "write_concern_errors": 0, "inserted_ids": []}
    for d in docs:
        d["genres"] = canon_genres(d.get("genres"))
    try:
        res = db.books.insert_many(docs, ordered=False)
        return {"inserted": len(res.inserted_ids), "duplicates": 0, "errors": 0, "write_concern_errors": 0,
                "inserted_ids": list(res.inserted_ids)}
    except BulkWriteError as e:
        det = e.details
        werrs, wc = det.get("writeErrors", []), det.get("writeConcernErrors", [])
        failed = {x["index"] for x in werrs}
        dup = sum(1 for x in werrs if x.get("code") == 11000)
        ok_ids = [d["_id"] for i, d in enumerate(docs) if i not in failed]
        log.warning("bulk write: inserted=%s duplicates=%s other=%s write_concern_errors=%s",
                    det.get("nInserted"), dup, len(werrs) - dup, len(wc))
        return {"inserted": det.get("nInserted", 0), "duplicates": dup, "errors": len(werrs) - dup + len(wc),
                "write_concern_errors": len(wc), "inserted_ids": ok_ids}


def get_book(db, book_id):
    return _reader(db.books).find_one({"_id": as_id(book_id)})


def list_books(db, genre=None, year_from=None, year_to=None, page=1, size=20) -> list[dict]:
    q = {}
    if genre:
        q["genres"] = canon_genre(genre)
    yr = {}
    if year_from is not None:
        yr["$gte"] = int(year_from)
    if year_to is not None:
        yr["$lte"] = int(year_to)
    if yr:
        q["year"] = yr
    size = min(max(int(size), 1), 100)
    cur = _reader(db.books).find(q).sort("year", DESCENDING).skip((max(int(page), 1) - 1) * size).limit(size)
    return list(cur)


def books_by_author(db, author_id) -> list[dict]:
    return list(_reader(db.books).find({"author_ids": as_id(author_id)}).sort("title", ASCENDING))


def recommend(db, book_id, limit: int = 5) -> list[dict]:
    """«Що ще почитати»: бал = збіг жанрів (1) + 2 × збіг премій. Бал рахується на сервері ДО сортування
    й ліміту, тож старіша книга з більшим збігом не втрачається. Сама книга виключається."""
    book_id = as_id(book_id)
    base = get_book(db, book_id)
    if not base:
        return []
    genres, awards = list(base.get("genres", [])), list(base.get("awards", []))
    cond = ([{"genres": {"$in": genres}}] if genres else []) + ([{"awards": {"$in": awards}}] if awards else [])
    if not cond:
        return []
    pipeline = [
        {"$match": {"_id": {"$ne": book_id}, "$or": cond}},
        {"$addFields": {"_score": {"$add": [
            {"$size": {"$filter": {"input": {"$ifNull": ["$genres", []]}, "as": "g",
                                   "cond": {"$in": ["$$g", genres]}}}},
            {"$multiply": [2, {"$size": {"$filter": {"input": {"$ifNull": ["$awards", []]}, "as": "a",
                                                     "cond": {"$in": ["$$a", awards]}}}}]},
        ]}}},
        {"$sort": {"_score": -1, "year": -1}},
        {"$limit": int(limit)},
    ]
    return list(_reader(db.books).aggregate(pipeline))
