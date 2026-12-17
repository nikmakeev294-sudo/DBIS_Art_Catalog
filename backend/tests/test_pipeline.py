import asyncio

from app.adapters.generator.factory import make_artwork
from app.application.pipeline import Pipeline


async def test_pipeline_saves_everything():
    saved = []

    async def writer(batch):
        saved.extend(batch)

    p = Pipeline(writer)
    p.start()
    await p.submit([make_artwork(i) for i in range(1, 1201)])
    await asyncio.sleep(0.5)
    await p.stop()

    assert p.accepted == 1200
    assert len(saved) == 1200
    assert p.saved == 1200
    assert p.queue_size == 0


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
