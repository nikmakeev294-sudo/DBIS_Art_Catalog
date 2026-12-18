# Backend: Art Catalog (FastAPI)

Python 3.12, FastAPI, asyncio. Опис: [BACKEND_HANDOFF.md](BACKEND_HANDOFF.md). Контракт API: [FRONTEND_CONTRACT.md](FRONTEND_CONTRACT.md).

## Запуск (режим memory: БД не потрібні)
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```
Сервіс: http://127.0.0.1:8000, Swagger: http://127.0.0.1:8000/docs. Запускати з папки `backend`.

## Режим real (MongoDB + Elasticsearch + Redis)
1. Підняти інфраструктуру Артема (`database/infra`, `docker compose up -d --build`, `init-cluster.sh`).
2. `copy .env.example .env`, виставити `ART_STORAGE_MODE=real` та адреси (за потреби).
3. Запустити `uvicorn app.main:app`. При старті створюються індекси й довідники (`artists`, `museums`); якщо БД ще недоступна, це повторюється у фоні.

## Тести
```powershell
pytest -v                                   # без живих сервісів
$env:RUN_INTEGRATION=1; $env:ART_STORAGE_MODE="real"; pytest -m integration   # з живими БД
```
## Навантаження
Див. `loadtest/locustfile.py` (одночасне читання + генератор на сервері).

## Дані на диску
`logs/` (логи, ротація) і `spill/` (незаписані дані) у `.gitignore`. У Docker змонтувати як томи.
