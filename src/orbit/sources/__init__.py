"""Сменные источники лидов. Новый источник = новый файл и строка в SOURCES."""
from __future__ import annotations

from .base import Blocked, Lead, LeadSource


def get_source(name: str) -> LeadSource:
    """Источник по имени: yandex или 2gis."""
    key = (name or "").strip().lower()
    if key in {"yandex", "яндекс", "ya"}:
        from .yandex_maps import YandexMapsSource

        return YandexMapsSource()
    if key in {"2gis", "2гис", "dgis", "gis"}:
        from .dgis import DgisSource

        return DgisSource()
    raise ValueError(f"Не знаю источник «{name}». Есть: yandex, 2gis.")


SOURCE_NAMES = ("yandex", "2gis")

__all__ = ["Blocked", "Lead", "LeadSource", "SOURCE_NAMES", "get_source"]
