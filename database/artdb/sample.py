"""Тестові дані у форматі моделей бекенду (для скриптів демонстрації, бенчмарків і тестів шару БД).
Справжні дані генерує бекенд (app/adapters/generator); тут — незалежна маленька копія довідників."""
import hashlib
import random
from datetime import datetime, timezone

ARTISTS = [
    ("a001", "Клод Моне", "Франція", "Імпресіонізм", 1840, 1926),
    ("a002", "Вінсент ван Гог", "Нідерланди", "Постімпресіонізм", 1853, 1890),
    ("a003", "Леонардо да Вінчі", "Італія", "Ренесанс", 1452, 1519),
    ("a004", "Рембрандт", "Нідерланди", "Бароко", 1606, 1669),
    ("a005", "Казимир Малевич", "Україна", "Супрематизм", 1879, 1935),
    ("a006", "Пабло Пікассо", "Іспанія", "Кубізм", 1881, 1973),
    ("a007", "Катерина Білокур", "Україна", "Наївне мистецтво", 1900, 1961),
    ("a008", "Сальвадор Далі", "Іспанія", "Сюрреалізм", 1904, 1989),
    ("a009", "Едвард Мунк", "Норвегія", "Експресіонізм", 1863, 1944),
    ("a010", "Густав Клімт", "Австрія", "Модерн", 1862, 1918),
]
MUSEUMS = [
    ("m001", "Лувр", "Париж", "Франція"),
    ("m002", "Музей Орсе", "Париж", "Франція"),
    ("m003", "Рейксмузеум", "Амстердам", "Нідерланди"),
    ("m004", "Прадо", "Мадрид", "Іспанія"),
    ("m005", "Національний художній музей України", "Київ", "Україна"),
    ("m006", "Музей Мунка", "Осло", "Норвегія"),
]
MATERIALS = ["Олія", "Темпера", "Акварель", "Туш", "Пастель", "Фреска", "Бронза", "Мармур"]
KEYWORDS = ["символізм", "полотно", "світлотінь", "перспектива", "колорит", "композиція", "портрет", "пейзаж",
            "натюрморт", "алегорія", "мазок", "палітра", "реставрація", "експозиція", "шедевр", "майстерня"]
_ADJ = ["Тиха", "Золота", "Остання", "Таємна", "Ранкова", "Нічна", "Забута", "Світла"]
_NOUN = ["соната", "бухта", "тінь", "весна", "гавань", "мрія", "дорога", "осінь", "вежа"]


def make_id(seq: int, run_id: str = "artdb") -> str:
    return hashlib.sha1(f"{run_id}:{seq}".encode()).hexdigest()[:16]


def artists() -> list[dict]:
    return [{"id": i, "name": n, "country": c, "style": s, "birth_year": b, "death_year": d, "biography": ""}
            for i, n, c, s, b, d in ARTISTS]


def museums() -> list[dict]:
    return [{"id": i, "name": n, "city": city, "country": c} for i, n, city, c in MUSEUMS]


def make_artwork(seq: int, rng: random.Random | None = None, run_id: str = "artdb") -> dict:
    rng = rng or random.Random(seq)
    aid, aname, country, style, born, died = rng.choice(ARTISTS)
    mid, mname, _city, _mc = rng.choice(MUSEUMS)
    words = rng.sample(KEYWORDS, 4)
    return {"id": make_id(seq, run_id), "title": f"{rng.choice(_ADJ)} {rng.choice(_NOUN)} №{seq}",
            "year": rng.randint(born + 18, died), "style": style, "material": rng.choice(MATERIALS),
            "country": country, "description": f"Робота вирізняється {words[0]} та виразною {words[1]}. "
                                                f"Критики відзначають {words[2]} і {words[3]}.",
            "artist_id": aid, "artist_name": aname, "museum_id": mid, "museum_name": mname,
            "created_at": datetime.now(timezone.utc).isoformat()}


def batch(start: int, n: int, run_id: str = "artdb") -> list[dict]:
    return [make_artwork(i, run_id=run_id) for i in range(start, start + n)]
