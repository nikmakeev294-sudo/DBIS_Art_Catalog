from app.adapters.memory.repos import MemoryArtworkRepo, MemorySearchRepo
from app.domain.models import Artwork


def make(i: str, desc: str) -> Artwork:
    return Artwork(
        id=i, title=f"Картина {i}", year=1880, style="Імпресіонізм", material="Олія",
        country="Франція", description=desc, artist_id="a1", artist_name="Моне",
        museum_id="m1", museum_name="Орсе",
    )


async def test_write_and_read_back():
    repo = MemoryArtworkRepo()
    assert await repo.save_batch([make("1", "тест")]) == 1
    assert (await repo.get_by_id("1")).title == "Картина 1"
    assert await repo.count() == 1


async def test_search_positive_and_negative():
    repo = MemorySearchRepo()
    await repo.index_batch([make("1", "унікальниймаркер123 у описі")])
    found, total = await repo.search("унікальниймаркер123", 1, 10)
    assert total == 1 and found[0]["id"] == "1"
    empty, total = await repo.search("неіснуючиймаркер999", 1, 10)
    assert empty == [] and total == 0
