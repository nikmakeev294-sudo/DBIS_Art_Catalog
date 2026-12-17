import logging
import logging.config
from pathlib import Path

import yaml

from app.infra.config import settings


def setup_logging() -> None:
    Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
    config_file = Path(settings.log_config_path)
    if not config_file.exists():
        logging.basicConfig(level=logging.INFO)
        logging.getLogger(__name__).warning(
            "Файл %s не знайдено, використано базові налаштування", config_file
        )
        return
    with config_file.open(encoding="utf-8") as f:
        logging.config.dictConfig(yaml.safe_load(f))
