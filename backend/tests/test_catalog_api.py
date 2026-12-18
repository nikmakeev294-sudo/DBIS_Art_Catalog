import pytest

from tests.conftest import fill
from tests.fakes import FlakyArtworkRepo, FlakyCache, FlakySearchRepo


async def test_catalog_pagination_format_and_filters(make_client):
    client, c = await make_client()
    arts = await fill(c, 120)

    r = await client.get("/api/artworks", params={"page_size": 20})
    body = r.json()
    assert r.status_code == 200
    assert set(body) >= {"items", "total", "page", "page_size", "total_pages", "partial", "warnings"}
    assert body["total"] == 120 and body["total_pages"] == 6 and len(body["items"]) == 20 and body["page"] == 1
    years = [i["year"] for i in body["items"]]
    assert years == sorted(years, reverse=True)  # за замовчуванням -year

    # різні сторінки = різні елементи, остання сторінка коротша
    p2 = (await client.get("/api/artworks", params={"page": 2, "page_size": 50})).json()
    p3 = (await client.get("/api/artworks", params={"page": 3, "page_size": 50})).json()
    assert len(p3["items"]) == 20 and not {i["id"] for i in p2["items"]} & {i["id"] for i in p3["items"]}

    # фільтр змінює результат (кількість і total_pages)
    style = arts[0].style
    expected = sum(1 for a in arts if a.style == style)
    f = (await client.get("/api/artworks", params={"style": style.lower(), "page_size": 100})).json()  # регістр неважливий
    assert f["total"] == expected and all(i["style"] == style for i in f["items"])
    assert f["total"] < 120

    yf = (await client.get("/api/artworks", params={"year_from": 1900, "year_to": 1950, "page_size": 100})).json()
    assert all(1900 <= i["year"] <= 1950 for i in yf["items"])

    # сортування за назвою
    t = (await client.get("/api/artworks", params={"sort": "title", "page_size": 100})).json()
    titles = [i["title"] for i in t["items"]]
    assert titles == sorted(titles)


async def test_empty_result_and_validation_errors(make_client):
    client, c = await make_client()
    await fill(c, 10)

    empty = (await client.get("/api/artworks", params={"style": "Неіснуючийстиль"})).json()
    assert empty["items"] == [] and empty["total"] == 0 and empty["total_pages"] == 0

    r = await client.get("/api/artworks", params={"year_from": 2000, "year_to": 1900})
    assert r.status_code == 400 and "year_from" in r.json()["detail"]
    assert (await client.get("/api/artworks", params={"sort": "bogus"})).status_code == 422
    assert (await client.get("/api/artworks", params={"page": 0})).status_code == 422
    assert (await client.get("/api/artworks", params={"page_size": 1000})).status_code == 422
    assert (await client.get("/api/search")).status_code == 422  # q обов'язковий
    deep = await client.get("/api/search", params={"q": "полотно", "page": 200, "page_size": 100})
    assert deep.status_code == 400  # глибша за ліміт Elasticsearch (10000)


async def test_search_positive_and_negative_with_marker(make_client):
    client, c = await make_client()
    arts = await fill(c, 30)
    marker = "унікальниймаркер777"
    arts[3] = arts[3].model_copy(update={"description": f"{marker} у тексті"})
    await c.writer.write_batch([arts[3]])

    ok = await client.get("/api/search", params={"q": marker})
    assert ok.status_code == 200 and ok.json()["total"] == 1
    item = ok.json()["items"][0]
    assert item["id"] == arts[3].id and "<mark>" in item["snippets"][0] and item["title"]

    none = await client.get("/api/search", params={"q": "неіснуючиймаркер999"})
    assert none.status_code == 200 and none.json()["items"] == [] and none.json()["total"] == 0

    # q у /api/artworks працює як пошук; фільтр застосовується і до пошуку
    via_catalog = (await client.get("/api/artworks", params={"q": marker})).json()
    assert via_catalog["total"] == 1
    filtered = (await client.get("/api/search", params={"q": marker, "style": "Неіснуючийстиль"})).json()
    assert filtered["total"] == 0


