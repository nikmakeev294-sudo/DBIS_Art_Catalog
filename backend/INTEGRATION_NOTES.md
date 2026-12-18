# Backend — виправлення інтеграції з інфраструктурою Артема

Застосувати поверх останнього backend-update.zip. Не чіпати .venv, .env, logs, spill.
Frontend та REST-контракт не змінено. Режим memory збережено.

- Mongo: поля *_lc в записі та update, фільтри і schema ARTWORK_INDEXES/TEXT_INDEX узгоджено з database/artdb. Однакові назви та ключі індексів.
- ES: мапінг копіює канонічний database/infra/es/artworks_index.json; id у _source і _id, id при розборі без подвійної передачі, stable sort, точний total, пошук за музеєм, нормалізований текст і фільтри. Немає індексу = помилка, а не порожній результат. Неекранований fallback title_html виправлено.
- Redis: унікальний простір ключів процесу, щоб після перезапуску не читати старі відповіді.
- Моніторинг: репліки за connPoolStats, якщо інформація доступна.
- Конфіг: ART_MONGO_DB/MONGO_DB, ART_ES_INDEX/ES_INDEX, ART_ES_ANALYZER/ES_ANALYZER.
- Нові регресійні тести; усунуто race в тесті partial (фоновий replay міг випередити перевірку).

На середовищі перевірки: 48 passed / 2 skipped (живий кластер і fakeredis, який не вдалося завантажити). Раніше перевірені memory-API тести пройшли. Реальна топологія ще НЕ перевірена.
Прямо перед стартом real переконатись, що кластер ініціалізовано і Elasticsearch та Redis відповідають.
Lite використовує один mongos, full два, а spill має бути окремим для кожного профілю.

PowerShell (з backend, після запуску та ініціалізації lite):
```powershell
$env:ART_STORAGE_MODE = "real"
$env:ART_MONGO_URI = "mongodb://127.0.0.1:27017"
$env:ART_ES_URL = "http://127.0.0.1:9200"
$env:ART_REDIS_URL = "redis://127.0.0.1:6379/0"
$env:ART_SPILL_DIR = "spill-lite"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Для full після зупинки lite: ART_MONGO_URI=mongodb://127.0.0.1:27017,127.0.0.1:27018 та ART_SPILL_DIR=spill-full.
Не використовувати один spill між режимами, оскільки replay може перенести дані в інший кластер.
Прямі зміни через CLI ArtCatalog та FastAPI не запускати паралельно: у них різні простори кешу й незалежні механізми відновлення. Для UI джерело запису — FastAPI.
