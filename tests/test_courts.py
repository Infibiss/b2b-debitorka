"""Arbitration court by the defendant's address: one clear match or none, never a guess."""
import pytest

from server import integration_providers
from server.courts import court_for, directory
from tests.test_account_security import PARTY
from tests.test_api import client, register  # noqa: F401


def test_directory_has_every_first_instance_court_with_contacts():
    rows = directory()
    assert len(rows) == 87
    assert all(row['address'] and row['site'].startswith('https://') for row in rows)
    assert len({row['name'] for row in rows}) == len(rows)


@pytest.mark.parametrize('address, court', [
    ('101000, г Москва, ул Мясницкая, д 1', 'Арбитражный суд города Москвы'),
    ('г Москва, Ленинградский пр-кт, д 39', 'Арбитражный суд города Москвы'),
    ('141400, Московская обл, г Химки', 'Арбитражный суд Московской области'),
    ('188540, Ленинградская обл, г Сосновый Бор', 'Арбитражный суд города Санкт-Петербурга и Ленинградской области'),
    ('620014, Свердловская обл, г Екатеринбург', 'Арбитражный суд Свердловской области'),
    ('649000, Респ Алтай, г Горно-Алтайск', 'Арбитражный суд Республики Алтай'),
    ('656000, Алтайский край, г Барнаул', 'Арбитражный суд Алтайского края'),
    ('166000, Ненецкий АО, г Нарьян-Мар', 'Арбитражный суд Архангельской области'),
    ('629000, Ямало-Ненецкий АО, г Салехард', 'Арбитражный суд Ямало-Ненецкого автономного округа'),
    ('Чувашская Республика - Чувашия, г Чебоксары', 'Арбитражный суд Чувашской Республики'),
    ('Кабардино-Балкарская Респ, г Нальчик', 'Арбитражный суд Кабардино-Балкарской Республики'),
    ('Еврейская Аобл, г Биробиджан', 'Арбитражный суд Еврейской автономной области'),
])
def test_court_follows_the_region_of_the_address(address, court):
    assert court_for(address)['name'] == court


def test_unclear_address_gets_no_court():
    # A street named after another place is not a region; no region at all is no answer.
    assert court_for('г Казань, ул Комиссара Габишева') is None
    assert court_for('') is None and court_for('ул Ленина, д 1') is None


def test_fill_by_inn_names_the_court_and_the_list_is_served(client, monkeypatch):
    register(client)
    monkeypatch.setenv('DADATA_API_KEY', 'test-only-key')
    monkeypatch.setattr(integration_providers, 'request_json', lambda url, headers, body, **_: PARTY)
    found = client.get('/api/recovery/organization/lookup?inn=7701234567').json()
    assert found['court_name'] == 'Арбитражный суд города Москвы' and found['court_address'].startswith('115225')
    served = client.get('/api/recovery/courts', params=dict(address='Респ Коми, г Сыктывкар')).json()
    assert len(served['items']) == 87 and served['match']['name'] == 'Арбитражный суд Республики Коми'
