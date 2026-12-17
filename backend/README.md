# Backend: Art Catalog (FastAPI)

Python 3.12, FastAPI, asyncio. Поточне сховище: in-memory (реальні БД підключаються через порти).

## Запуск

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

- Сервіс: http://127.0.0.1:8000, документація API: http://127.0.0.1:8000/docs
- Запускати з папки `backend` (відносні шляхи до `logging.yaml`, `logs/`).
- Тести: `pytest -v`
- Опис API для фронтенду: [BACKEND_HANDOFF.md](BACKEND_HANDOFF.md)
- Налаштування: змінні середовища з префіксом `ART_` або файл `.env`.
