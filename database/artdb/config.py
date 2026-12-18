"""Налаштування шару БД. Значення читаються в момент створення Settings() (тести можуть змінювати os.environ).

Порядок: змінна середовища → файл .env у корені репозиторію (зручно для Windows PowerShell, де немає `source .env`)
→ значення за замовчуванням. Шлях до .env можна змінити змінною ARTDB_ENV_FILE.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _dotenv() -> dict:
    path = Path(os.getenv("ARTDB_ENV_FILE", _REPO_ROOT / ".env"))
    out = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _get(name: str, default: str) -> str:
    return os.getenv(name) or _dotenv().get(name) or default


def _env(name, default, cast=str):
    return field(default_factory=lambda: cast(_get(name, default)))


@dataclass(frozen=True)
class Settings:
    mongo_uri: str = _env("MONGO_URI", "mongodb://localhost:27017,localhost:27018")   # два mongos (у lite — один)
    mongo_db: str = _env("MONGO_DB", "art_catalog")
    mongo_read_timeout_s: float = _env("MONGO_READ_TIMEOUT_S", "2", float)     # межа очікування читання
    mongo_write_timeout_s: float = _env("MONGO_WRITE_TIMEOUT_S", "20", float)  # переживає перевибори primary (~10–12 с)
    es_url: str = _env("ES_URL", "http://localhost:9200")
    es_index: str = _env("ES_INDEX", "artworks")
    es_analyzer: str = _env("ES_ANALYZER", "ukrainian")          # "standard", якщо образ без плагіна analysis-ukrainian
    es_timeout_s: float = _env("ES_TIMEOUT_S", "2", float)
    redis_url: str = _env("REDIS_URL", "redis://localhost:6379/0")
    cache_ttl: int = _env("CACHE_TTL", "60", int)
    breaker_cooldown_s: float = _env("BREAKER_COOLDOWN_S", "5", float)
