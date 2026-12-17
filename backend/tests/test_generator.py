import asyncio

from app.adapters.generator.generator import Generator


async def _measure(gen: Generator, seconds: float) -> int:
    before = gen.generated
    await asyncio.sleep(seconds)
    return gen.generated - before


async def test_rate_is_respected_and_changeable():
    received = []

    async def sink(batch):
        received.extend(batch)

    gen = Generator(sink)
    gen.set_rate(200)
    gen.start()
    n1 = await _measure(gen, 1.5)
    gen.set_rate(1000)
    n2 = await _measure(gen, 1.5)
    await gen.stop()

    assert 200 * 1.5 * 0.6 < n1 < 200 * 1.5 * 1.4
    assert n2 > n1 * 2
    assert len(received) == gen.generated
    assert not gen.running
