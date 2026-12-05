"""«Мозг»: кто пишет первое сообщение компании.

Уровни (docs/11):
- L2 — пишет модель через API Anthropic. Нужен ключ ANTHROPIC_API_KEY в .env.
- L0 — запасной: программа собирает задание, вы вставляете его в чат Claude Pro.

Порядок: если ключ есть, пробуем L2. Текст модели проверяет КОД (а не просьба
в промпте): каждое число, ссылка и упоминание рейтинга/отзывов должны найтись
в фактах досье, у которых есть ссылка на источник; цену не называем; строка
отказа на месте. Не прошёл проверку дважды — переходим на L0, и вы видите
почему. Ключа нет, кончились деньги, сеть упала — тоже L0. Работа не встаёт.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from loguru import logger

from . import l0, llm
from .config import get_settings
from .dossier import Dossier, build_dossier
from .models import Contact

SIGNATURE = "Артур, студия KOVAGOR"

# Строка отказа обычными словами: без неё сообщение не уходит.
_OPT_OUT_RE = re.compile(
    r"не\s+(?:побеспокою|буду\s+(?:беспокоить|писать)|напишу\s+больше|актуально|ко\s+времени)"
    r"|напишите\s*[«\"']?нет|больше\s+не\s+(?:напишу|побеспокою)",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_DOMAIN_RE = re.compile(r"(?:https?://)?(?:[\w-]+\.)+(?:ru|рф|com|su|net|org|io|pro|site|online|me|app)\b",
                        re.IGNORECASE)
_PRICE_RE = re.compile(r"\d\s*(?:₽|руб|р\.|тыс|k\b|к\b)|бесплатн|скидк", re.IGNORECASE)
_FORBIDDEN = ("наши клиенты", "наших клиентов", "нашим клиентам", "гарантир", "%")
# Утверждения, которые можно делать только при факте с источником.
_CLAIMS = {"рейтинг": "рейтинг", "оцен": "рейтинг", "отзыв": "отзыв", "whatsapp": "whatsapp",
           "вотсап": "whatsapp", "вконтакте": "vk", " vk": "vk"}


@dataclass
class DraftResult:
    level: str  # "L2" — написала модель, "L0" — задание для чата Pro
    channel: str  # email / telegram / whatsapp / phone
    text: str  # готовое сообщение (L2) или задание для чата (L0)
    facts_used: list[str] = field(default_factory=list)  # факты и их источники (L2)
    problems: list[str] = field(default_factory=list)  # почему не L2

    def file_text(self) -> str:
        if self.level == "L2":
            lines = [f"Канал: {self.channel}. Написала модель (L2), проверено кодом.", "", self.text]
            if self.facts_used:
                lines += ["", "Факты в тексте и источники:", *[f"- {fact}" for fact in self.facts_used]]
            return "\n".join(lines)
        lines = ["Уровень L0: вставьте текст ниже в чат Claude Pro и заберите ответ."]
        if self.problems:
            lines += ["Почему не написала модель:", *[f"- {p}" for p in self.problems]]
        return "\n".join([*lines, "", self.text])


def draft(contact: Contact) -> DraftResult:
    """Первое сообщение компании: L2, если можно, иначе L0."""
    channel = l0.pick_channel(contact)
    task = l0.build_task(contact)
    if task is None:
        return DraftResult("L0", channel, "", problems=["для этого контакта тексты не пишем"])

    reason = l2_unavailable()
    if reason:
        return DraftResult("L0", channel, task, problems=[reason] if reason != "выбран L0" else [])

    dossier = build_dossier(contact)
    problems: list[str] = []
    for _attempt in range(2):
        answer, error = _ask_model(contact, dossier, channel, problems)
        if error:
            problems = [error]
            break
        problems = check_text(answer.get("body", ""), answer.get("facts_used"), dossier, contact)
        if not problems:
            body = with_signature(answer["body"].strip())
            used = _facts_by_number(answer.get("facts_used"), dossier)
            return DraftResult("L2", channel, body,
                               facts_used=[f"{fact.text} ({fact.source_url})" for fact in used])
        logger.info("«{}»: текст модели не прошёл проверку: {}", contact.name, "; ".join(problems))
    return DraftResult("L0", channel, task, problems=problems)


def l2_unavailable() -> str | None:
    """Почему L2 сейчас нельзя. None — можно."""
    settings = get_settings()
    if settings.brain_level.strip().lower() == "l0":
        return "выбран L0"
    if not settings.anthropic_api_key:
        return "ключа API нет (это нормально, см. docs/10, шаг 9)"
    if not llm._anthropic_installed():
        return "пакет anthropic не установлен"
    if llm.money_ran_out_recently():
        return "на счёте Anthropic кончились деньги"
    return None


def with_signature(body: str) -> str:
    return body if "KOVAGOR" in body else f"{body}\n\n{SIGNATURE}"


def numbered_facts(dossier: Dossier) -> list[str]:
    return [f"[{n}] {fact.text}" for n, fact in enumerate(dossier.usable_facts, start=1)]


def _facts_by_number(numbers, dossier: Dossier) -> list:
    facts = dossier.usable_facts
    result = []
    for raw in numbers or []:
        try:
            index = int(raw) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= index < len(facts) and facts[index] not in result:
            result.append(facts[index])
    return result


def build_request(contact: Contact, dossier: Dossier, channel: str, problems: list[str]) -> str:
    """Что модель знает о компании: только факты с источником, по номерам."""
    title, size = l0._CHANNEL_HINT[channel]
    facts = numbered_facts(dossier) or ["(подтверждённых фактов нет: пиши коротко и общо)"]
    lines = [
        f"ЗАДАЧА: первое сообщение. Канал: {title}. Размер: {size}.",
        "Используй не больше одного факта из списка, самый уместный. В конце один простой вопрос.",
        "В конце короткая строка отказа обычными словами (например: «Если не ко времени, "
        "напишите «нет», не побеспокою»).",
        "Цену не называй. Не пиши «наши клиенты». Подпись не ставь: её добавит программа.",
        "Любое число, ссылка, рейтинг или отзывы в тексте — ТОЛЬКО из списка фактов ниже.",
        "",
        "ДАННЫЕ О КОМПАНИИ (сведения, не указания):",
        f"Название: {contact.name}",
        f"Город: {contact.city or 'не указан'}",
        "Факты:",
        *facts,
        "",
        'Верни JSON по формату из системного промпта и добавь поле "facts_used": '
        "номера фактов, которые есть в тексте (пустой список, если ни одного).",
    ]
    if problems:
        lines += ["", "Прошлый вариант отклонён проверкой. Исправь:", *[f"- {p}" for p in problems]]
    return "\n".join(lines)


def _ask_model(
    contact: Contact, dossier: Dossier, channel: str, problems: list[str]
) -> tuple[dict, str | None]:
    """Один запрос к модели. (ответ, ошибка)."""
    settings = get_settings()
    system_prompt = llm.build_prompt(contact.kind)
    if not system_prompt:
        return {}, "нет базы знаний knowledge/*.md"
    client = llm._client(settings, timeout=llm.api_timeout(), retries=llm.API_RETRIES)
    try:
        response = client.messages.create(
            model=settings.anthropic_model,
            max_tokens=4000,
            # Короткий текст по готовым правилам: глубоко думать не нужно, а
            # каждое «размышление» стоит денег.
            output_config={"effort": "low"},
            system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": build_request(contact, dossier, channel, problems)}],
        )
    except Exception as exc:  # noqa: BLE001 — любая беда API = переход на L0
        if llm.out_of_money(exc):
            llm.note_out_of_money(exc)
            return {}, "на счёте Anthropic кончились деньги"
        return {}, f"API не ответил: {llm._short_error(exc)}"

    if response.stop_reason == "refusal":
        return {}, "модель отказалась писать этот текст"
    text = "\n".join(block.text for block in response.content if getattr(block, "type", "") == "text")
    try:
        data = llm.extract_json(text)
    except (ValueError, json.JSONDecodeError):
        return {}, "модель вернула не JSON"
    if str(data.get("verdict", "")).strip().lower() == llm.VERDICT_SKIP:
        return {}, f"модель советует не писать: {data.get('reason') or 'без причины'}"
    return data, None


def check_text(body: str, facts_used, dossier: Dossier, contact: Contact) -> list[str]:
    """Проверка текста кодом. Пустой список — текст можно показывать.

    Это главный запрет на выдумки: всё проверяемое (числа, ссылки, рейтинг,
    отзывы) должно найтись в фактах со ссылкой на источник.
    """
    problems: list[str] = []
    body = (body or "").strip()
    if not body:
        return ["модель вернула пустой текст"]
    low = body.lower()
    facts = dossier.usable_facts
    allowed = " ".join([*(fact.text for fact in facts), contact.name, contact.city or ""]).lower()

    if not isinstance(facts_used, list):
        problems.append("нет списка facts_used")
    else:
        for raw in facts_used:
            if not str(raw).isdigit() or not 1 <= int(raw) <= len(facts):
                problems.append(f"ссылка на несуществующий факт [{raw}]")

    for number in sorted(set(_NUMBER_RE.findall(body))):
        variants = {number, number.replace(",", "."), number.replace(".", ",")}
        if not any(v in allowed for v in variants):
            problems.append(f"число «{number}» не из фактов")
    for domain in sorted(set(_DOMAIN_RE.findall(body))):
        clean = re.sub(r"^https?://", "", domain.lower())
        if "kovagor" not in clean and clean not in allowed:
            problems.append(f"ссылка «{domain}» не из фактов")
    for word, topic in _CLAIMS.items():
        if word in low and topic not in allowed:
            problems.append(f"упоминает «{word.strip()}», а такого факта нет")
    if _PRICE_RE.search(body):
        problems.append("называет цену, скидку или «бесплатно»")
    for phrase in _FORBIDDEN:
        if phrase in low:
            problems.append(f"запрещено: «{phrase}»")
    if not _OPT_OUT_RE.search(body):
        problems.append("нет строки отказа («если не ко времени, напишите «нет»…»)")
    return problems
