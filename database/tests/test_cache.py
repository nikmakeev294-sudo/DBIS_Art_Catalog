import threading
import time

import redis

from artdb.cache import QueryCache, make_client


def test_miss_then_hit(rclient):
    c, calls = QueryCache(rclient, ttl=60), []
    f = lambda: calls.append(1) or {"v": [1, 2]}
    assert c.get_or_compute("k", f) == {"v": [1, 2]}
    assert c.get_or_compute("k", f) == {"v": [1, 2]}
    assert len(calls) == 1
    st = c.stats()
    assert st["hits"] == 1 and st["misses"] == 1 and st["hit_rate"] == 0.5 and st["available"]


def test_empty_result_is_cached_too(rclient):
    c, calls = QueryCache(rclient), []
    f = lambda: calls.append(1) or []
    c.get_or_compute("empty", f); c.get_or_compute("empty", f)
    assert len(calls) == 1


def test_ttl_applied_with_jitter(rclient):
    c = QueryCache(rclient, ttl=100)
    c.set("k", 1)
    ttl = rclient.ttl(c._k(c._version(), "k"))
    assert 85 <= ttl <= 111


def test_ttl_expiry(rclient):
    c = QueryCache(rclient, ttl=1)
    rclient.set(c._k(c._version(), "x"), "1", px=100)
    time.sleep(0.25)
    assert c.get("x") is None


def test_invalidate_all_changes_version(rclient):
    c, calls = QueryCache(rclient), []
    f = lambda: calls.append(1) or "v"
    c.get_or_compute("k", f)
    c.invalidate_all()
    c.get_or_compute("k", f)
    assert len(calls) == 2


def test_single_flight_computes_once(rclient):
    c, calls, results = QueryCache(rclient), [], []

    def slow():
        calls.append(1); time.sleep(0.3); return "ok"
    ts = [threading.Thread(target=lambda: results.append(c.get_or_compute("hot", slow))) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results == ["ok"] * 8
    assert len(calls) == 1
    st = c.stats()
    assert st["misses"] == 1 and st["hits"] == 7        # miss — лише потік, що ходив у «БД»


def test_fail_open_when_redis_down_is_fast():
    c = QueryCache(make_client("redis://127.0.0.1:1/0"))          # порт без Redis
    t0 = time.time()
    assert c.get_or_compute("k", lambda: "from-db") == "from-db"
    assert c.get_or_compute("k", lambda: "from-db") == "from-db"
    st = c.stats()
    assert st["available"] is False and st["breaker"]["state"] == "open"
    assert time.time() - t0 < 3


def test_circuit_breaker_skips_redis_during_cooldown_then_recovers(redis_server):
    c = QueryCache(redis.Redis(**redis_server, decode_responses=True), cooldown=0.3)
    c._fail("simulated outage")
    calls = []
    assert c.get_or_compute("cb", lambda: calls.append(1) or "v") == "v"
    assert c.get_or_compute("cb", lambda: calls.append(1) or "v") == "v"
    assert len(calls) == 2                       # у cooldown кеш не використовується
    time.sleep(0.35)
    c.get_or_compute("cb", lambda: calls.append(1) or "v")
    c.get_or_compute("cb", lambda: calls.append(1) or "v")
    assert len(calls) == 3                       # після cooldown кеш знову працює


def test_compute_error_releases_lock(rclient):
    c = QueryCache(rclient)
    try:
        c.get_or_compute("k", lambda: 1 / 0)
    except ZeroDivisionError:
        pass
    assert c.get_or_compute("k", lambda: "recovered") == "recovered"


def test_invalidate_during_compute_does_not_poison_new_version(rclient):
    c = QueryCache(rclient)
    def compute():
        c.invalidate_all()                       # змінюємо версію, поки значення ще рахується
        return "old"
    assert c.get_or_compute("k", compute) == "old"
    assert c.get("k") is None                    # старе значення не записане під нову версію


def test_lock_is_not_released_by_non_owner(rclient):
    c = QueryCache(rclient, lock_ttl=30, wait_s=0.1)
    ver = c._version()
    lock = c._k(ver, "k") + ":lock"
    def compute():
        rclient.set(lock, "someone-else")        # «чужий» lock замість нашого (наш уже протермінований)
        return "v"
    c.get_or_compute("k", compute)
    assert rclient.get(lock) == "someone-else"   # наш потік його не видалив


def test_waiter_stops_waiting_when_redis_goes_down(rclient):
    c = QueryCache(rclient, wait_s=5.0, cooldown=30)
    rclient.set(c._k(c._version(), "k") + ":lock", "other", ex=30)     # інший потік «рахує»
    threading.Timer(0.2, lambda: c._fail("simulated")).start()
    t0 = time.time()
    assert c.get_or_compute("k", lambda: "db") == "db"
    assert time.time() - t0 < 2


def test_cacheable_predicate_skips_degraded_results(rclient):
    c, calls = QueryCache(rclient), []
    deg = lambda: calls.append(1) or {"items": [], "degraded": True}
    ok = lambda v: not v.get("degraded")
    c.get_or_compute("k", deg, cacheable=ok); c.get_or_compute("k", deg, cacheable=ok)
    assert len(calls) == 2                       # деградовану відповідь не закешовано
    full = lambda: calls.append(1) or {"items": [1], "degraded": False}
    c.get_or_compute("k", full, cacheable=ok); c.get_or_compute("k", full, cacheable=ok)
    assert len(calls) == 3


def test_reset_stats_and_ping(rclient):
    c = QueryCache(rclient)
    c.get_or_compute("k", lambda: 1); c.get_or_compute("k", lambda: 1)
    c.reset_stats()
    assert c.stats()["hits"] == 0 and c.ping_ms() >= 0


def test_datetime_values_are_serialised(rclient):
    from datetime import datetime, timezone
    c = QueryCache(rclient)
    v = c.get_or_compute("dt", lambda: {"at": datetime(2026, 1, 1, tzinfo=timezone.utc)})
    assert c.get("dt") == {"at": "2026-01-01 00:00:00+00:00"} and "at" in v
