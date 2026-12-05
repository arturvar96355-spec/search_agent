"""Источник лидов: Яндекс.Карты (браузер, для себя, малыми объёмами).

Как работает:
1. Открывает поиск https://yandex.ru/maps/?text=<запрос> <город>.
2. Прокручивает список слева и собирает ссылки на карточки (/maps/org/…).
3. Открывает каждую карточку по очереди, с паузой, и читает: название,
   телефон, сайт, рейтинг, число оценок, WhatsApp, Telegram, VK.

Риск: пользовательское соглашение Яндекс.Карт не разрешает автоматический
сбор. Владелец принял этот риск для личного малого объёма (docs/README.md,
журнал решений). Поэтому лимиты и остановка на капче зашиты в код.
Вёрстка Яндекса меняется: если сбор вернул 0, смотрите docs/10, шаг 8.
"""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from loguru import logger

from ..config import Settings, get_settings
from . import browser, parse
from .base import Blocked, Lead, LeadSource

SEARCH_URL = "https://yandex.ru/maps/?text={text}"
ORG_URL = "https://yandex.ru/maps/org/{id}/"

# Прокрутка списка результатов. Класс scroll__container у Яндекса живёт годами,
# но на всякий случай крутим и колесом мыши над левой панелью.
_SCROLL_JS = """() => {
  let moved = false;
  document.querySelectorAll('.scroll__container').forEach(el => {
    if (el.scrollHeight > el.clientHeight) { el.scrollTop = el.scrollHeight; moved = true; }
  });
  return moved;
}"""
_ORG_LINKS_JS = """() => Array.from(document.querySelectorAll('a[href*="/maps/org/"]'))
  .map(a => [a.href, (a.textContent || '').trim()])"""


class YandexMapsSource(LeadSource):
    name = "yandex"
    title = "Яндекс.Карты"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.stop_reason: str | None = None

    async def collect(self, query: str, city: str, limit: int) -> list[Lead]:
        leads: list[Lead] = []
        async with browser.open_page(self.settings) as page:
            try:
                found = await self._search(page, query, city, limit)
                logger.info("Яндекс.Карты: в выдаче {} карточек, читаю по одной…", len(found))
                for number, (org_id, href, title) in enumerate(found, start=1):
                    lead = Lead(name=title or "", city=city, source=self.name,
                                source_url=_canonical(href, org_id), rubric=query)
                    try:
                        await browser.goto(page, lead.source_url, self.settings)
                        await self._read_org(page, lead)
                    except Blocked:
                        raise
                    except Exception as exc:  # noqa: BLE001 — одна карточка не роняет прогон
                        logger.warning("Карточка {} не прочиталась: {}", lead.source_url, exc)
                    if lead.name:
                        leads.append(lead)
                        logger.info("{}/{} {} · тел {} · сайт {}", number, len(found), lead.name,
                                    len(lead.phones), lead.has_site)
                    await browser.pause(self.settings)
            except Blocked as exc:
                self.stop_reason = str(exc)
                logger.error("Яндекс.Карты: остановка — {}. Собранное сохраняю.", exc)
        return leads

    async def _search(self, page, query: str, city: str, limit: int) -> list[tuple[str, str, str]]:
        await browser.goto(page, SEARCH_URL.format(text=quote(f"{query} {city}")), self.settings)
        found: dict[str, tuple[str, str, str]] = {}
        still = 0
        while len(found) < limit and still < 3:
            before = len(found)
            for href, text in await page.evaluate(_ORG_LINKS_JS):
                org_id = parse.yandex_org_id(href)
                # Ссылка «Отзывы», «Фото» той же карточки тоже ведёт на /maps/org/…:
                # название берём из первой ссылки с осмысленным текстом.
                if org_id and org_id not in found:
                    found[org_id] = (org_id, href, _title(text))
                elif org_id and not found[org_id][2]:
                    found[org_id] = (org_id, found[org_id][1], _title(text))
            if not await page.evaluate(_SCROLL_JS):
                await page.mouse.move(250, 500)
                await page.mouse.wheel(0, 3000)
            await asyncio.sleep(2)
            await browser.ensure_not_blocked(page, self.settings)
            still = still + 1 if len(found) == before else 0
        return list(found.values())[:limit]

    async def _read_org(self, page, lead: Lead) -> None:
        try:
            heading = (await page.inner_text("h1", timeout=8000)).strip()
        except Exception:  # noqa: BLE001
            heading = ""
        if heading:
            lead.name = heading
        try:
            address = await page.inner_text("[class*='address']", timeout=2000)
            lead.address = address.strip().split("\n")[0][:160] or None
        except Exception:  # noqa: BLE001 — адреса может не быть, это не страшно
            pass
        await browser.fill_from_card(page, lead)


def _title(text: str) -> str:
    """Текст ссылки как название: служебные подписи не годятся."""
    text = (text or "").split("\n")[0].strip()
    if len(text) < 2 or text.lower() in {"отзывы", "фото", "меню", "цены", "обзор", "особенности"}:
        return ""
    return text[:120]


def _canonical(href: str, org_id: str) -> str:
    """Чистая ссылка на карточку без хвостов поиска."""
    marker = f"/{org_id}"
    if "/maps/org/" in href and marker in href:
        return href.split(marker)[0] + marker + "/"
    return ORG_URL.format(id=org_id)
