from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Змінні з префіксом ART_ або з .env (backend/.env чи кореневий .env Артема).
    model_config = SettingsConfigDict(
        env_prefix="ART_", env_file=(".env", "../.env"), extra="ignore"
    )

    app_name: str = "art-platform"
    log_config_path: str = "logging.yaml"
    log_dir: str = "logs"
    log_buffer_size: int = 2000  # скільки останніх записів лога тримати для GET /api/logs

    # Режим сховища: "memory" (розробка/тести) або "real" (Mongo + Elasticsearch + Redis).
    # Автоматичного переходу на memory при падінні БД НЕМАЄ.
    storage_mode: Literal["memory", "real"] = "memory"

    # Підключення (адреси спільні з .env Артема: MONGO_URI, ES_URL, REDIS_URL)
    mongo_uri: str = Field(
        "mongodb://localhost:27017,localhost:27018",
        validation_alias=AliasChoices("ART_MONGO_URI", "MONGO_URI"),
    )
    es_url: str = Field("http://localhost:9200", validation_alias=AliasChoices("ART_ES_URL", "ES_URL"))
    redis_url: str = Field(
        "redis://localhost:6379/0", validation_alias=AliasChoices("ART_REDIS_URL", "REDIS_URL")
    )

    # Узгоджені назви (тільки ART_*, щоб не конфліктувати з тимчасовими bookstore/books в .env Артема)
    mongo_db: str = Field("art_catalog", validation_alias=AliasChoices("ART_MONGO_DB", "MONGO_DB"))
    mongo_artworks: str = "artworks"
    mongo_artists: str = "artists"
    mongo_museums: str = "museums"
    es_index: str = Field("artworks", validation_alias=AliasChoices("ART_ES_INDEX", "ES_INDEX"))
    es_analyzer: Literal["ukrainian", "standard"] = Field("ukrainian", validation_alias=AliasChoices("ART_ES_ANALYZER", "ES_ANALYZER"))
    es_mapping_path: str = ""  # шлях до JSON-мапінгу Артема; порожньо = вбудований
    cache_ttl: int = 30  # секунд

    # Генератор (документів на секунду)
    generator_default_rate: int = 100
    generator_min_rate: int = 10
    generator_max_rate: int = 5000

    # Читання у фоновому режимі (shadow reader), запитів на секунду
    reader_default_rate: int = 10
    reader_max_rate: int = 500

    # Черга і батчинг
    queue_max_size: int = 50_000
    batch_size: int = 500
    batch_max_wait_ms: int = 200
    backpressure_high_watermark: float = 0.8
    backpressure_low_watermark: float = 0.3

    # Відмовостійкість
    read_timeout_s: float = 3.0
    write_timeout_s: float = 10.0
    retry_attempts: int = 3
    retry_base_delay_s: float = 0.2
    retry_max_delay_s: float = 2.0
    breaker_failures: int = 5
    breaker_reset_s: float = 10.0
    maintenance_interval_s: float = 3.0

    # Диск-буфер для незаписаних даних
    spill_dir: str = "spill"
    spill_max_records: int = 200_000

    # Каталог / пошук
    default_page_size: int = 20
    max_page_size: int = 100
    es_max_window: int = 10_000  # ліміт Elasticsearch: page * page_size

    # CORS для фронтенду (Vite: 5173)
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]


settings = Settings()
