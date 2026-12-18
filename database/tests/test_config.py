from artdb.config import Settings


def test_settings_read_env_at_construction(monkeypatch, tmp_path):
    monkeypatch.setenv("ARTDB_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("ES_INDEX", "artworks_x")
    monkeypatch.setenv("CACHE_TTL", "42")
    s = Settings()
    assert s.es_index == "artworks_x" and s.cache_ttl == 42
    monkeypatch.setenv("ES_INDEX", "artworks_y")
    assert Settings().es_index == "artworks_y"


def test_defaults_match_agreed_names(monkeypatch, tmp_path):
    monkeypatch.setenv("ARTDB_ENV_FILE", str(tmp_path / "none.env"))
    for k in ("MONGO_DB", "ES_INDEX", "ES_ANALYZER"):
        monkeypatch.delenv(k, raising=False)
    s = Settings()
    assert (s.mongo_db, s.es_index, s.es_analyzer) == ("art_catalog", "artworks", "ukrainian")


def test_dotenv_file_used_when_env_missing(monkeypatch, tmp_path):
    """Windows PowerShell: змінні можна просто покласти в .env у корені репозиторію."""
    f = tmp_path / ".env"
    f.write_text("# коментар\nMONGO_DB=from_file\nREDIS_URL='redis://x:1/0'\n", encoding="utf-8")
    monkeypatch.setenv("ARTDB_ENV_FILE", str(f))
    monkeypatch.delenv("MONGO_DB", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    s = Settings()
    assert s.mongo_db == "from_file" and s.redis_url == "redis://x:1/0"
    monkeypatch.setenv("MONGO_DB", "from_env")              # змінна середовища важливіша за файл
    assert Settings().mongo_db == "from_env"
