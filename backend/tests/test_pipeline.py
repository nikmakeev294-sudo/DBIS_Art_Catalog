import asyncio

import pytest

from app.adapters.generator.factory import make_artwork
from app.application.commands.write_service import WriteService
from app.application.pipeline import Pipeline
from app.infra.resilience import ComponentGuard
from app.infra.spill import SpillStore
from tests.fakes import FlakyArtworkRepo, FlakySearchRepo


def guards():
    return (ComponentGuard("mongodb", 0.5, 3, 0.2), ComponentGuard("elasticsearch", 0.5, 3, 0.2))


def make_stack(tmp_path, max_spill=1000, capacity=None):
    repo, search = FlakyArtworkRepo(), FlakySearchRepo()
    spill = SpillStore(str(tmp_path), max_spill)
    mongo, es = guards()
    ws = WriteService(repo, search, spill, mongo, es, attempts=2, base_delay=0.001, max_delay=0.002)
    return repo, search, spill, ws, Pipeline(ws.write_batch, spill, capacity)


async def test_pipeline_saves_everything():
    saved = []

    async def writer(batch):
        saved.extend(batch)

    p = Pipeline(writer)
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 1201)])
    await asyncio.sleep(0.5)
    await p.stop()

    assert p.accepted == 1200 and p.saved == 1200 and len(saved) == 1200
    assert p.queue_size == 0 and p.lost == 0


async def test_graceful_stop_flushes_queue():
    saved = []

    async def slow_writer(batch):
        await asyncio.sleep(0.05)
        saved.extend(batch)

    p = Pipeline(slow_writer)
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 801)])
    await p.stop()  # зупинка одразу, дані в черзі не мають загубитись

    assert len(saved) == 800


async def test_shutdown_with_incomplete_batch_regression():
    """Регресія: 1 елемент уже вилучено з черги в локальну пачку, stop() раніше його губив."""
    saved = []

    async def writer(batch):
        saved.extend(batch)

    p = Pipeline(writer)
    p.start()
    await p.submit([make_artwork(1)])
    await asyncio.sleep(0.05)  # _collect() уже забрав елемент
    await p.stop()

    assert (p.accepted, p.saved, p.queue_size, p.lost) == (1, 1, 0, 0)
    assert len(saved) == 1


async def test_shutdown_during_active_write():
    saved = []
    started = asyncio.Event()

    async def slow_writer(batch):
        started.set()
        await asyncio.sleep(0.3)  # запис триває, коли приходить shutdown
        saved.extend(batch)

    p = Pipeline(slow_writer)
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 11)])
    await started.wait()
    await p.stop()

    assert len(saved) == 10 and p.saved == 10 and p.lost == 0


async def test_write_error_goes_to_disk_not_lost(tmp_path):
    repo, _, spill, _, p = make_stack(tmp_path)
    repo.down = True
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 51)])
    await asyncio.sleep(0.6)
    await p.stop()

    assert p.saved == 0 and p.failed >= 1 and p.lost == 0
    assert spill.pending("primary") == 50
    assert await repo.count() == 0


async def test_shutdown_with_db_down_spills_everything(tmp_path):
    repo, _, spill, _, p = make_stack(tmp_path)
    repo.down = True
    await p.submit([make_artwork(i) for i in range(1, 1501)])  # без запуску батчера: усе в черзі
    await p.stop()

    assert spill.pending("primary") == 1500 and p.lost == 0 and p.queue_size == 0


async def test_recovery_after_db_returns_replays_spill(tmp_path):
    repo, search, spill, ws, p = make_stack(tmp_path)
    repo.down = True
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 101)])
    await asyncio.sleep(0.6)
    assert spill.pending("primary") == 100

    repo.down = False
    await asyncio.sleep(0.3)  # breaker переходить у half_open
    done = await ws.replay()
    await p.stop()

    assert done["primary"] == 100 and spill.pending() == 0
    assert await repo.count() == 100 and len(search._docs) == 100


async def test_duplicate_replay_is_idempotent(tmp_path):
    repo, _, spill, ws, _ = make_stack(tmp_path)
    arts = [make_artwork(i) for i in range(1, 11)]
    await ws.write_batch(arts)
    await ws.write_batch(arts)  # повторний запис тих самих id
    assert await repo.count() == 10


async def test_spill_full_pauses_batcher_and_queue_overflow(tmp_path):
    repo, _, spill, _, p = make_stack(tmp_path, max_spill=100, capacity=300)
    repo.down = True
    p.start()
    submit = asyncio.create_task(p.submit([make_artwork(i) for i in range(1, 2001)]))
    await asyncio.sleep(1.5)

    assert p.spill_full is True
    assert p.queue_size == 300 and not submit.done()  # черга повна: джерело заблоковано
    assert p.is_overloaded and p.lost == 0
    submit.cancel()
    await asyncio.gather(submit, return_exceptions=True)
    await p.stop()
    assert p.lost == 0


async def test_es_down_does_not_block_primary_and_backlog_is_replayed(tmp_path):
    repo, search, spill, ws, p = make_stack(tmp_path)
    search.down = True
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 201)])
    await asyncio.sleep(0.5)
    assert p.saved == 200 and await repo.count() == 200  # Mongo пише, ES лежить
    assert spill.pending("index") == 200

    search.down = False
    await asyncio.sleep(0.3)
    await ws.replay()
    await p.stop()
    assert spill.pending() == 0 and len(search._docs) == 200


async def test_concurrent_writes_do_not_lose_data(tmp_path):
    repo, _, _, ws, _ = make_stack(tmp_path)
    batches = [[make_artwork(b * 100 + i) for i in range(100)] for b in range(20)]
    await asyncio.gather(*(ws.write_batch(b) for b in batches))
    assert await repo.count() == 2000


async def test_retry_is_bounded_and_counted(tmp_path):
    repo, _, _, ws, _ = make_stack(tmp_path)
    repo.down = True
    with pytest.raises(Exception):
        await ws.write_batch([make_artwork(1)])
    assert repo.calls == 2 and ws.retry_count == 1  # attempts=2: одна спроба + один повтор


async def test_breaker_opens_and_stops_hammering_db(tmp_path):
    repo, _, _, ws, _ = make_stack(tmp_path)
    repo.down = True
    for _ in range(6):
        with pytest.raises(Exception):
            await ws.write_batch([make_artwork(1)])
    calls = repo.calls
    with pytest.raises(Exception):
        await ws.write_batch([make_artwork(1)])
    assert ws.mongo.breaker.state == "open" and repo.calls == calls  # відкритий breaker не б'є по БД
