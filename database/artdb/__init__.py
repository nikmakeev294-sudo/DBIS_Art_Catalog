"""artdb — шар сховищ (Артем): MongoDB (шардінг + реплікація), Elasticsearch (пошук), Redis (кеш).

Синхронний API. Головний вхід:  from artdb import ArtCatalog, Settings, ServiceUnavailable
"""
from .catalog import ArtCatalog, ServiceUnavailable
from .config import Settings

__all__ = ["ArtCatalog", "ServiceUnavailable", "Settings"]
