import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel, Field

from app.infra.container import Container
from app.infra.logging_setup import setup_logging

setup_logging()
log = logging.getLogger("app.main")
container = Container()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await container.startup()
    log.info("Система запущена")
    yield
    await container.shutdown()
    log.info("Система зупинена")


app = FastAPI(title="Art Platform", lifespan=lifespan)


class RateBody(BaseModel):
    per_second: int = Field(ge=1, le=100000)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/generator/start")
async def gen_start():
    container.generator.start()
    return {"running": container.generator.running}


@app.post("/api/generator/stop")
async def gen_stop():
    await container.generator.stop()
    return {"running": container.generator.running}


@app.post("/api/generator/rate")
async def gen_rate(body: RateBody):
    return {"rate": container.user_set_rate(body.per_second)}


@app.get("/api/stats")
async def stats():
    p, g = container.pipeline, container.generator
    return {
        "generator_running": g.running,
        "generator_rate": g.rate,
        "generated": g.generated,
        "saved": p.saved,
        "failed_batches": p.failed,
        "queue_size": p.queue_size,
        "queue_fill_percent": round(p.fill_ratio * 100, 1),
        "write_rps": round(p.write_rps(), 1),
        "stored_in_db": await container.artworks.count(),
    }
