import asyncio

import httpx

from app.main import app, container


async def test_api_health_rate_and_stats():
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            assert (await c.get("/api/health")).json() == {"status": "ok"}

            r = await c.post("/api/generator/rate", json={"per_second": 500})
            assert r.json() == {"rate": 500}
            # значення поза межами обмежується
            assert (await c.post("/api/generator/rate", json={"per_second": 3})).json() == {"rate": 10}
            assert (await c.post("/api/generator/rate", json={"per_second": 9000})).json() == {"rate": 5000}
            # невалідне тіло -> 422
            assert (await c.post("/api/generator/rate", json={"per_second": 0})).status_code == 422

            await c.post("/api/generator/rate", json={"per_second": 500})
            assert (await c.post("/api/generator/start")).json() == {"running": True}
            await asyncio.sleep(1.5)
            s = (await c.get("/api/stats")).json()
            assert s["generator_running"] is True
            assert s["generated"] > 0 and s["saved"] > 0 and s["stored_in_db"] > 0

            assert (await c.post("/api/generator/stop")).json() == {"running": False}
    assert container.pipeline.failed == 0
