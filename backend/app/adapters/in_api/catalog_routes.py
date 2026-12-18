from fastapi import APIRouter, Depends, HTTPException, Query

from app.adapters.in_api.schemas import ArtworkCreate, ArtworkUpdate, Page, SortField
from app.domain.filters import Filters, InvalidQuery, canon
from app.domain.models import Artist, Artwork
from app.infra.config import settings


def pager(page: int = Query(1, ge=1),
          page_size: int = Query(settings.default_page_size, ge=1, le=settings.max_page_size)):
    return page, page_size


def filters_from(style: str | None = None, material: str | None = None, country: str | None = None,
                 year_from: int | None = None, year_to: int | None = None) -> Filters:
    return Filters.make(style, material, country, year_from, year_to)


def not_found(what: str, _id: str) -> HTTPException:
    return HTTPException(404, f"{what} не знайдено: {_id}")


def build_router(c) -> APIRouter:
    r = APIRouter(prefix="/api", tags=["catalog"])
    page_kw = dict(response_model=Page, response_model_exclude_none=True)

    @r.get("/artworks", **page_kw, summary="Каталог; з параметром q працює як повнотекстовий пошук")
    async def list_artworks(q: str | None = Query(None, max_length=200), f: Filters = Depends(filters_from),
                            sort: SortField | None = None, pg=Depends(pager)):
        return await c.catalog.list_artworks(q, f, sort, *pg)

    @r.get("/search", **page_kw, summary="Повнотекстовий пошук (Elasticsearch + кеш Redis)")
    async def search(q: str = Query(..., min_length=1, max_length=200), f: Filters = Depends(filters_from),
                     sort: SortField | None = None, pg=Depends(pager)):
        return await c.catalog.search(q, f, sort, *pg)

    @r.get("/search/recent", summary="Останні пошукові запити зі статусом Знайдено / Пусто")
    async def recent_searches(limit: int = Query(20, ge=1, le=50)):
        return {"items": c.catalog.recent_searches(limit)}

    @r.get("/artworks/{artwork_id}", response_model=Artwork)
    async def get_artwork(artwork_id: str):
        item = await c.catalog.get_artwork(artwork_id)
        if item is None:
            raise not_found("Твір", artwork_id)
        return item

    @r.get("/artworks/{artwork_id}/recommendations", **page_kw,
           summary="Рекомендації: той самий художник, потім той самий стиль")
    async def recommendations(artwork_id: str, limit: int = Query(5, ge=1, le=50)):
        res = await c.catalog.recommendations(artwork_id, limit)
        if res is None:
            raise not_found("Твір", artwork_id)
        return res

    @r.get("/artists/{artist_id}", response_model=Artist)
    async def get_artist(artist_id: str):
        artist = await c.catalog.get_artist(artist_id)
        if artist is None:
            raise not_found("Художника", artist_id)
        return artist

    @r.get("/artists/{artist_id}/artworks", **page_kw, summary="Твори художника (за назвою)")
    async def artist_artworks(artist_id: str, pg=Depends(pager)):
        res = await c.catalog.artist_artworks(artist_id, *pg)
        if res is None:
            raise not_found("Художника", artist_id)
        return res

    @r.get("/museums/{museum_id}/artworks", **page_kw, summary="Твори музею (за назвою)")
    async def museum_artworks(museum_id: str, pg=Depends(pager)):
        res = await c.catalog.museum_artworks(museum_id, *pg)
        if res is None:
            raise not_found("Музей", museum_id)
        return res

    # --- CRUD ---
    @r.post("/artworks", response_model=Artwork, status_code=201)
    async def create_artwork(body: ArtworkCreate):
        artist, museum = await c.catalog.resolve_refs(body.artist_id, body.museum_id)
        art = Artwork(id=c.writer.new_id(), title=body.title.strip(), year=body.year, style=canon(body.style),
                      material=canon(body.material), country=canon(body.country), description=body.description,
                      artist_id=artist.id, artist_name=artist.name, museum_id=museum.id, museum_name=museum.name)
        created = await c.writer.create(art)
        c.catalog.invalidate_cache()
        return created

    @r.put("/artworks/{artwork_id}", response_model=Artwork, summary="Часткове оновлення полів твору")
    async def update_artwork(artwork_id: str, body: ArtworkUpdate):
        fields = body.model_dump(exclude_unset=True, exclude_none=True)
        if not fields:
            raise InvalidQuery("Не вказано жодного поля для оновлення")
        for name in ("style", "material", "country"):
            if name in fields:
                fields[name] = canon(fields[name])
        art = await c.writer.update(artwork_id, fields)
        c.catalog.invalidate_cache()
        if art is None:
            raise not_found("Твір", artwork_id)
        return art

    @r.delete("/artworks/{artwork_id}")
    async def delete_artwork(artwork_id: str):
        deleted = await c.writer.delete(artwork_id)
        c.catalog.invalidate_cache()
        if not deleted:
            raise not_found("Твір", artwork_id)
        return {"deleted": True, "id": artwork_id}

    return r
