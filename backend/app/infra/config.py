from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ART_", env_file=".env", extra="ignore")

    app_name: str = "art-platform"
    log_config_path: str = "logging.yaml"
    log_dir: str = "logs"

    # Генератор (документів на секунду)
    generator_default_rate: int = 100
    generator_min_rate: int = 10
    generator_max_rate: int = 5000

    # Читання у фоновому режимі (shadow reader)
    reader_default_rate: int = 10
    reader_max_rate: int = 500

    # Черга і батчинг
    queue_max_size: int = 50_000
    batch_size: int = 500
    batch_max_wait_ms: int = 200
    backpressure_high_watermark: float = 0.8

    # Буфер на диск, якщо черга переповнилась
    spill_dir: str = "spill"


settings = Settings()
