from typing import Literal

from pydantic import BaseModel, Field

from app.domain.models import Artwork

SortField = Literal["year", "-year", "title", "-title"]


class ArtworkHit(Artwork):
    """Artwork; у результатах пошуку додатково snippets і title_html (<mark> для підсвітки, HTML екранований)."""
    snippets: list[str] | None = None
    title_html: str | None = None


class Page(BaseModel):
    items: list[ArtworkHit]
    total: int
    page: int
    page_size: int
    total_pages: int
    partial: bool = False
    warnings: list[str] = []


class ArtworkCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    year: int = Field(ge=-3000, le=2100)
    style: str = Field(min_length=1)
    material: str = Field(min_length=1)
    country: str = Field(min_length=1)
    description: str = ""
    artist_id: str
    museum_id: str


class ArtworkUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    year: int | None = Field(None, ge=-3000, le=2100)
    style: str | None = Field(None, min_length=1)
    material: str | None = Field(None, min_length=1)
    country: str | None = Field(None, min_length=1)
    description: str | None = None


class RateBody(BaseModel):
    per_second: int = Field(ge=1, le=100000)


class LevelBody(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
