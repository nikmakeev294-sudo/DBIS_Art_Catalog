from bookdb.config import Settings


def test_settings_read_env_at_construction(monkeypatch):
    monkeypatch.setenv("ES_INDEX", "books_x")
    monkeypatch.setenv("CACHE_TTL", "42")
    s = Settings()
    assert s.es_index == "books_x" and s.cache_ttl == 42
    monkeypatch.setenv("ES_INDEX", "books_y")
    assert Settings().es_index == "books_y"
