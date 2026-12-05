"""Источники лидов: разбор карточек, сохранение, загрузка в базу.

Браузер в тестах не запускаем: проверяем чистые функции разбора и путь
«лиды → файл → база» на подменённом источнике.
"""
from __future__ import annotations

import json

import pytest

from orbit.dossier import Segment, build_dossier
from orbit.models import Kind
from orbit.sources import Lead, LeadSource, get_source, parse, run
from orbit.sources.browser import own_part
from orbit.sources.dgis import is_junk_name, search_url
from orbit.sources.yandex_maps import _canonical, _title

# --- Телефоны -----------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("+7 (862) 555-12-34", "+78625551234"),
    ("8 918 123-45-67", "+79181234567"),
    ("tel:+79181234567", "+79181234567"),
    ("9181234567", "+79181234567"),
    ("12345", None),
    ("", None),
])
def test_normalize_phone(raw, expected):
    assert parse.normalize_phone(raw.removeprefix("tel:")) == expected


def test_phones_from_links_and_text_without_duplicates():
    text = "Телефон\n+7 (918) 123-45-67\nЕщё 8 862 555 12 34"
    phones = parse.phones_from(["tel:+79181234567"], text)
    assert phones == ["+79181234567", "+78625551234"]


def test_is_mobile():
    assert parse.is_mobile("+79181234567")
    assert not parse.is_mobile("+78625551234")
    assert not parse.is_mobile(None)


# --- Сайт ---------------------------------------------------------------------

def test_site_is_link_whose_text_is_its_domain():
    links = [
        ("https://otello.ru/hotels", "Забронировать"),
        ("https://yandex.ru/maps/org/1", "taurus.ru"),
        ("https://vk.com/taurus", "vk.com/taurus"),
        ("https://www.taurus-sochi.ru/", "taurus-sochi.ru"),
    ]
    assert parse.site_from(links) == "https://www.taurus-sochi.ru/"


def test_site_through_2gis_redirect():
    links = [("https://link.2gis.ru/1.2/ABC?https://detail-sochi.ru", "detail-sochi.ru")]
    assert parse.site_from(links) == "https://detail-sochi.ru"


def test_no_site_when_only_platforms():
    links = [("https://apps.apple.com/app", "apps.apple.com"), ("https://avito.ru/x", "avito.ru")]
    assert parse.site_from(links) is None


# --- Мессенджеры --------------------------------------------------------------

def test_whatsapp_from_wa_me_and_api_link():
    assert parse.whatsapp_from(["https://wa.me/89181234567"]) == "https://wa.me/79181234567"
    assert parse.whatsapp_from(
        ["https://api.whatsapp.com/send?phone=79181234567&text=hi"]
    ) == "https://wa.me/79181234567"
    assert parse.whatsapp_from(["https://example.ru"]) is None


def test_telegram_and_vk_from_links():
    hrefs = ["https://vk.com/share.php?url=x", "https://t.me/taurus_sochi", "https://vk.com/taurus_detailing"]
    assert parse.telegram_from(hrefs) == "@taurus_sochi"
    assert parse.vk_from(hrefs) == "https://vk.com/taurus_detailing"


def test_whatsapp_button_only_for_mobile():
    assert parse.whatsapp_link("+79181234567") == "https://wa.me/79181234567"
    assert parse.whatsapp_link("+78625551234") is None


# --- Рейтинг ------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Taurus\nДетейлинг\n4,9\n128 оценок\nОткрыто до 20:00", (4.9, 128)),
    ("Илатан Сеть клиник4.8139 оценок​Марксистский переулок, 3", (4.8, 139)),
    ("Рейтинг 5,0 · 12 отзывов", (5.0, 12)),
    ("3 отзыва", (None, 3)),
    ("Нет оценок", (None, None)),
])
def test_rating_and_reviews(text, expected):
    assert parse.rating_and_reviews(text) == expected


def test_foreign_block_is_cut_off():
    text = "Taurus 4,9 128 оценок +7 918 123-45-67\nПохожие места\nДругой 3,1 5 оценок +7 999 000-00-00"
    own = own_part(text)
    assert "Другой" not in own
    assert parse.phones_from([], own) == ["+79181234567"]


# --- Ссылки на карточки и капча ----------------------------------------------

def test_card_ids():
    assert parse.yandex_org_id("https://yandex.ru/maps/org/taurus/77181469408/reviews/") == "77181469408"
    assert parse.dgis_firm_id("/sochi/firm/70000001012345678") == "70000001012345678"
    assert _canonical("https://yandex.ru/maps/org/taurus/77181469408/reviews/?ll=1", "77181469408") == (
        "https://yandex.ru/maps/org/taurus/77181469408/"
    )


