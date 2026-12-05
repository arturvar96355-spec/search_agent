"""Разбор того, что браузер снял с карточки: телефоны, сайт, мессенджеры, рейтинг.

Здесь только чистые функции без браузера: их можно проверить тестами на
готовом тексте. Классы в вёрстке карт обфусцированы и меняются, поэтому, как и
у друга в 2ГИС, опираемся на ТЕКСТ и на ССЫЛКИ, а не на CSS-классы.

Чего не нашли — возвращаем None. Ничего не достраиваем.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

from ..models import normalize_telegram

# --- Телефоны ---------------------------------------------------------------

_PHONE_RE = re.compile(r"(?:\+7|(?<!\d)8)[\s (-]*\d{3}[\s )-]*\d{3}[\s -]*\d{2}[\s -]*\d{2}(?!\d)")


def normalize_phone(raw: str | None) -> str | None:
    """Любая запись российского номера → «+7XXXXXXXXXX». Не номер → None."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] in "3489":
        return "+7" + digits
    return None


def phones_from(tel_hrefs: list[str], text: str = "") -> list[str]:
    """Телефоны из ссылок tel: и из видимого текста карточки, без повторов."""
    found: list[str] = []
    candidates = [href.removeprefix("tel:") for href in tel_hrefs if href]
    candidates += _PHONE_RE.findall(text or "")
    for raw in candidates:
        phone = normalize_phone(raw)
        if phone and phone not in found:
            found.append(phone)
    return found


def is_mobile(phone: str | None) -> bool:
    """Мобильный российский номер (+79…). Только на нём бывает WhatsApp."""
    return bool(phone) and phone.startswith("+79") and len(phone) == 12


# --- Ссылки -----------------------------------------------------------------

# Карты оборачивают внешние ссылки в свой переход: link.2gis.ru/…?https://site.ru.
_REDIRECT_HOSTS = ("link.2gis.", "go.2gis.", "yandex.ru/redirect", "clck.yandex")


def unwrap(href: str) -> str:
    """Ссылка-переход площадки → настоящая ссылка внутри неё."""
    value = unquote(href or "").strip()
    low = value.lower()
    if any(host in low for host in _REDIRECT_HOSTS):
        inner = max(low.rfind("http://"), low.rfind("https://"))
        if inner > 0:
            return value[inner:]
    return value


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


# Площадки, которые НЕ являются сайтом компании.
_NOT_A_SITE = (
    "yandex.", "ya.ru", "yastatic.", "2gis.", "otello.ru", "edadeal.", "dostavista.",
    "apps.apple.com", "itunes.apple.com", "play.google.com", "appgallery.", "rustore.ru",
    "onelink.me", "adjust.com", "avito.ru", "yclients.", "dikidi.", "booksy.",
)
_SOCIAL_HOSTS = (
    "t.me", "telegram.", "vk.com", "vk.ru", "instagram.", "facebook.", "youtube.",
    "wa.me", "whatsapp.", "ok.ru", "tiktok.", "max.ru", "dzen.ru", "rutube.",
)


def _is_platform(host: str) -> bool:
    return any(bad in host for bad in _NOT_A_SITE) or any(
        host == s or host.endswith("." + s) or host.startswith(s) for s in _SOCIAL_HOSTS
    )


def site_from(links: list[tuple[str, str]]) -> str | None:
    """Сайт компании из ссылок карточки (href, видимый текст).

    Карты показывают сайт ссылкой, у которой текст — это её же домен
    («taurus-sochi.ru»). Промо-блоки и кнопки записи подписаны словами, так их
    и отсекаем. Это правило друга, оно спасло от «сайта otello.ru у всех».
    """
    for href, text in links:
        url = unwrap(href)
        host = _host(url)
        if not host or _is_platform(host):
            continue
        shown = re.sub(r"^https?://|^www\.", "", (text or "").strip().lower()).split("/")[0]
        if shown and (shown == host or shown.removeprefix("www.") == host):
            return url
    return None


