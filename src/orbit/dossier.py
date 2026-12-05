"""Досье на лида: сегмент, факты со ссылками на источник, способ связи.

Главное правило проекта: агент не выдумывает. Факт попадает в письмо или
скрипт звонка только если у него есть ссылка на источник. Это проверяется
здесь, в коде, а не просьбой в промпте.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .models import Channel, Contact, Kind


class Segment(StrEnum):
    """Кто этот лид для нашего оффера (сайты)."""

    A = "A"  # нет сайта: пишем вручную в мессенджер или звоним
    B = "B"  # есть сайт: возможно слабый, почта по правилам
    C = "C"  # агентство: белый субподряд, почта


SEGMENT_TITLES: dict[Segment, str] = {
    Segment.A: "A. Без сайта (вручную: мессенджер или звонок)",
    Segment.B: "B. Есть сайт (почта)",
    Segment.C: "C. Агентство (почта, субподряд)",
}


def segment_of(contact: Contact) -> Segment | None:
    """Сегмент лида. Заказы с бирж (ORDER) сюда не относятся."""
    if contact.kind is Kind.PARTNER:
        return Segment.C
    if contact.kind is Kind.CLIENT:
        if contact.site:
            return Segment.B
        # «Нет сайта» подтверждаем только проверкой, а не отсутствием данных.
        if str((contact.meta or {}).get("has_site", "")).startswith("нет"):
            return Segment.A
        return None  # сайт не проверен: сначала уточнить
    return None


@dataclass(frozen=True)
class Fact:
    """Одно утверждение о компании и откуда оно взято."""

    text: str
    source_url: str | None = None

    @property
    def sourced(self) -> bool:
        return bool(self.source_url)


@dataclass
class Dossier:
    contact: Contact
    segment: Segment | None
    facts: list[Fact]

    @property
    def usable_facts(self) -> list[Fact]:
        """Только факты со ссылкой. Остальные в текст не идут."""
        return [fact for fact in self.facts if fact.sourced]

    @property
    def unsourced_facts(self) -> list[Fact]:
        return [fact for fact in self.facts if not fact.sourced]

    @property
    def manual_only(self) -> bool:
        """Автоотправки нет: нет почты, пишем или звоним руками."""
        return self.contact.channel is not Channel.EMAIL

    def render(self) -> str:
        """Досье текстом для владельца."""
        contact = self.contact
        lines = [f"Досье: {contact.name}"]
        if self.segment:
            lines.append(f"Сегмент: {SEGMENT_TITLES[self.segment]}")
        elif contact.kind is Kind.CLIENT:
            lines.append("Сегмент: не определён, сначала проверьте, есть ли у компании сайт")
        if contact.city:
            lines.append(f"Город: {contact.city}")
        lines.append(f"Как связаться: {_channel_title(contact)}")
        lines.append("")
        lines.append("Факты со ссылкой на источник:")
        if self.usable_facts:
            lines += [f"- {fact.text} ({fact.source_url})" for fact in self.usable_facts]
        else:
            lines.append("- нет подтверждённых фактов, писать общо и коротко")
        if self.unsourced_facts:
            lines.append("")
            lines.append("Без источника (в текст не идут, проверьте руками):")
            lines += [f"- {fact.text}" for fact in self.unsourced_facts]
        return "\n".join(lines)


def _channel_title(contact: Contact) -> str:
    if contact.best_email:
        return f"почта {contact.best_email}"
    if contact.best_telegram:
        return f"Telegram {contact.best_telegram} (вручную)"
    if contact.primary_phone:
        return f"позвонить {contact.primary_phone} (вручную)"
    return "контактов нет"


def build_dossier(contact: Contact) -> Dossier:
    """Собирает досье из того, что известно о контакте.

    Источник у фактов из карточки карты один: ссылка на саму карточку
    (`source_url`). Нет ссылки, значит факт без источника.
    """
    source = contact.source_url
    meta = contact.meta or {}
    facts: list[Fact] = []

    def add(text: str | None) -> None:
        if text:
            facts.append(Fact(text, source))

    if meta.get("rubric"):
        add(f"Рубрика: {meta['rubric']}")
    if meta.get("rating"):
        reviews = f", отзывов: {meta['reviews']}" if meta.get("reviews") else ""
        add(f"Рейтинг {meta['rating']}{reviews}")
    if meta.get("whatsapp"):
        add(f"WhatsApp: {meta['whatsapp']}")
    if meta.get("vk"):
        add(f"VK: {meta['vk']}")
    if meta.get("note"):
        add(str(meta["note"]))
    if not contact.site:
        if str(meta.get("has_site", "")).startswith("нет"):
            add("Сайта в карточке нет")
    elif contact.url:
        facts.append(Fact(f"Сайт: {contact.url}", contact.url))
    return Dossier(contact=contact, segment=segment_of(contact), facts=facts)


def messenger_links(contact: Contact) -> list[tuple[str, str]]:
    """Кнопки «написать» для карточки: (подпись, ссылка).

    WhatsApp и VK берём из карточки на карте. Если WhatsApp там не указан, но
    номер мобильный, даём кнопку «WhatsApp по номеру?»: откроется чат, если он
    есть. Это кнопка, а не факт, в тексты сообщений она не попадает.
    """
    from .sources.parse import whatsapp_link

    meta = contact.meta or {}
    links: list[tuple[str, str]] = []
    whatsapp = str(meta.get("whatsapp") or "")
    if whatsapp:
        links.append(("💬 WhatsApp", whatsapp if whatsapp.startswith("http") else f"https://wa.me/{whatsapp}"))
    else:
        guess = whatsapp_link(contact.primary_phone)
        if guess:
            links.append(("💬 WhatsApp по номеру?", guess))
    if contact.best_telegram:
        links.append(("✈️ Telegram", f"https://t.me/{contact.best_telegram.lstrip('@')}"))
    vk = str(meta.get("vk") or "")
    if vk:
        links.append(("🔵 VK", vk if vk.startswith("http") else f"https://vk.com/{vk}"))
    return links
