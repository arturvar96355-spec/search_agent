"""Источник лидов: 2ГИС (браузер, без API-ключа, для себя, малыми объёмами).

Основано на коде друга (docs/reference/friend-code/leadgen, providers/browser.py):
та же выдача https://2gis.ru/<город>/search/<запрос>, те же ссылки /firm/<id>,
тот же принцип «разбираем текст и ссылки, а не CSS-классы». Убрано то, что
нужно было ему на VPS (пул прокси, семафор на 2 ГБ памяти, жалобы на недозвон).

Риск: ToS 2ГИС строже robots.txt и массовый сбор не приветствует. Владелец
принял риск для личного малого объёма. Лимиты и остановка на капче — в коде.
"""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from loguru import logger

from ..config import Settings, get_settings
from . import browser, parse
from .base import Blocked, Lead, LeadSource

FIRM_URL = "https://2gis.ru/firm/{id}"

# Город → слаг в адресе 2ГИС. Нет города в списке — ищем без слага («запрос город»).
CITY_SLUGS: dict[str, str] = {
    "москва": "moscow", "санкт-петербург": "spb", "екатеринбург": "ekaterinburg",
    "новосибирск": "novosibirsk", "казань": "kazan", "краснодар": "krasnodar",
    "нижний новгород": "n_novgorod", "самара": "samara", "челябинск": "chelyabinsk",
    "омск": "omsk", "ростов-на-дону": "rostov", "уфа": "ufa", "пермь": "perm",
    "воронеж": "voronezh", "волгоград": "volgograd", "сочи": "sochi",
}

# Карточки выдачи: поднимаемся от ссылки /firm/ к контейнеру с текстом (как у друга).
_CARDS_JS = """() => {
  const out = [];
  document.querySelectorAll('a[href*="/firm/"]').forEach(a => {
    let box = a.closest('div');
    for (let i = 0; i < 4 && box && box.textContent.length < 60; i++) box = box.parentElement;
    out.push([a.getAttribute('href') || '', (a.textContent || '').trim(),
              box ? box.textContent.slice(0, 400) : '']);
  });
  return out;
}"""
_MAX_PAGES = 4


def search_url(query: str, city: str, page_no: int = 1) -> str:
    slug = CITY_SLUGS.get(city.strip().lower())
    base = (f"https://2gis.ru/{slug}/search/{quote(query)}" if slug
            else f"https://2gis.ru/search/{quote(query + ' ' + city)}")
    return base if page_no == 1 else f"{base}/page/{page_no}"


def is_junk_name(name: str, city: str) -> bool:
    """Служебные ссылки выдачи («3 филиала», «Показать на карте», имя города)."""
    low = name.strip().lower()
    return (len(low) < 2 or low == city.strip().lower()
            or low.split(" ")[0] in {"ещё", "показать", "подробнее", "маршрут", "позвонить",
                                     "написать", "сайт", "записаться", "отзывы"}
            or "филиал" in low)


class DgisSource(LeadSource):
    name = "2gis"
    title = "2ГИС"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.stop_reason: str | None = None

    async def collect(self, query: str, city: str, limit: int) -> list[Lead]:
        leads: list[Lead] = []
        async with browser.open_page(self.settings) as page:
            try:
                found = await self._search(page, query, city, limit)
                logger.info("2ГИС: в выдаче {} карточек, читаю по одной…", len(found))
                for number, lead in enumerate(found, start=1):
                    try:
                        await browser.goto(page, lead.source_url, self.settings)
                        await browser.fill_from_card(page, lead)
                    except Blocked:
                        raise
                    except Exception as exc:  # noqa: BLE001 — одна карточка не роняет прогон
                        logger.warning("Карточка {} не прочиталась: {}", lead.source_url, exc)
                    leads.append(lead)
                    logger.info("{}/{} {} · тел {} · сайт {}", number, len(found), lead.name,
                                len(lead.phones), lead.has_site)
                    await browser.pause(self.settings)
            except Blocked as exc:
                self.stop_reason = str(exc)
                logger.error("2ГИС: остановка — {}. Собранное сохраняю.", exc)
        return leads

    async def _search(self, page, query: str, city: str, limit: int) -> list[Lead]:
        found: dict[str, Lead] = {}
        for page_no in range(1, _MAX_PAGES + 1):
            await browser.goto(page, search_url(query, city, page_no), self.settings)
            await page.mouse.wheel(0, 2500)
            await asyncio.sleep(1.5)
            cards = await page.evaluate(_CARDS_JS)
            before = len(found)
            for href, name, text in cards:
                firm = parse.dgis_firm_id(href)
                if not firm or firm in found or is_junk_name(name, city):
                    continue
                rating, reviews = parse.rating_and_reviews(text)
                found[firm] = Lead(name=name[:120], city=city, source=self.name,
                                   source_url=FIRM_URL.format(id=firm), rubric=query,
                                   rating=rating, reviews=reviews)
                if len(found) >= limit:
                    break
            if len(found) >= limit or len(found) == before:
                break
            await browser.pause(self.settings)
        return list(found.values())[:limit]