async def test_artist_museum_recommendations_and_404(make_client):
    client, c = await make_client()
    arts = await fill(c, 80)
    a = arts[0]

    art = await client.get(f"/api/artworks/{a.id}")
    assert art.status_code == 200 and art.json()["id"] == a.id
    assert (await client.get("/api/artworks/nonexistent")).status_code == 404

    artist = await client.get(f"/api/artists/{a.artist_id}")
    assert artist.status_code == 200 and artist.json()["name"] == a.artist_name
    assert (await client.get("/api/artists/zzz")).status_code == 404

    works = (await client.get(f"/api/artists/{a.artist_id}/artworks", params={"page_size": 100})).json()
    assert works["total"] == sum(1 for x in arts if x.artist_id == a.artist_id)
    titles = [i["title"] for i in works["items"]]
    assert titles == sorted(titles) and all(i["artist_id"] == a.artist_id for i in works["items"])

    m = (await client.get(f"/api/museums/{a.museum_id}/artworks")).json()
    assert m["total"] >= 1 and all(i["museum_id"] == a.museum_id for i in m["items"])
    assert (await client.get("/api/museums/zzz/artworks")).status_code == 404

    rec = await client.get(f"/api/artworks/{a.id}/recommendations", params={"limit": 5})
    items = rec.json()["items"]
    assert rec.status_code == 200 and 0 < len(items) <= 5 and all(i["id"] != a.id for i in items)
    assert (await client.get("/api/artworks/nonexistent/recommendations")).status_code == 404


async def test_crud_and_duplicate_id(make_client):
    client, c = await make_client()
    body = {"title": "Тестова картина", "year": 1890, "style": "імпресіонізм", "material": "олія",
            "country": "франція", "description": "унікальнийкрудмаркер", "artist_id": "a001", "museum_id": "m001"}
    r = await client.post("/api/artworks", json=body)
    assert r.status_code == 201
    created = r.json()
    assert created["style"] == "Імпресіонізм" and created["artist_name"] == "Клод Моне"  # нормалізація + імена з довідника
    aid = created["id"]

    assert (await client.get(f"/api/artworks/{aid}")).json()["title"] == "Тестова картина"
    assert (await client.get("/api/search", params={"q": "унікальнийкрудмаркер"})).json()["total"] == 1

    up = await client.put(f"/api/artworks/{aid}", json={"title": "Змінена назва", "year": 1891})
    assert up.status_code == 200 and up.json()["title"] == "Змінена назва" and up.json()["year"] == 1891
    assert (await client.put(f"/api/artworks/{aid}", json={})).status_code == 400
    assert (await client.put("/api/artworks/nonexistent", json={"title": "x"})).status_code == 404

    bad = await client.post("/api/artworks", json={**body, "artist_id": "nope"})
    assert bad.status_code == 400
    assert (await client.post("/api/artworks", json={**body, "year": 99999})).status_code == 422

    # повторний запис тієї ж картини (той самий id) не створює дубль
    before = await c.artworks.count()
    await c.writer.write_batch([c.artworks._data[aid]])
    assert await c.artworks.count() == before

    d = await client.delete(f"/api/artworks/{aid}")
    assert d.status_code == 200 and d.json() == {"deleted": True, "id": aid}
    assert (await client.get(f"/api/artworks/{aid}")).status_code == 404
    assert (await client.get("/api/search", params={"q": "унікальнийкрудмаркер"})).json()["total"] == 0
    assert (await client.delete(f"/api/artworks/{aid}")).status_code == 404


async def test_mongo_unavailable_gives_503_and_stats_still_work(make_client):
    repo = FlakyArtworkRepo()
    client, c = await make_client(artworks=repo)
    await fill(c, 20)
    repo.down = True
    r = await client.get("/api/artworks")
    assert r.status_code == 503 and r.json()["component"] == "mongodb"
    assert (await client.get("/api/artworks/xyz")).status_code == 503
    assert (await client.get("/api/stats")).status_code == 200      # статистика не залежить від БД
    # пошук працює без MongoDB (дані в Elasticsearch)
    assert (await client.get("/api/search", params={"q": "полотно"})).status_code == 200
    repo.down = False


