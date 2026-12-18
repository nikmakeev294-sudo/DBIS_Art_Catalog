import pytest

from artdb.normalize import cache_key, canon, check_sort, normalize_filters, normalize_query, page_params, pages_for


def test_word_order_does_not_matter():
    assert normalize_query("пейзаж моне") == normalize_query("моне пейзаж")


def test_case_and_punctuation_ignored():
    assert normalize_query("ПЕЙЗАЖ, МОНЕ!") == normalize_query("пейзаж моне")


def test_grammatical_cases_collapse():
    assert normalize_query("картина") == normalize_query("картини") == normalize_query("картину") == normalize_query("картиною")
    assert normalize_query("пейзажі") == normalize_query("пейзаж") == normalize_query("пейзажів")
    assert normalize_query("музею") == normalize_query("музей") == normalize_query("музеї")


def test_synonyms_are_not_merged():
    # «полотно» і «картина» — різні леми: нормалізація не є синонімічним пошуком
    assert normalize_query("полотно") != normalize_query("картина")


def test_stop_words_removed_and_duplicates_collapsed():
    assert normalize_query("про пейзаж та портрет") == normalize_query("портрет пейзаж")
    assert normalize_query("мазок мазок мазок") == "мазок"


def test_apostrophe_variants_equal():
    assert normalize_query("м’який") == normalize_query("м'який") == normalize_query("мʼякий")


def test_empty_and_noise_queries():
    assert normalize_query("") == normalize_query(None) == normalize_query("  !!! ,, ") == ""


def test_latin_and_digits_kept():
    assert normalize_query("Mona Lisa 1503") == "1503 lisa mona"


def test_cache_key_same_for_equivalent_queries_and_filters():
    a = cache_key("search", "Пейзажі Моне", {"style": "Імпресіонізм", "year_from": 1870}, 1, 10, "-year")
    b = cache_key("search", "моне, пейзаж", {"style": " імпресіонізм ", "year_from": 1870}, 1, 10, "-year")
    assert a == b and a.startswith("search:")


@pytest.mark.parametrize("change", [
    dict(text="портрет"), dict(filters={"style": "Бароко", "year_from": 1870}),
    dict(filters={"style": "Імпресіонізм", "year_from": 1871}),
    dict(filters={"style": "Імпресіонізм", "year_from": 1870, "material": "олія"}),
    dict(page=2), dict(size=20), dict(sort="year"), dict(kind="list")])
def test_cache_key_differs_by_every_parameter(change):
    base = dict(kind="search", text="пейзаж", filters={"style": "Імпресіонізм", "year_from": 1870}, page=1, size=10,
                sort="-year")
    assert cache_key(**base) != cache_key(**{**base, **change})


def test_empty_filters_ignored():
    assert normalize_filters({"style": "", "material": "  ", "year_from": None, "x": []}) == {}
    assert cache_key("s", "мир", {"style": ""}) == cache_key("s", "мир", None)


def test_canon():
    assert canon("  Олія ") == "олія" and canon("ІМПРЕСІОНІЗМ") == "імпресіонізм"


def test_page_params_clamp_and_window():
    assert page_params(0, 0) == (1, 1) and page_params(2, 1000) == (2, 100)
    assert page_params(100, 100) == (100, 100)                      # рівно 10000 — можна
    with pytest.raises(ValueError):
        page_params(101, 100)


def test_check_sort():
    assert check_sort(None) is None and check_sort("-title") == "-title"
    assert check_sort("relevance", allow_relevance=True) == "relevance"
    for bad in ("relevance", "price", "year;drop"):
        with pytest.raises(ValueError):
            check_sort(bad)


def test_pages_for():
    assert pages_for(0, 10) == 0 and pages_for(25, 10) == 3 and pages_for(None, 10) is None
    assert pages_for(1_000_000, 100) == 100                         # обмежено вікном 10000
