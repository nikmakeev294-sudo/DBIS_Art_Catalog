from app.adapters.generator.factory import make_artwork, make_id


def test_artwork_is_valid():
    a = make_artwork(1)
    assert a.title and a.description and 1400 < a.year < 2000


def test_id_is_deterministic():
    assert make_id(5, "r") == make_id(5, "r")
    assert make_id(5, "r") != make_id(6, "r")
