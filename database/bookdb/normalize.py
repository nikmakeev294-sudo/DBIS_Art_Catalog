"""Нормалізація пошукових запитів для кешу.

Мета: запити «Війна і мир», «мир війни», «МИР, ВІЙНА!» та «миром війною» мають давати ОДИН ключ кешу.
Кроки: нижній регістр → уніфікація апострофів → токенізація → стоп-слова → лематизація (pymorphy3, uk)
→ унікальні леми → сортування (порядок слів не має значення).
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


def canon_genre(g: str) -> str:
    """Єдиний канонічний вигляд жанру (нижній регістр) — для запису, фільтрації в Mongo/ES і ключа кешу."""
    return str(g).strip().lower()


def canon_genres(genres) -> list[str]:
    return sorted({canon_genre(g) for g in (genres or []) if str(g).strip()})


def normalize_filters(filters: dict | None) -> dict:
    out = {}
    for k, v in (filters or {}).items():
        if v in (None, "", [], ()):
            continue
        if isinstance(v, (list, tuple, set)):
            v = sorted({str(x).strip().lower() for x in v})
        elif isinstance(v, str):
            v = v.strip().lower()
        out[k] = v
    return out


def cache_key(kind: str, text: str = "", filters: dict | None = None, page: int = 1, size: int = 10) -> str:
    """Стабільний ключ: kind + sha1(нормалізований запит + фільтри + пагінація)."""
    payload = json.dumps({"q": normalize_query(text), "f": normalize_filters(filters), "p": page, "s": size},
                         sort_keys=True, ensure_ascii=False)
    return f"{kind}:{hashlib.sha1(payload.encode('utf-8')).hexdigest()}"