async def test_elasticsearch_unavailable_gives_503_but_catalog_works(make_client):
    search = FlakySearchRepo()
    client, c = await make_client(search=search)
    await fill(c, 20)
    search.down = True
    r = await client.get("/api/search", params={"q": "полотно"})
    assert r.status_code == 503 and r.json()["component"] == "elasticsearch"
    assert (await client.get("/api/artworks")).status_code == 200   # каталог з MongoDB живий
    search.down = False


async def test_redis_down_does_not_stop_search(make_client):
    cache = FlakyCache()
    client, c = await make_client(cache=cache)
    await fill(c, 20)
    cache.down = True
    r = await client.get("/api/search", params={"q": "полотно"})
    assert r.status_code == 200
    st = (await client.get("/api/stats")).json()
    assert st["storage_mode"] == "memory"


async def test_partial_flag_when_index_is_behind(make_client):
    search = FlakySearchRepo()
    client, c = await make_client(search=search)
    # Не дозволяємо фоновому replay випередити саме цю перевірку partial.
    import asyncio
    for task in c._tasks:
        task.cancel()
    await asyncio.gather(*c._tasks, return_exceptions=True)
    search.down = True
    await fill(c, 10)  # Mongo записано, індексація відкладена на диск
    search.down = False
    r = (await client.get("/api/search", params={"q": "полотно"})).json()
    assert r["partial"] is True and "очікують" in r["warnings"][0]


async def test_cache_hit_with_reordered_words(make_client):
    client, c = await make_client()
    await fill(c, 40)
    await client.get("/api/search", params={"q": "імпресіонізм полотно"})
    await client.get("/api/search", params={"q": "ПОЛОТНО імпресіонізм"})  # інший порядок і регістр = той самий ключ
    s = (await client.get("/api/stats")).json()
    assert s["cache_hits"] == 1 and s["cache_misses"] == 1 and s["cache_hit_rate"] == 0.5


async def test_stats_fields_and_cors(make_client):
    client, c = await make_client()
    s = (await client.get("/api/stats")).json()
    required = ["generator_running", "generator_rate", "configured_rate", "generated", "saved", "failed_batches",
                "queue_size", "queue_capacity", "queue_fill_percent", "write_rps", "read_rps", "stored_in_db",
                "backpressure_active", "retry_count", "pending_records", "mongodb", "elasticsearch", "redis",
                "shards", "cache_hits", "cache_misses", "cache_hit_rate"]
    assert all(k in s for k in required), [k for k in required if k not in s]
    assert s["shards"] is None and s["cache_hit_rate"] is None  # немає даних -> null, а не вигадане значення

    st = (await client.get("/api/system/status")).json()
    assert st["components"]["mongodb"]["status"] == "memory" and "spill" in st

    pre = await client.options("/api/stats", headers={"Origin": "http://localhost:5173",
                                                       "Access-Control-Request-Method": "GET"})
    assert pre.headers["access-control-allow-origin"] == "http://localhost:5173"
    bad = await client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


async def test_reader_and_generator_control(make_client):
    client, c = await make_client()
    await fill(c, 50)
    assert (await client.post("/api/reader/rate", json={"per_second": 200})).json() == {"rate": 200}
    assert (await client.post("/api/reader/rate", json={"per_second": 9999})).json() == {"rate": 500}
    assert (await client.post("/api/reader/start")).json() == {"running": True}
    import asyncio
    await asyncio.sleep(1.2)
    s = (await client.get("/api/stats")).json()
    assert s["reader_running"] and s["read_rps"] > 0 and s["reader_errors"] == 0
    await client.post("/api/reader/stop")


async def test_recent_searches_status_and_reader_is_excluded(make_client):
    client, c = await make_client()
    await fill(c, 30)
    await client.get("/api/search", params={"q": "полотно"})
    await client.get("/api/search", params={"q": "неіснуючеслово777"})
    await c.catalog.search("мазок", __import__("app.domain.filters", fromlist=["Filters"]).Filters(), None, 1, 20, record=False)
    items = (await client.get("/api/search/recent")).json()["items"]
    assert [i["query"] for i in items] == ["неіснуючеслово777", "полотно"]  # новіші першими, запит читача відсутній
    assert items[0]["status"] == "Пусто" and items[0]["total"] == 0
    assert items[1]["status"] == "Знайдено" and items[1]["total"] > 0
