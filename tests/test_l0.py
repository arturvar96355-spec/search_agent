from orbit import l0
from orbit.models import Contact, Kind


def _c(**kw):
    base = dict(kind=Kind.CLIENT, key="k", name="Taurus", city="Сочи")
    base.update(kw)
    return Contact(**base)


def test_channel_order():
    assert l0.pick_channel(_c(site="a.ru", emails=["info@a.ru"])) == "email"
    assert l0.pick_channel(_c(telegram=["@karaputin"])) == "telegram"
    assert l0.pick_channel(_c(meta={"whatsapp": "https://wa.me/79880000000"})) == "whatsapp"
    assert l0.pick_channel(_c(phones=["+7 900 000-00-00"])) == "phone"


def test_task_has_rules_and_only_sourced_facts():
    contact = _c(
        source_url="https://yandex.ru/maps/org/taurus/1/",
        meta={"rubric": "Детейлинг", "has_site": "нет, только карточка"},
    )
    text = l0.build_task(contact)
    assert "Рубрика: Детейлинг" in text
    assert "строку отказа" in text
    assert "Не называй «наши клиенты»" in text


def test_task_without_source_admits_no_facts():
    text = l0.build_task(_c(meta={"rubric": "Детейлинг"}))
    assert "подтверждённых фактов нет" in text
    assert "Рубрика: Детейлинг" not in text


def test_orders_get_no_task():
    order = Contact(kind=Kind.ORDER, key="o", name="Заказ")
    assert l0.client_tasks([order]) == []
