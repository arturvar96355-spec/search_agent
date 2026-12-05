from orbit.dossier import Segment, build_dossier, segment_of
from orbit.models import Contact, Kind


def _client(**kw):
    base = dict(kind=Kind.CLIENT, key="k", name="Ремонт Плюс")
    base.update(kw)
    return Contact(**base)


def test_unchecked_site_has_no_segment_yet():
    assert segment_of(_client()) is None


def test_checked_no_site_is_segment_a():
    assert segment_of(_client(meta={"has_site": "нет, только карточка"})) is Segment.A


def test_site_is_segment_b():
    assert segment_of(_client(site="remont.ru")) is Segment.B


def test_partner_is_segment_c():
    assert segment_of(Contact(kind=Kind.PARTNER, key="p", name="Агентство")) is Segment.C


def test_order_has_no_segment():
    assert segment_of(Contact(kind=Kind.ORDER, key="o", name="Заказ")) is None


def test_facts_without_source_are_not_usable():
    contact = _client(meta={"rubric": "Ремонт квартир", "rating": "4.9", "reviews": "120"})
    dossier = build_dossier(contact)
    assert dossier.usable_facts == []
    assert any("Ремонт квартир" in fact.text for fact in dossier.unsourced_facts)
    assert "нет подтверждённых фактов" in dossier.render()


def test_facts_with_source_are_usable():
    contact = _client(
        source_url="https://2gis.ru/moscow/firm/1",
        meta={"rubric": "Ремонт квартир", "has_site": "нет, только карточка"},
    )
    dossier = build_dossier(contact)
    texts = [fact.text for fact in dossier.usable_facts]
    assert "Рубрика: Ремонт квартир" in texts
    assert "Сайта в карточке нет" in texts
    assert "https://2gis.ru/moscow/firm/1" in dossier.render()


def test_no_email_means_manual_only():
    dossier = build_dossier(_client(phones=["+7 900 000-00-00"]))
    assert dossier.manual_only
    assert "позвонить" in dossier.render()


def test_corporate_email_is_not_manual():
    dossier = build_dossier(_client(site="remont.ru", emails=["info@remont.ru"]))
    assert not dossier.manual_only


def test_unchecked_site_is_not_claimed_as_missing():
    contact = _client(source_url="https://yandex.ru/maps/org/x/1", meta={"rubric": "Детейлинг"})
    dossier = build_dossier(contact)
    assert not any("Сайта" in fact.text for fact in dossier.facts)
    assert "не определён" in dossier.render()
