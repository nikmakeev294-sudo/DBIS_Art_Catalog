# Артотека — DBIS Art Catalog

Курсова робота з дисципліни «Бази даних та інформаційні системи».
Варіант 12 — «Витвори мистецтва та художники».

## Команда КМ-41

- Макєєв Микола — frontend.
- Саржевський Арсеній — backend.
- Столяров Артем — database.

## Технології

React, Vite, Python, FastAPI, asyncio, MongoDB, Elasticsearch,
Redis, Docker Compose.

## Запуск

Потрібні Python, Node.js, npm та Docker Desktop.

### 1. Бази даних

З кореня репозиторію:

    Copy-Item .env.example .env
    Set-Location database
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    docker compose --env-file ..\.env -f .\infra\docker-compose.yml -p art-catalog-lite --profile lite up -d --build
    $env:MONGO_URI = "mongodb://127.0.0.1:27017"
    .\.venv\Scripts\python.exe -m scripts.cluster init --mode lite

### 2. Backend

У новому терміналі з кореня репозиторію:

    Set-Location backend
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    $env:ART_STORAGE_MODE = "real"
    $env:ART_MONGO_URI = "mongodb://127.0.0.1:27017"
    $env:ART_ES_URL = "http://127.0.0.1:9200"
    $env:ART_REDIS_URL = "redis://127.0.0.1:6379/0"
    $env:ART_SPILL_DIR = "spill-lite"
    .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

### 3. Frontend

У новому терміналі з кореня репозиторію:

    Set-Location frontend
    npm.cmd ci
    $env:VITE_DATA_MODE = "live"
    $env:VITE_LOG_SSE = "true"
    npm.cmd run dev

- UI: http://127.0.0.1:5173/
- Swagger: http://127.0.0.1:8000/docs

### Профілі MongoDB

- lite — три шарди, сім контейнерів.
- full — три шарди по три вузли, 16 контейнерів.

Профілі запускати окремо. Для full використовувати
art-catalog-full, --profile full, --mode full, URI з портами
27017 і 27018 та ART_SPILL_DIR=spill-full.

## Результати перевірки

- Lite: 155 128 документів, відновлення після відмов без втрат.
- Full: 3 530 документів, автоматичні перевибори Primary.
- Locust: 235 запитів, 0% помилок, 20,83 зап/с,
  середня затримка 54,64 мс, P95 — 110 мс.

Показники отримано під час локальних тестів і не є
максимальною пропускною здатністю системи.

## Документація

- [Frontend](frontend/README.md)
- [Backend](backend/README.md)
- [Database](DATABASE_HANDOFF.md)
