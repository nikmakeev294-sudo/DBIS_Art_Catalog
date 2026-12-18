from datetime import datetime, timezone

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Museum(BaseModel):
    id: str
    name: str
    city: str
    country: str


class Artist(BaseModel):
    id: str
    name: str
    country: str
    style: str
    birth_year: int
    death_year: int | None = None
    biography: str


class Artwork(BaseModel):
    id: str
    title: str
    year: int
    style: str
    material: str
    country: str
    description: str
    artist_id: str
    artist_name: str
    museum_id: str
    museum_name: str
    created_at: datetime = Field(default_factory=_now)
