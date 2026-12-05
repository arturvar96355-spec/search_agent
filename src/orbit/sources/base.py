"""Общая часть источников лидов.

Источник лидов — сменный модуль: Яндекс.Карты, 2ГИС, позже API или каталоги.
Каждый источник отдаёт одно и то же: список `Lead`. Остальной Orbit не знает,
откуда пришла компания, ему важны только поля.

Правило «не выдумываем» действует и здесь: чего нет на карточке, остаётся
пустым. Особенно сайт: «сайта нет» пишем только если карточку реально открыли
и ссылки на сайт на ней не нашли (`checked=True`). Не открылась карточка —
сайт «не проверено», а не «нет».
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class Blocked(RuntimeError):
    """Площадка показала капчу или заблокировала доступ. Прогон останавливаем.

    Продолжать долбить площадку после капчи нельзя: это прямой путь к бану
    вашего домашнего адреса. Лучше собрать меньше и вернуться завтра.
    """


@dataclass
class Lead:
    """Одна компания с карты, как её видно на публичной карточке."""

    name: str
    city: str
    source: str  # "yandex" или "2gis"
    source_url: str  # ссылка на карточку: источник всех фактов о компании
    rubric: str | None = None
    address: str | None = None
    phones: list[str] = field(default_factory=list)
    website: str | None = None
    rating: float | None = None
    reviews: int | None = None
    whatsapp: str | None = None
    telegram: str | None = None
    vk: str | None = None
    # Карточку открыли и прочитали. Только тогда «сайта нет» — это факт.
    checked: bool = False

    @property
    def has_site(self) -> str:
        if self.website:
            return "есть"
        return "нет" if self.checked else "не проверено"

    def to_row(self) -> dict:
        """Строка в формате, который понимает importer.org_to_contact.

        Ключ website кладём ТОЛЬКО для проверенной карточки: по его наличию
        импорт отличает «сайта нет» от «не проверяли».
        """
        row: dict = {
            "name": self.name,
            "city": self.city,
            "address": self.address or "",
            "source": self.source,
            "source_url": self.source_url,
            "rubric": self.rubric or "",
            "phone": list(self.phones),
            "rating": self.rating if self.rating is not None else "",
            "reviews_count": self.reviews if self.reviews is not None else "",
            "whatsapp": self.whatsapp or "",
            "telegram": self.telegram or "",
            "vk": self.vk or "",
        }
        if self.checked:
            row["website"] = self.website or ""
        return row


class LeadSource(ABC):
    """Сменный источник лидов."""

    name: str = ""
    title: str = ""

    @abstractmethod
    async def collect(self, query: str, city: str, limit: int) -> list[Lead]:
        """Найти до `limit` компаний по запросу в городе и прочитать их карточки."""