def whatsapp_from(hrefs: list[str]) -> str | None:
    """Ссылка на WhatsApp из карточки → «https://wa.me/7XXXXXXXXXX»."""
    for href in hrefs:
        url = unwrap(href)
        low = url.lower()
        number = None
        match = re.search(r"wa\.me/\+?(\d{10,15})", low)
        if match:
            number = match.group(1)
        elif "whatsapp.com" in low:
            phone = parse_qs(urlparse(url).query).get("phone", [""])[0]
            number = re.sub(r"\D", "", phone) or None
        if number:
            normalized = normalize_phone(number)
            return "https://wa.me/" + (normalized[1:] if normalized else number)
    return None


def telegram_from(hrefs: list[str]) -> str | None:
    """Ник телеграма из ссылок карточки → «@handle»."""
    for href in hrefs:
        url = unwrap(href)
        if "t.me/" in url.lower() or "telegram.me/" in url.lower():
            handle = normalize_telegram(url)
            if handle:
                return handle
    return None


_VK_RE = re.compile(r"https?://(?:m\.)?vk\.(?:com|ru)/([A-Za-z0-9_.]{2,64})", re.IGNORECASE)
_VK_SERVICE = {"share", "share.php", "away.php", "login", "feed", "im", "write"}


def vk_from(hrefs: list[str]) -> str | None:
    """Страница ВКонтакте из ссылок карточки → «https://vk.com/handle»."""
    for href in hrefs:
        match = _VK_RE.search(unwrap(href))
        if match and match.group(1).lower() not in _VK_SERVICE:
            return f"https://vk.com/{match.group(1)}"
    return None


def whatsapp_link(phone: str | None) -> str | None:
    """Ссылка «написать в WhatsApp» по мобильному номеру.

    Это не факт «у компании есть WhatsApp», а просто кнопка: откроется чат,
    если он есть. В тексты сообщений такое не идёт.
    """
    return f"https://wa.me/{phone[1:]}" if is_mobile(phone) else None


# --- Рейтинг и отзывы -------------------------------------------------------

# «4,9 … 123 оценки» или «4.8 · 56 отзывов» (Яндекс).
_RATING_THEN_COUNT_RE = re.compile(
    r"(?<![\d.,])([1-5][.,]\d)(?![\d])\D{0,40}?(\d{1,6})\s*(?:оцен|отзыв)", re.IGNORECASE
)
# 2ГИС склеивает: «клиник4.8139 оценок» → 4.8 и 139.
_GLUED_RE = re.compile(r"([1-5][.,]\d)(\d{1,6})\s*оцен", re.IGNORECASE)
_COUNT_ONLY_RE = re.compile(r"(\d{1,6})\s*(?:оцен|отзыв)", re.IGNORECASE)


def rating_and_reviews(text: str) -> tuple[float | None, int | None]:
    """(рейтинг, число оценок/отзывов) из текста карточки. Нет — None."""
    text = (text or "").replace(" ", " ")
    for pattern in (_GLUED_RE, _RATING_THEN_COUNT_RE):
        match = pattern.search(text)
        if match:
            return float(match.group(1).replace(",", ".")), int(match.group(2))
    match = _COUNT_ONLY_RE.search(text)
    return None, (int(match.group(1)) if match else None)


# --- Идентификаторы карточек ------------------------------------------------

_YANDEX_ORG_RE = re.compile(r"/maps/org/(?:[^/]+/)?(\d{5,})")
_DGIS_FIRM_RE = re.compile(r"/firm/(\d{5,})")


def yandex_org_id(href: str) -> str | None:
    match = _YANDEX_ORG_RE.search(href or "")
    return match.group(1) if match else None


def dgis_firm_id(href: str) -> str | None:
    match = _DGIS_FIRM_RE.search(href or "")
    return match.group(1) if match else None


_CAPTCHA_MARKS = (
    "showcaptcha", "smartcaptcha", "подтвердите, что запросы отправляли вы",
    "я не робот", "are you a robot", "доступ ограничен",
)


def looks_blocked(url: str, text: str) -> bool:
    """Площадка показала капчу или стену «вы робот»."""
    hay = f"{url}\n{(text or '')[:3000]}".lower()
    return any(mark in hay for mark in _CAPTCHA_MARKS)
