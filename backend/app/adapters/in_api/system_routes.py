from fastapi import APIRouter

from app.adapters.in_api.schemas import RateBody


def build_router(c) -> APIRouter:
    r = APIRouter(prefix="/api", tags=["system"])

    @r.get("/health")
    async def health():
        return {"status": "ok", "storage_mode": c.mode}

    @r.get("/stats", summary="Статистика для UI (раз на секунду); не залежить від доступності БД")
    async def stats():
        return await c.stats()

    @r.get("/system/status", summary="Детальний стан компонентів, шардів, черги, диск-буфера")
    async def system_status():
        return await c.system_status()

    @r.post("/generator/start")
    async def gen_start():
        c.generator.start()
        return {"running": c.generator.running}

    @r.post("/generator/stop")
    async def gen_stop():
        await c.generator.stop()
        return {"running": c.generator.running}

    @r.post("/generator/rate")
    async def gen_rate(body: RateBody):
        return {"rate": c.user_set_rate(body.per_second)}

    @r.post("/reader/start", summary="Запуск фонового читання")
    async def reader_start():
        c.reader.start()
        return {"running": c.reader.running}

    @r.post("/reader/stop")
    async def reader_stop():
        await c.reader.stop()
        return {"running": c.reader.running}

    @r.post("/reader/rate", summary="Швидкість фонового читання, запитів/с")
    async def reader_rate(body: RateBody):
        return {"rate": c.reader.set_rate(body.per_second)}

    return r
