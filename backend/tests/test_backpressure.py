import asyncio

from app.adapters.generator.factory import make_artwork
from app.infra.container import Container


async def test_backpressure_slows_generator_and_restores_rate(tmp_path):
    c = Container(spill_dir=str(tmp_path), mode="memory")
    c.pipeline.capacity = 100                       # маленька черга, щоб швидко заповнити
    c.pipeline._queue = asyncio.Queue(maxsize=100)
    c.user_set_rate(1000)
    for i in range(90):
        c.pipeline._queue.put_nowait(make_artwork(i))  # 90% заповнення (поріг 80%)
    assert c.pipeline.is_overloaded

    c.backpressure_tick()
    assert c.backpressure_active and c.generator.rate == 500   # швидкість знижено вдвічі
    c._last_throttle -= 2                                       # минула секунда: наступне зниження
    c.backpressure_tick()
    assert c.generator.rate == 250

    while c.pipeline._queue.qsize() > 10:                       # черга розвантажилась (<30%)
        c.pipeline._queue.get_nowait()
    c.backpressure_tick()
    assert not c.backpressure_active and c.generator.rate == 1000  # швидкість відновлено
    stats = await c.stats()
    assert stats["configured_rate"] == 1000 and stats["backpressure_active"] is False


async def test_user_rate_change_resets_backpressure(tmp_path):
    c = Container(spill_dir=str(tmp_path), mode="memory")
    c._throttled = True
    c.user_set_rate(300)
    assert not c.backpressure_active and c.generator.rate == 300
