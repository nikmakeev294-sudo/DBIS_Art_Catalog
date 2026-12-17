"""Логіка репозиторію на mongomock (без кластера). Реальний шардований кластер — tests/test_integration.py."""
import mongomock
import pytest
from bson import ObjectId
from pymongo.errors import BulkWriteError

from bookdb import mongo_store as ms


@pytest.fixture
def db():
    d = mongomock.MongoClient().bookstore
    ms.ensure_indexes(d)
    return d


def book(i, genres, year, authors=(1,), awards=()):
    return {"_id": i, "title": f"Книга {i}", "author_ids": list(authors), "author_names": ["А"],
            "genres": genres, "year": year, "awards": list(awards), "synopsis": "текст"}


def test_indexes_created(db):
    names = set(db.books.index_information())
    assert {"genres_year", "year", "author_title", "awards"} <= names


def test_bulk_insert_counts_and_duplicates(db):
    assert ms.bulk_insert_books(db, [book(1, ["роман"], 2000), book(2, ["роман"], 2001)])["inserted"] == 2
    r = ms.bulk_insert_books(db, [book(2, ["роман"], 2001), book(3, ["поезія"], 1999)])
    assert r["inserted"] == 1 and r["duplicates"] == 1
    assert db.books.count_documents({}) == 3


def test_empty_batch(db):
    r = ms.bulk_insert_books(db, [])
    assert r["inserted"] == 0 and r["errors"] == 0 and r["inserted_ids"] == []


def test_list_filter_sort_page(db):
    ms.bulk_insert_books(db, [book(i, ["роман"] if i % 2 else ["поезія"], 1990 + i) for i in range(1, 11)])
    res = ms.list_books(db, genre="роман", year_from=1992, year_to=1998)
    assert [b["year"] for b in res] == sorted([b["year"] for b in res], reverse=True)
    assert {b["_id"] for b in res} == {3, 5, 7}
    assert len(ms.list_books(db, page=2, size=3)) == 3


def test_books_by_author_sorted_by_title(db):
    ms.bulk_insert_books(db, [book(3, ["роман"], 2000, [7]), book(1, ["роман"], 2001, [7]), book(2, ["роман"], 2002, [8])])
    assert [b["_id"] for b in ms.books_by_author(db, 7)] == [1, 3]


def test_recommend_prefers_shared_awards_and_genres(db):
    ms.bulk_insert_books(db, [
        book(1, ["роман"], 2000, awards=["Booker"]),
        book(2, ["роман"], 2001, awards=["Booker"]),      # жанр + премія → 3
        book(3, ["роман"], 2010),                          # жанр → 1
        book(4, ["поезія"], 2020),                         # нічого спільного
    ])
    rec = [b["_id"] for b in ms.recommend(db, 1, limit=5)]
    assert rec == [2, 3] and 1 not in rec and 4 not in rec


def test_recommend_unknown_book(db):
    assert ms.recommend(db, 999) == []


def test_bulk_returns_only_successful_ids_for_es_sync(db):
    ms.bulk_insert_books(db, [book(2, ["роман"], 2001)])
    r = ms.bulk_insert_books(db, [book(1, ["роман"], 2000), book(2, ["роман"], 2001), book(3, ["роман"], 2002)])
    assert sorted(r["inserted_ids"]) == [1, 3] and r["duplicates"] == 1


def test_genres_canonicalised_on_write_and_filter(db):
    ms.bulk_insert_books(db, [book(1, ["Роман", "роман", "Історія"], 2000)])
    assert db.books.find_one({"_id": 1})["genres"] == ["роман", "історія"]
    assert [b["_id"] for b in ms.list_books(db, genre="РОМАН")] == [1]


def test_write_concern_errors_are_reported(db, monkeypatch):
    details = {"writeErrors": [], "writeConcernErrors": [{"code": 64, "errmsg": "waiting for replication timed out"}],
               "nInserted": 2, "nUpserted": 0, "nMatched": 0, "nModified": 0, "nRemoved": 0, "upserted": []}
    def boom(*a, **k):
        raise BulkWriteError(details)
    monkeypatch.setattr(db.books.__class__, "insert_many", boom)
    r = ms.bulk_insert_books(db, [book(1, ["роман"], 2000), book(2, ["роман"], 2001)])
    assert r["errors"] == 1 and r["write_concern_errors"] == 1


def test_recommend_older_book_with_better_match_is_not_lost(db):
    newer = [book(100 + i, ["роман"], 2020 + i) for i in range(250)]          # 250 новіших, збіг лише за жанром
    older = book(1, ["роман", "історія"], 1990, awards=["Booker"])           # старіша, але найкращий збіг
    base = book(2, ["роман", "історія"], 2000, awards=["Booker"])
    ms.bulk_insert_books(db, newer + [older, base])
    assert [b["_id"] for b in ms.recommend(db, 2, limit=3)][0] == 1


def test_as_id_converts_hex_but_keeps_other_types():
    oid = ObjectId()
    assert ms.as_id(str(oid)) == oid and ms.as_id(oid) == oid and ms.as_id(5) == 5 and ms.as_id("abc") == "abc"


def test_get_book_accepts_hex_string(db):
    oid = ObjectId()
    db.books.insert_one({"_id": oid, "title": "x"})
    assert ms.get_book(db, str(oid))["_id"] == oid
