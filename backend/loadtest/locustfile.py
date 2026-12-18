"""Навантажувальний сценарій: одночасне читання (користувачі) і запис (генератор на сервері).

Запуск (сервер уже працює):
  1) POST /api/generator/rate {"per_second": 500} і POST /api/generator/start  - це «запис»;
  2) locust -f loadtest/locustfile.py --host http://127.0.0.1:8000 --headless -u 20 -r 5 -t 60s --csv loadtest/result
     (або без --headless: http://localhost:8089)
Результати (RPS, затримки p50/p95) беруться з вивода locust / CSV, а write_rps - з GET /api/stats."""
import random

from locust import HttpUser, between, task

WORDS = ["полотно", "мазок", "композиція", "портрет", "пейзаж", "колорит", "алегорія", "палітра"]
STYLES = ["Імпресіонізм", "Бароко", "Сюрреалізм", "Кубізм", "Модерн", "Ренесанс"]


class Reader(HttpUser):
    wait_time = between(0.05, 0.3)

    @task(4)
    def search(self):
        # ~20% запитів повторюються (кеш), решта - нові комбінації слів
        q = WORDS[0] if random.random() < 0.2 else f"{random.choice(WORDS)} {random.choice(WORDS)}"
        self.client.get("/api/search", params={"q": q, "page": random.randint(1, 3)}, name="/api/search")

    @task(3)
    def catalog(self):
        self.client.get("/api/artworks", name="/api/artworks",
                        params={"style": random.choice(STYLES), "sort": random.choice(["year", "-year", "title"]),
                                "page": random.randint(1, 5)})

    @task(2)
    def artist_page(self):
        self.client.get(f"/api/artists/a{random.randint(1, 10):03d}/artworks", name="/api/artists/{id}/artworks")

    @task(1)
    def stats(self):
        self.client.get("/api/stats", name="/api/stats")