def test_captcha_detected():
    assert parse.looks_blocked("https://yandex.ru/showcaptcha?x", "")
    assert parse.looks_blocked("https://2gis.ru", "Подтвердите, что запросы отправляли вы")
    assert not parse.looks_blocked("https://yandex.ru/maps", "Детейлинг в Сочи")


def test_service_link_texts_are_not_names():
    assert _title("Отзывы") == ""
    assert _title("Taurus\nДетейлинг") == "Taurus"
    assert is_junk_name("3 филиала", "Сочи")
    assert is_junk_name("Сочи", "Сочи")
    assert not is_junk_name("Taurus", "Сочи")


def test_dgis_search_url():
    assert search_url("детейлинг", "Сочи").startswith("https://2gis.ru/sochi/search/")
    assert search_url("детейлинг", "Сочи", 2).endswith("/page/2")
    assert "/search/" in search_url("детейлинг", "Анапа")


def test_get_source_by_name():
    assert get_source("yandex").name == "yandex"
    assert get_source("2ГИС").name == "2gis"
    with pytest.raises(ValueError):
        get_source("avito")


# --- Лид → строка → контакт ---------------------------------------------------

def _lead(**changes) -> Lead:
    data = dict(name="Taurus", city="Сочи", source="yandex",
                source_url="https://yandex.ru/maps/org/taurus/77181469408/", rubric="детейлинг",
                phones=["+79181234567"], rating=4.9, reviews=128, checked=True)
    data.update(changes)
    return Lead(**data)


def test_unchecked_card_never_says_no_site():
    """Карточка не открылась — «сайта нет» писать нельзя, это была бы выдумка."""
    assert _lead(checked=False).has_site == "не проверено"
    assert "website" not in _lead(checked=False).to_row()
    assert _lead().has_site == "нет"
    assert _lead(website="https://t.ru").has_site == "есть"


class FakeSource(LeadSource):
    name = "yandex"
    title = "Фейк"

    def __init__(self, leads):
        self.leads = leads
        self.stop_reason = None
        self.asked = None

    async def collect(self, query, city, limit):
        self.asked = (query, city, limit)
        return self.leads[:limit]


def test_collect_saves_private_file_and_imports(store, tmp_path):
    leads = [
        _lead(whatsapp="https://wa.me/79181234567", vk="https://vk.com/taurus"),
        _lead(name="Gta detailing", source_url="https://yandex.ru/maps/org/gta/101497182138/",
              website="https://gta-sochi.ru", phones=[]),
        _lead(name="Не открылась", source_url="https://yandex.ru/maps/org/x/1234567/", checked=False,
              phones=[]),
    ]
    source = FakeSource(leads)
    result = run.collect("yandex", "детейлинг", "Сочи", 10, store=store, out_dir=tmp_path, source=source)

    assert result.imported == 3
    assert result.path.parent == tmp_path
    rows = [json.loads(line)["org"] for line in result.path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["phone"] == ["+79181234567"]

    contacts = {c.name: c for c in store.contacts(Kind.CLIENT, limit=10)}
    taurus = contacts["Taurus"]
    assert taurus.city == "Сочи"
    assert taurus.meta["has_site"].startswith("нет")
    assert taurus.meta["whatsapp"] == "https://wa.me/79181234567"
    assert build_dossier(taurus).segment is Segment.A
    assert contacts["Gta detailing"].site == "gta-sochi.ru"
    assert build_dossier(contacts["Gta detailing"]).segment is Segment.B
    assert contacts["Не открылась"].meta["has_site"] == "не проверено"
    assert build_dossier(contacts["Не открылась"]).segment is None
    assert "Собрано компаний: 3" in result.summary()


def test_limit_is_capped(store, tmp_path, monkeypatch):
    """Сколько бы ни попросили, за прогон не больше потолка."""
    monkeypatch.setenv("COLLECT_MAX_PER_RUN", "500")
    from orbit import config

    config.get_settings.cache_clear()
    source = FakeSource([])
    run.collect("yandex", "детейлинг", "Сочи", 1000, out_dir=tmp_path, source=source)
    assert source.asked[2] == run.HARD_CAP


def test_private_folder_is_ignored_by_git():
    from orbit.config import PROJECT_ROOT

    ignored = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "leads/private/" in ignored
    assert run.PRIVATE_DIR == PROJECT_ROOT / "leads" / "private"
