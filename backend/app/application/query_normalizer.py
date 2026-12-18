"""Нормалізація пошукового запиту для ключа кешу: 'Війна і мир', 'МИР, ВІЙНА!' і 'миром війною'
дають однаковий ключ. Кроки: нижній регістр -> слова -> без стоп-слів -> лема (pymorphy3, якщо
встановлено; ідея з normalize.py Артема) -> унікальні -> за алфавітом."""
import hashlib
import json
import re
from functools import lru_cache

try:
    import pymorphy3
    _morph = pymorphy3.MorphAnalyzer(lang="uk")
except Exception:  # без pymorphy3 працює без лематизації
    _morph = None

STOP_WORDS = frozenset("і й та а але або чи в у на з із зі до про по за від для що як це цей ця ці то же ж не при під над між без".split())
_TOKEN = re.compile(r"[\w']+", re.UNICODE)
_POS_PRIORITY = {"NOUN": 0, "ADJF": 1, "VERB": 2, "INFN": 2, "ADVB": 3}


@lru_cache(maxsize=50_000)
def lemma(word: str) -> str:
    if _morph is None or not re.search(r"[а-яіїєґ]", word):
        return word
    parses = _morph.parse(word)
    counts: dict[str, int] = {}
    prio: dict[str, int] = {}
    for p in parses:
        counts[p.normal_form] = counts.get(p.normal_form, 0) + 1
        prio[p.normal_form] = min(prio.get(p.normal_form, 9), _POS_PRIORITY.get(p.tag.POS, 5))
    return min(counts, key=lambda lem: (prio[lem], -counts[lem], lem))  # іменник, потім найчастіша лема


def tokens(text: str) -> list[str]:
    text = (text or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    return [t.strip("'") for t in _TOKEN.findall(text) if t.strip("'")]


def normalize_query(text: str) -> str:
    return " ".join(sorted({lemma(t) for t in tokens(text) if t not in STOP_WORDS}))


def cache_key(kind: str, text: str = "", filters: dict | None = None, sort: str = "",
              page: int = 1, size: int = 20) -> str:
    payload = json.dumps({"q": normalize_query(text), "f": filters or {}, "o": sort, "p": page, "s": size},
                         sort_keys=True, ensure_ascii=False)
    return f"{kind}:{hashlib.sha1(payload.encode('utf-8')).hexdigest()}"
