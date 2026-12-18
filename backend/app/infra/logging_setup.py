import logging
import logging.config
import time
from pathlib import Path

import yaml

from app.infra.config import settings
from app.infra.log_buffer import LOG_BUFFER


def setup_logging() -> None:
    logging.Formatter.converter = time.gmtime  # час у логах (консоль і файл) - UTC
    Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
    config_file = Path(settings.log_config_path)
    if config_file.exists():
        with config_file.open(encoding="utf-8") as f:
            logging.config.dictConfig(yaml.safe_load(f))
    else:
        logging.basicConfig(level=logging.INFO)
        logging.getLogger(__name__).warning(
            "Файл %s не знайдено, використано базові налаштування", config_file)
    if not LOG_BUFFER.loaded:  # один раз: підвантажити хвіст файлу, щоб логи пережили перезапуск
        LOG_BUFFER.load_file(Path(settings.log_dir) / "app.log")
    app_logger = logging.getLogger("app")
    if LOG_BUFFER not in app_logger.handlers:
        app_logger.addHandler(LOG_BUFFER)
