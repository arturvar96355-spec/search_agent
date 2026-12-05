"""Браузер для источников лидов (Playwright + Chromium).

По умолчанию окно браузера ВИДНО (`COLLECT_HEADLESS=false`). Так безопаснее
на домашнем компьютере: карты реже принимают вас за робота, а если всё же
покажут капчу, вы решаете её сами прямо в окне, и сбор продолжается.

Меры осторожности, зашитые в код (см. docs/08, п.3):
- один браузер, одна вкладка, карточки по очереди;
- пауза между карточками (`COLLECT_DELAY`, по умолчанию 8–12 с);
- лимит компаний за прогон (`COLLECT_MAX_PER_RUN`, жёсткий потолок 50);
- капча, которую не решили за 90 секунд, останавливает прогон (`Blocked`).
"""
from __future__ import annotations

import asyncio
import random
from contextlib import asynccontextmanager

from loguru import logger

from ..config import Settings
from .base import Blocked
from .parse import looks_blocked

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
# Сколько ждём, пока человек решит капчу в открытом окне.
CAPTCHA_WAIT_SECONDS = 90

INSTALL_HINT = (
    "Не установлен браузерный модуль. В PowerShell в папке проекта выполните по очереди:\n"
    '  .venv\\Scripts\\pip install -e ".[browser]"\n'
    "  .venv\\Scripts\\playwright install chromium\n"
    "(подробно: docs/10-manual-steps-guide.md, шаг 7)"
)


@asynccontextmanager
async def open_page(settings: Settings):
    """Одна вкладка Chromium на весь прогон. Закрывается сама."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(INSTALL_HINT) from exc

    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch(headless=settings.collect_headless)
        except Exception as exc:  # noqa: BLE001 — чаще всего не скачан сам Chromium
            raise RuntimeError(f"Chromium не запустился ({exc}).\n{INSTALL_HINT}") from exc
        try:
            context = await browser.new_context(
                user_agent=_USER_AGENT, locale="ru-RU", viewport={"width": 1366, "height": 900}
            )
            yield await context.new_page()
        finally:
            await browser.close()


async def goto(page, url: str, settings: Settings) -> None:
    """Открыть страницу, подождать отрисовку, проверить на капчу."""
    await page.goto(url, wait_until="domcontentloaded", timeout=int(settings.collect_timeout * 1000))
    await asyncio.sleep(3)
    await ensure_not_blocked(page, settings)


async def body_text(page) -> str:
    try:
        return await page.inner_text("body")
    except Exception:  # noqa: BLE001 — страница могла уйти в переход
        return ""


async def ensure_not_blocked(page, settings: Settings) -> None:
    """Капча? В видимом окне ждём человека, в скрытом сразу останавливаемся."""
    if not looks_blocked(page.url, await body_text(page)):
        return
    if settings.collect_headless:
        raise Blocked("площадка показала капчу")
    logger.warning(
        "Площадка просит подтвердить, что вы не робот. Решите капчу в окне браузера, жду {} с…",
        CAPTCHA_WAIT_SECONDS,
    )
    for _ in range(CAPTCHA_WAIT_SECONDS // 3):
        await asyncio.sleep(3)
        if not looks_blocked(page.url, await body_text(page)):
            logger.info("Капча пройдена, продолжаю.")
            return
    raise Blocked("капча не пройдена за отведённое время")


async def links(page) -> list[tuple[str, str]]:
    """Все внешние ссылки страницы: (href, видимый текст)."""
    try:
        items = await page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => [e.href || e.getAttribute('href') || '', (e.textContent || '').trim()])",
        )
    except Exception:  # noqa: BLE001
        return []
    return [(href, text) for href, text in items if href]


async def tel_hrefs(page) -> list[str]:
    try:
        return await page.eval_on_selector_all(
            'a[href^="tel:"]', "els => els.map(e => e.getAttribute('href'))"
        )
    except Exception:  # noqa: BLE001
        return []


async def reveal_phones(page) -> None:
    """Нажимает «Показать телефон», если номер спрятан за кнопкой."""
    try:
        buttons = page.get_by_text("Показать телефон")
        for i in range(min(await buttons.count(), 3)):
            try:
                await buttons.nth(i).click(timeout=2500)
                await asyncio.sleep(0.8)
            except Exception:  # noqa: BLE001 — кнопка могла исчезнуть
                continue
    except Exception:  # noqa: BLE001
        pass


async def pause(settings: Settings) -> None:
    """Пауза между карточками со случайным разбросом: так ведёт себя человек."""
    base = max(2.0, settings.collect_delay)
    await asyncio.sleep(base + random.uniform(0, base / 2))


# Ниже этих заголовков на карточке идут ЧУЖИЕ компании («Похожие места»).
# Их рейтинги и телефоны нельзя приписать нашей, поэтому текст режем.
_FOREIGN_BLOCKS = ("Похожие места", "Похожие организации", "Рядом с вами", "Ещё в этом здании",
                   "Другие филиалы", "Реклама на карте")


def own_part(text: str) -> str:
    """Текст карточки до блока с другими компаниями."""
    cut = len(text)
    for mark in _FOREIGN_BLOCKS:
        pos = text.find(mark)
        if 0 < pos < cut:
            cut = pos
    return text[:cut]


async def fill_from_card(page, lead) -> None:
    """Читает открытую карточку компании и дополняет lead.

    Ставит lead.checked=True только если карточка реально прочиталась: тогда
    отсутствие сайта — это факт, а не «не смогли посмотреть».
    """
    from . import parse

    await reveal_phones(page)
    text = own_part(await body_text(page))
    if not text.strip():
        return
    hrefs_with_text = await links(page)
    hrefs = [href for href, _ in hrefs_with_text]

    for phone in parse.phones_from(await tel_hrefs(page), text):
        if phone not in lead.phones:
            lead.phones.append(phone)
    lead.website = lead.website or parse.site_from(hrefs_with_text)
    lead.whatsapp = lead.whatsapp or parse.whatsapp_from(hrefs)
    lead.telegram = lead.telegram or parse.telegram_from(hrefs)
    lead.vk = lead.vk or parse.vk_from(hrefs)
    rating, reviews = parse.rating_and_reviews(text)
    if lead.rating is None:
        lead.rating = rating
    if lead.reviews is None:
        lead.reviews = reviews
    lead.checked = True
