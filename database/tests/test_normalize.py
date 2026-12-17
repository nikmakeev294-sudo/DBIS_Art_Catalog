from bookdb.normalize import cache_key, canon_genres, normalize_filters, normalize_query


def test_word_order_does_not_matter():
    assert normalize_query("війна і мир") == normalize_query("мир війна")


def test_case_and_punctuation_ignored():
    assert normalize_query("МИР, ВІЙНА!") == normalize_query("мир війна")


def test_grammatical_cases_collapse():
    assert normalize_query("книга") == normalize_query("книги") == normalize_query("книгу") == normalize_query("книг")
    assert normalize_query("війни") == normalize_query("війна") == normalize_query("війною")
    assert normalize_query("подорожі") == normalize_query("подорож") == normalize_query("подорожей")


def test_synonyms_are_not_merged():
    # «книжка» і «книга» — різні леми: нормалізація не є синонімічним пошуком (це робить ES-аналізатор)
    assert normalize_query("книжкою") != normalize_query("книга")


def test_stop_words_removed_and_duplicates_collapsed():
    assert normalize_query("про війну та мир") == normalize_query("мир війна")
    assert normalize_query("мир мир мир") == "мир"


def test_apostrophe_variants_equal():
    assert normalize_query("м’який") == normalize_query("м'який") == normalize_query("мʼякий")


def test_empty_and_noise_queries():
    assert normalize_query("") == ""
    assert normalize_query(None) == ""
    assert normalize_query("  !!! ,, ") == ""


def test_latin_and_digits_kept():
    assert normalize_query("Python 3") == "3 python"


def test_cache_key_same_for_equivalent_queries():
    a = cache_key("search", "Війна і мир", {"genres": ["Роман", "Історія"]}, 1, 10)
    b = cache_key("search", "мир, війни", {"genres": ["історія", "роман"]}, 1, 10)
    assert a == b and a.startswith("search:")


def test_cache_key_differs_by_query_filters_page_kind():
    base = cache_key("search", "мир", {"year_from": 2000}, 1, 10)
    assert base != cache_key("search", "війна", {"year_from": 2000}, 1, 10)
    assert base != cache_key("search", "мир", {"year_from": 2001}, 1, 10)
    assert base != cache_key("search", "мир", {"year_from": 2000}, 2, 10)
    assert base != cache_key("search", "мир", {"year_from": 2000}, 1, 20)
    assert base != cache_key("list", "мир", {"year_from": 2000}, 1, 10)


def test_empty_filters_ignored():
    assert normalize_filters({"genre": "", "year": None, "x": []}) == {}
    assert cache_key("s", "мир", {"genre": ""}) == cache_key("s", "мир", None)


def test_genre_case_and_duplicates_give_same_key():
    k = cache_key("s", "мир", {"genres": ["Роман"]})
    assert k == cache_key("s", "мир", {"genres": ["роман"]}) == cache_key("s", "мир", {"genres": ["роман", "Роман"]})


def test_canon_genres():
    assert canon_genres([" Роман ", "роман", "ІСТОРІЯ", ""]) == ["роман", "історія"]
    assert canon_genres(None) == []
