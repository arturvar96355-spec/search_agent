"""«Мозг»: L2 через API с проверкой текста кодом и запасной L0.

В API не ходим: клиент модели подменяем.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from orbit import brain, config, llm
from orbit.dossier import build_dossier
from orbit.models import Contact, Kind

CARD = "https://yandex.ru/maps/org/taurus/77181469408/"


@pytest.fixture()
def lead():
    return Contact(
        kind=Kind.CLIENT, key=CARD, name="Taurus", city="Сочи", phones=["+79181234567"],
        source_url=CARD,
        meta={"rubric": "детейлинг", "rating": "4.9", "reviews": "128", "has_site": "нет, только карточка",
              "whatsapp": "https://wa.me/79181234567"},
    )


GOOD = (
    "Добрый день! Увидел Taurus на Яндекс.Картах: рейтинг 4.9 при 128 отзывах, а сайта нет. "
    "Могу собрать простой сайт с записью, чтобы заявки шли и вечером. Интересно посмотреть пример? "
    "Если не ко времени, напишите «нет», не побеспокою."
)


def _check(body, used, lead):
    return brain.check_text(body, used, build_dossier(lead), lead)


def test_good_text_passes(lead):
    assert _check(GOOD, [2], lead) == []


@pytest.mark.parametrize("body, problem", [
    (GOOD.replace("128", "300"), "число «300»"),
    (GOOD + " Сайт от 15 000 ₽.", "цену"),
    (GOOD + " Посмотрите taurus-auto.ru.", "ссылка"),
    (GOOD + " Наши клиенты довольны.", "наши клиенты"),
    (GOOD.replace("Если не ко времени, напишите «нет», не побеспокою.", ""), "строки отказа"),
    ("", "пустой"),
])
def test_bad_text_is_caught(lead, body, problem):
    problems = _check(body, [2], lead)
    assert any(problem in p for p in problems), problems


def test_rating_claim_without_fact_is_caught(lead):
    lead.meta.pop("rating")
    problems = _check("У вас хороший рейтинг. Если не ко времени, напишите «нет».", [], lead)
    assert any("рейтинг" in p for p in problems)


def test_unknown_fact_number_is_caught(lead):
    assert any("несуществующий" in p for p in _check(GOOD, [42], lead))


def test_without_key_gives_l0_task(lead):
    result = brain.draft(lead)
    assert result.level == "L0"
    assert "Taurus" in result.text and "ПРАВИЛА" in result.text
    assert any("ключа" in p for p in result.problems)


class FakeClient:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        text = json.dumps(answer, ensure_ascii=False)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


@pytest.fixture()
def with_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    config.get_settings.cache_clear()
    llm._money_ran_out_at.clear()
    yield
    llm._money_ran_out_at.clear()


def _answer(body, used=(2,)):
    return {"verdict": "пишем", "reason": "", "subject": "", "body": body, "facts_used": list(used)}


def test_l2_text_with_signature_and_sources(lead, with_key, monkeypatch):
    fake = FakeClient([_answer(GOOD)])
    monkeypatch.setattr(llm, "_client", lambda *a, **k: fake)
    result = brain.draft(lead)
    assert result.level == "L2"
    assert result.text.endswith(brain.SIGNATURE)
    assert result.facts_used == [f"Рейтинг 4.9, отзывов: 128 ({CARD})"]
    request = fake.calls[0]["messages"][0]["content"]
    assert "[2] Рейтинг 4.9" in request and CARD not in request
    assert fake.calls[0]["output_config"] == {"effort": "low"}


def test_l2_retries_with_problems_then_passes(lead, with_key, monkeypatch):
    fake = FakeClient([_answer(GOOD + " Скидка 20%."), _answer(GOOD)])
    monkeypatch.setattr(llm, "_client", lambda *a, **k: fake)
    result = brain.draft(lead)
    assert result.level == "L2"
    assert "Прошлый вариант отклонён" in fake.calls[1]["messages"][0]["content"]


def test_two_bad_answers_fall_back_to_l0(lead, with_key, monkeypatch):
    bad = _answer(GOOD.replace("128", "999"))
    monkeypatch.setattr(llm, "_client", lambda *a, **k: FakeClient([bad, bad]))
    result = brain.draft(lead)
    assert result.level == "L0"
    assert any("999" in p for p in result.problems)
    assert "Почему не написала модель" in result.file_text()


def test_api_failure_falls_back_to_l0(lead, with_key, monkeypatch):
    monkeypatch.setattr(llm, "_client", lambda *a, **k: FakeClient([RuntimeError("connection reset")]))
    result = brain.draft(lead)
    assert result.level == "L0" and result.text


def test_no_money_falls_back_and_remembers(lead, with_key, monkeypatch):
    fake = FakeClient([RuntimeError("Your credit balance is too low")])
    monkeypatch.setattr(llm, "_client", lambda *a, **k: fake)
    assert brain.draft(lead).level == "L0"
    # Второй раз в API не идём: деньги сами не появятся.
    assert brain.draft(lead).level == "L0"
    assert len(fake.calls) == 1


def test_brain_level_l0_forces_manual(lead, with_key, monkeypatch):
    monkeypatch.setenv("BRAIN_LEVEL", "l0")
    config.get_settings.cache_clear()
    result = brain.draft(lead)
    assert result.level == "L0" and result.problems == []


# --- OpenRouter ---------------------------------------------------------------

class FakeHttp:
    def __init__(self, status=200, answer=None, raw=None):
        self.status, self.answer, self.raw = status, answer, raw
        self.calls = []

    def __call__(self, url, json=None, headers=None, timeout=None):  # noqa: A002 — как у httpx
        import json as js

        self.calls.append({"url": url, "json": json, "headers": headers})
        content = js.dumps(self.answer, ensure_ascii=False) if self.answer is not None else ""
        body = self.raw if self.raw is not None else js.dumps(
            {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
        )
        return SimpleNamespace(status_code=self.status, text=body, json=lambda: js.loads(body))


@pytest.fixture()
def openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    config.get_settings.cache_clear()
    llm._money_ran_out_at.clear()
    yield
    llm._money_ran_out_at.clear()


def test_provider_choice(monkeypatch):
    assert brain.provider() is None
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    config.get_settings.cache_clear()
    assert brain.provider() == "openrouter"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    config.get_settings.cache_clear()
    assert brain.provider() == "anthropic"  # auto: свой ключ Anthropic важнее
    monkeypatch.setenv("BRAIN_PROVIDER", "openrouter")
    config.get_settings.cache_clear()
    assert brain.provider() == "openrouter"


def test_openrouter_l2_with_zdr(lead, openrouter, monkeypatch):
    import httpx

    fake = FakeHttp(answer=_answer(GOOD))
    monkeypatch.setattr(httpx, "post", fake)
    result = brain.draft(lead)
    assert result.level == "L2"
    call = fake.calls[0]
    assert call["url"] == brain.OPENROUTER_URL
    assert call["headers"]["Authorization"] == "Bearer sk-or-test"
    assert call["json"]["model"] == "anthropic/claude-haiku-5.5"
    assert call["json"]["provider"] == {"zdr": True}
    assert call["json"]["messages"][0]["role"] == "system"


def test_openrouter_zdr_can_be_turned_off(lead, openrouter, monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_ZDR", "false")
    config.get_settings.cache_clear()
    fake = FakeHttp(answer=_answer(GOOD))
    monkeypatch.setattr(httpx, "post", fake)
    brain.draft(lead)
    assert "provider" not in fake.calls[0]["json"]


@pytest.mark.parametrize("status, words", [
    (402, "кончились деньги"),
    (401, "ключ OpenRouter не принят"),
    (404, "OPENROUTER_MODEL"),
    (500, "ошибкой 500"),
])
def test_openrouter_errors_fall_back_to_l0(lead, openrouter, monkeypatch, status, words):
    import httpx

    monkeypatch.setattr(httpx, "post", FakeHttp(status=status, raw='{"error": {"message": "x"}}'))
    result = brain.draft(lead)
    assert result.level == "L0"
    assert any(words in p for p in result.problems), result.problems


def test_check_connection(openrouter, monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "post", FakeHttp(raw='{"choices": [{"message": {"content": "да"}}]}'))
    ok, message = brain.check_connection()
    assert ok and "OpenRouter" in message


def test_check_connection_without_key():
    ok, message = brain.check_connection()
    assert not ok and "L0" in message
