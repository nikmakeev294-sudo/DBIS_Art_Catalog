import json
import logging

from fastapi import APIRouter, Query
from sse_starlette.sse import EventSourceResponse

from app.adapters.in_api.schemas import LevelBody
from app.infra.log_buffer import LOG_BUFFER, matches

router = APIRouter(prefix="/api", tags=["logs"])


def _levels(level: str | None) -> set[str] | None:
    """level: один або кілька рівнів через кому: WARNING,ERROR. Порожньо = усі."""
    return {x.strip().upper() for x in level.split(",") if x.strip()} if level else None


@router.get("/logs", summary="Останні записи логу з фільтрами")
async def get_logs(level: str | None = None, q: str | None = Query(None, max_length=100),
                   limit: int = Query(200, ge=1, le=2000)):
    items = LOG_BUFFER.query(_levels(level), q, limit)
    return {"level": logging.getLevelName(logging.getLogger("app").level), "total": len(items), "items": items}


@router.get("/logs/stream", summary="SSE-потік нових записів логу")
async def stream_logs(level: str | None = None, q: str | None = Query(None, max_length=100)):
    queue, levels = LOG_BUFFER.subscribe(), _levels(level)

    async def events():
        try:
            while True:
                entry = await queue.get()
                if matches(entry, levels, q):
                    yield {"data": json.dumps(entry, ensure_ascii=False)}
        finally:
            LOG_BUFFER.unsubscribe(queue)

    return EventSourceResponse(events())


@router.post("/logs/level", summary="Змінити рівень логування без перезапуску")
async def set_level(body: LevelBody):
    logging.getLogger("app").setLevel(body.level)
    logging.getLogger("app.main").warning("Рівень логування змінено на %s", body.level)
    return {"level": body.level}
