import os
from dataclasses import dataclass, field


def _env(name, default):
    return field(default_factory=lambda: os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    """Значення читаються в момент створення Settings(), тому тести можуть змінювати os.environ."""
    mongo_uri: str = _env("MONGO_URI", "mongodb://localhost:27017,localhost:27018")  # два mongos
    mongo_db: str = _env("MONGO_DB", "bookstore")
    es_url: str = _env("ES_URL", "http://localhost:9200")
    es_index: str = _env("ES_INDEX", "books")
    redis_url: str = _env("REDIS_URL", "redis://localhost:6379/0")
    cache_ttl: int = field(default_factory=lambda: int(os.getenv("CACHE_TTL", "300")))
