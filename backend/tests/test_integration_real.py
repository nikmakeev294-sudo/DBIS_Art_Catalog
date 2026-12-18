"""Перевірки з РЕАЛЬНИМИ сервісами (MongoDB-кластер, Elasticsearch, Redis).
Не запускаються за замовчуванням. Запуск: ART_STORAGE_MODE=real RUN_INTEGRATION=1 pytest -m integration"""
import os

import pytest

from app.adapters.generator.factory import make_artwork, reference_data
from app.domain.filters import Filters

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.getenv("RUN_INTEGRATION") != "1", reason="потрібні живі сервіси")]


async def test_real_write_search_and_cache(tmp_path):
    from app.infra.container import Container
    c = Container(spill_dir=str(tmp_path), mode="real")
    await c._bootstrap()
    try:
        marker = "маркеринтеграції" + os.urandom(3).hex()
        art = make_artwork(1, run_id=marker).model_copy(update={"description": marker})
        await c.writer.write_batch([art])
        assert (await c.artworks.get_by_id(art.id)).description == marker
        import asyncio
        await asyncio.sleep(1.5)  # refresh Elasticsearch
        res = await c.catalog.search(marker, Filters(), None, 1, 20)
        assert res["total"] == 1
        res2 = await c.catalog.search(marker, Filters(), None, 1, 20)
        assert c.cache.stats()["hits"] >= 1 and res2["total"] == 1
        miss = await c.catalog.search("неіснуючиймаркер" + marker, Filters(), None, 1, 20)
        assert miss["total"] == 0
        assert (await c.artworks.shard_stats()) is not None
    finally:
        await c.shutdown()
