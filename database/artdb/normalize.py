"""Нормалізація пошукових запитів для кешу.

Мета: запити «Пейзажі Моне», «моне, пейзаж» та «ПЕЙЗАЖ МОНЕ!» мають давати ОДИН ключ кешу.
Кроки: нижній регістр → уніфікація апострофів → токенізація → стоп-слова → лематизація (pymorphy3, uk)
→ унікальні леми → сортування (порядок слів не має значення).

Важливо: у Elasticsearch відправляється саме нормалізований рядок (normalize_query), а не сирий текст.
Тоді результат пошуку — функція ключа кешу: два запити з однаковим ключем гарантовано дають однакову відповідь.
"""
import hashlib
import json
import re
import threading
from functools import lru_cache

import pymorphy3

STOP_WORDS = frozenset(
    "і й та а але або чи в у на з із зі до про по за від для що як це цей ця ці то же ж не при під над між без".split())
_TOKEN = re.compile(r"[\w']+", re.UNICODE)
_POS_PRIORITY = {"NOUN": 0, "ADJF": 1, "VERB": 2, "INFN": 2, "ADVB": 3}
_morph = None
_morph_lock = threading.Lock()


def _analyzer():
    global _morph
    if _morph is None:
        with _morph_lock:
            if _morph is None:
                _morph = pymorphy3.MorphAnalyzer(lang="uk")
    return _morph


@lru_cache(maxsize=100_000)
def lemma(word: str) -> str:
    """Лема слова. Для неоднозначних форм («війни» = війна/війнути) беремо іменник, далі — найчастішу лему."""
    if not re.search(r"[а-яіїєґ]", word):          # латиниця, цифри — без змін
        return word
    parses = _analyzer().parse(word)
    best, counts, prio = None, {}, {}
    for p in parses:
        counts[p.normal_form] = counts.get(p.normal_form, 0) + 1
        prio[p.normal_form] = min(prio.get(p.normal_form, 9), _POS_PRIORITY.get(p.tag.POS, 5))
    best = min(counts, key=lambda l: (prio[l], -counts[l], l))
    return best


def tokens(text: str) -> list[str]:
    text = (text or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    return [t.strip("'") for t in _TOKEN.findall(text) if t.strip("'")]


def normalize_query(text: str) -> str:
    lemmas = {lemma(t) for t in tokens(text) if t not in STOP_WORDS}
    return " ".join(sorted(lemmas))


def canon(value) -> str:
    """Канонічний вигляд значення точного фільтра (style, material, country): без пробілів по краях, нижній регістр.
    Так само значення зберігаються в полях *_lc у MongoDB, а в ES це робить normalizer `lc` — фільтри нечутливі до регістру."""
    return str(value).strip().lower()


def normalize_filters(filters: dict | None) -> dict:
    out = {}
    for k, v in (filters or {}).items():
        if isinstance(v, (list, tuple, set)):
            v = sorted({canon(x) for x in v if str(x).strip()})
        elif isinstance(v, str):
            v = canon(v)
        if v in (None, "", []):
            continue
        out[k] = v
    return out


def cache_key(kind: str, text: str = "", filters: dict | None = None, page: int = 1, size: int = 10,
              sort: str | None = None) -> str:
    """Стабільний ключ: kind + sha1(нормалізований запит + фільтри + сортування + пагінація)."""
    payload = json.dumps({"q": normalize_query(text), "f": normalize_filters(filters), "o": sort or "",
                          "p": int(page), "s": int(size)}, sort_keys=True, ensure_ascii=False)
    return f"{kind}:{hashlib.sha1(payload.encode('utf-8')).hexdigest()}"


# --- пагінація й сортування (спільні правила для MongoDB та Elasticsearch)
MAX_PAGE_SIZE = 100
MAX_RESULT_WINDOW = 10_000            # ліміт ES (from + size ≤ 10000); той самий ліміт і для MongoDB (skip дорогий)
FIELD_SORTS = ("year", "-year", "title", "-title")


def page_params(page, page_size) -> tuple[int, int]:
    """page з 1; page_size 1..100. Занадто глибока сторінка → ValueError (бекенд відповідає 400)."""
    page, size = max(int(page or 1), 1), min(max(int(page_size or 1), 1), MAX_PAGE_SIZE)
    if page * size > MAX_RESULT_WINDOW:
        raise ValueError(f"занадто глибока сторінка: page*page_size має бути ≤ {MAX_RESULT_WINDOW}; уточніть фільтри")
    return page, size


def check_sort(sort, allow_relevance: bool = False):
    if sort in (None, ""):
        return None
    if sort in FIELD_SORTS or (allow_relevance and sort == "relevance"):
        return sort
    allowed = FIELD_SORTS + (("relevance",) if allow_relevance else ())
    raise ValueError(f"невідоме сортування {sort!r}; дозволено: {', '.join(allowed)}")


def pages_for(total, page_size: int):
    """Кількість доступних сторінок (з урахуванням MAX_RESULT_WINDOW). total=None → None (неповна відповідь)."""
    if total is None:
        return None
    return -(-min(int(total), MAX_RESULT_WINDOW) // page_size)
