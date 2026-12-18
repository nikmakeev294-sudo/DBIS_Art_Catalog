import hashlib
import random

from app.adapters.generator.data import (
    ARTISTS, KEYWORDS, MATERIALS, MUSEUMS, SENTENCE_TEMPLATES,
)
from app.domain.models import Artwork

_TITLE_ADJ = ["Тиха", "Золота", "Остання", "Таємна", "Ранкова", "Нічна", "Забута", "Світла"]
_TITLE_NOUN = ["соната", "бухта", "тінь", "весна", "гавань", "мрія", "дорога", "осінь", "вежа"]


def make_id(seq: int, run_id: str) -> str:
    """Детермінований id: той самий (run_id, seq) завжди дає той самий id,
    тому повторний запис не створює дублів (ідемпотентність)."""
    return hashlib.sha1(f"{run_id}:{seq}".encode()).hexdigest()[:16]


def make_text(rng: random.Random, sentences: int = 5) -> str:
    parts = []
    for _ in range(sentences):
        tpl = rng.choice(SENTENCE_TEMPLATES)
        k1, k2 = rng.sample(KEYWORDS, 2)
        parts.append(tpl.format(k1=k1, k2=k2))
    return " ".join(parts)


def make_artwork(seq: int, run_id: str = "run1", rng: random.Random | None = None) -> Artwork:
    rng = rng or random.Random()
    artist_id, artist_name, country, style, born, died = rng.choice(ARTISTS)
    museum_id, museum_name, _city, _mcountry = rng.choice(MUSEUMS)
    year = rng.randint(born + 18, died)
    return Artwork(
        id=make_id(seq, run_id),
        title=f"{rng.choice(_TITLE_ADJ)} {rng.choice(_TITLE_NOUN)} №{seq}",
        year=year,
        style=style,
        material=rng.choice(MATERIALS),
        country=country,
        description=make_text(rng),
        artist_id=artist_id,
        artist_name=artist_name,
        museum_id=museum_id,
        museum_name=museum_name,
    )


def reference_data():
    """Довідники (художники, музеї) для колекцій artists / museums із тих самих словників генератора."""
    from app.domain.models import Artist, Museum

    artists = [
        Artist(id=i, name=n, country=c, style=s, birth_year=b, death_year=d,
               biography=f"{n} ({b}-{d}), {c}. Представник напряму: {s}.")
        for i, n, c, s, b, d in ARTISTS
    ]
    museums = [Museum(id=i, name=n, city=city, country=c) for i, n, city, c in MUSEUMS]
    return artists, museums
