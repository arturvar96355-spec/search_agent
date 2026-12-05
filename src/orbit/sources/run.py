"""Прогон сбора: источник → файл в leads/private → база Orbit.

Файл с телефонами лежит ТОЛЬКО на вашем компьютере: папка leads/private/
записана в .gitignore и в GitHub не уходит.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from loguru import logger

from ..config import PROJECT_ROOT, get_settings
from .base import Lead

PRIVATE_DIR = PROJECT_ROOT / "leads" / "private"
# Жёсткий потолок на один прогон, что бы ни стояло в .env.
HARD_CAP = 50


@dataclass
class CollectResult:
    leads: list[Lead]
    path: Path | None
    imported: int
    stop_reason: str | None

    def summary(self) -> str:
        with_phone = sum(1 for lead in self.leads if lead.phones)
        no_site = sum(1 for lead in self.leads if lead.has_site == "нет")
        messengers = sum(1 for lead in self.leads if lead.whatsapp or lead.telegram or lead.vk)
        lines = [
            f"Собрано компаний: {len(self.leads)}",
            f"  с телефоном: {with_phone}",
            f"  без сайта (проверено по карточке): {no_site}",
            f"  с WhatsApp/Telegram/VK: {messengers}",
            f"Записано в базу: {self.imported}",
        ]
        if self.path:
            lines.append(f"Файл (только на этом компьютере): {self.path}")
        if self.stop_reason:
            lines.append(f"Сбор остановлен раньше: {self.stop_reason}. Попробуйте завтра или меньше.")
        return "\n".join(lines)


def effective_limit(requested: int) -> int:
    settings = get_settings()
    return max(1, min(requested, settings.collect_max_per_run, HARD_CAP))


def _slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text.strip().lower()).strip("-")[:40] or "query"


def save(leads: list[Lead], source: str, query: str, city: str, out_dir: Path | None = None) -> Path:
    """Пишет лиды в .jsonl (формат, который читает importer)."""
    out_dir = Path(out_dir or PRIVATE_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{date.today().isoformat()}_{source}_{_slug(query)}_{_slug(city)}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        for lead in leads:
            handle.write(json.dumps({"org": lead.to_row()}, ensure_ascii=False) + "\n")
    return path


def collect(source_name: str, query: str, city: str, limit: int, *, store=None,
            out_dir: Path | None = None, source=None) -> CollectResult:
    """Собрать, сохранить в leads/private и (если дан store) загрузить в базу."""
    from . import get_source

    source = source or get_source(source_name)
    limit = effective_limit(limit)
    logger.info("Сбор: {} · «{}» · {} · не больше {}", source.title, query, city, limit)
    leads = asyncio.run(source.collect(query, city, limit))
    path = save(leads, source.name, query, city, out_dir) if leads else None

    imported = 0
    if store is not None and path is not None:
        from .. import importer
        from ..models import Kind

        _rows, imported = importer.import_file(store, path, Kind.CLIENT)
    return CollectResult(leads, path, imported, getattr(source, "stop_reason", None))
