import logging
import uuid

from app.infra.log_buffer import LogBuffer, sanitize


async def test_logs_filter_search_and_level(make_client):
    client, _ = await make_client()
    log = logging.getLogger("app.test_logs")
    m = uuid.uuid4().hex[:8]  # унікальний маркер: лог-файл зберігається між запусками
    await client.post("/api/logs/level", json={"level": "DEBUG"})
    log.debug(f"debug-{m}")
    log.info(f"info-{m}")
    log.error(f"error-{m}")

    r = (await client.get("/api/logs", params={"q": m, "limit": 50})).json()
    assert r["level"] == "DEBUG" and {e["level"] for e in r["items"]} == {"DEBUG", "INFO", "ERROR"}
    only = (await client.get("/api/logs", params={"q": m, "level": "ERROR"})).json()["items"]
    assert len(only) == 1 and only[0]["level"] == "ERROR" and only[0]["source"] == "test_logs"
    assert set(only[0]) == {"timestamp", "level", "source", "message"} and only[0]["timestamp"].endswith("Z")

    assert (await client.post("/api/logs/level", json={"level": "INFO"})).json() == {"level": "INFO"}
    log.debug(f"hidden-{m}")
    after = (await client.get("/api/logs", params={"q": f"hidden-{m}"})).json()["items"]
    assert after == []
    assert (await client.post("/api/logs/level", json={"level": "TRACE"})).status_code == 422


def test_secrets_are_masked():
    assert "s3cret" not in sanitize("connect password=s3cret ok")
    assert "hunter2" not in sanitize("mongodb://admin:hunter2@host:27017/db")
    assert "abc123" not in sanitize("token: abc123")


async def test_stream_buffer_receives_new_entries():
    buf = LogBuffer(10)
    logger = logging.getLogger("app.stream_test")
    logger.addHandler(buf)
    logger.setLevel(logging.INFO)
    q = buf.subscribe()
    logger.info("новий запис")
    import asyncio
    entry = await asyncio.wait_for(q.get(), 1)
    assert entry["message"] == "новий запис" and entry["level"] == "INFO"
    buf.unsubscribe(q)
    logger.removeHandler(buf)


def test_buffer_loads_tail_of_log_file(tmp_path):
    f = tmp_path / "app.log"
    f.write_text("2026-12-17 21:00:00,123 | INFO    | app.pipeline | Збережено 100 документів\n"
                 "Traceback (most recent call last):\n"
                 "2026-12-17 21:00:01,000 | ERROR   | app.mongo | збій\n", encoding="utf-8")
    buf = LogBuffer(10)
    assert buf.load_file(f) == 2  # рядок трейсбеку пропущено
    e = buf.entries[0]
    assert e == {"timestamp": "2026-12-17T21:00:00.123Z", "level": "INFO",
                 "source": "pipeline", "message": "Збережено 100 документів"}
