import httpx
import pytest

from app.adapters.generator.factory import make_artwork, reference_data
from app.infra.container import Container
from app.main import create_app


@pytest.fixture
async def make_client(tmp_path):
    """Збирає застосунок (режим memory) з підміненими репозиторіями; повертає (client, container)."""
    contexts = []

    async def factory(**repos):
        container = Container(spill_dir=str(tmp_path), mode="memory", **repos)
        app = create_app(container)
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        contexts.append(ctx)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        return client, container

    yield factory
    for ctx in contexts:
        await ctx.__aexit__(None, None, None)


async def fill(container, n=60):
    """Кладе n згенерованих картин у сховище напряму (як це робить пайплайн)."""
    arts = [make_artwork(i) for i in range(1, n + 1)]
    await container.writer.write_batch(arts)
    return arts
