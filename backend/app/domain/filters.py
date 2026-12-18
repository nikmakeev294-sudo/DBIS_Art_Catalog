from dataclasses import dataclass


class InvalidQuery(ValueError):
    """Некоректний запит користувача (API перетворює на HTTP 400)."""


def canon(value: str | None) -> str | None:
    """Єдиний вигляд текстових фільтрів і значень: 'олія' / ' ОЛІЯ ' -> 'Олія'.
    Завдяки цьому фільтри в Mongo/Elasticsearch працюють точним збігом (з індексами)."""
    if value is None or not value.strip():
        return None
    return value.strip().capitalize()


@dataclass(frozen=True)
class Filters:
    style: str | None = None
    material: str | None = None
    country: str | None = None
    year_from: int | None = None
    year_to: int | None = None

    @classmethod
    def make(cls, style=None, material=None, country=None, year_from=None, year_to=None) -> "Filters":
        if year_from is not None and year_to is not None and year_from > year_to:
            raise InvalidQuery("year_from не може бути більшим за year_to")
        return cls(canon(style), canon(material), canon(country), year_from, year_to)

    def as_key(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}
