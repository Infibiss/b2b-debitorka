"""Orders of the bailiffs (АИС ФССП layout): opening, ending and refusing proceedings become proposals."""
import base64
from datetime import timedelta

from server import recovery_recognition as recognition
from server.business_time import business_today
from tests.test_recovery import act, client, detail, ready  # noqa: F401

OPENED = '''ГУФССП России по г. Москве
Отделение судебных приставов по Центральному АО № 1
ПОСТАНОВЛЕНИЕ
о возбуждении исполнительного производства
12.05.2026 г. Москва
Судебный пристав-исполнитель Отделение судебных приставов по Центральному АО № 1 ГУФССП России по г. Москве Петрова Анна Сергеевна,
рассмотрев исполнительный документ - Исполнительный лист № ФС 012345678 от 20.04.2026, выданный органом: Арбитражный суд города Москвы
по делу № А40-1234/2026, вступившему в законную силу 15.04.2026, предмет исполнения: Задолженность в размере: 512 345,67 р.,
в отношении должника: ООО "Север", ИНН 7701234567, в пользу взыскателя: ООО "Поставка",
УСТАНОВИЛ: исполнительный документ соответствует требованиям, предъявляемым к исполнительным документам.
ПОСТАНОВИЛ:
1. Возбудить исполнительное производство № 123456/26/77053-ИП.
2. Установить должнику 5-дневный срок для добровольного исполнения требований.'''

ENDED = OPENED.replace('о возбуждении исполнительного производства', 'об окончании и возвращении ИД взыскателю')
REFUSED = OPENED.replace('о возбуждении исполнительного производства', 'об отказе в возбуждении исполнительного производства')


def test_orders_are_told_apart_from_the_writ_they_quote():
    assert recognition.classify(OPENED) == 'ip_opened'
    assert recognition.classify(ENDED) == 'ip_ended'
    assert recognition.classify(REFUSED) == 'ip_refused'


def test_opening_order_fields():
    fields = recognition.extract_fields(OPENED, 'ip_opened')
    assert fields['reference'] == '123456/26/77053-ИП' and fields['writ_number'] == 'ФС № 012345678'
    assert fields['bailiff'] == 'Петрова Анна Сергеевна'
    assert fields['fssp_office'].startswith('Отделение судебных приставов по Центральному АО № 1')
    assert fields['act_on'] == '2026-05-12' and fields['amount'] == 51_234_567
    assert fields['case_number'] == 'А40-1234/2026' and fields['inns'] == ['7701234567']


def test_uploaded_order_opens_proceedings_after_confirmation(client, monkeypatch):
    key, _ = ready(client)
    day = str(business_today() - timedelta(days=30))
    act(client, key, 'writ_in_hand', reference='ФС 012345678', writ_on=day, act_on=day, case_number='А40-1234/2026', award_amount=50_000_000)
    act(client, key, 'send_fssp', reference='почта 80091234567890')
    assert detail(client, key)['status'] == 'sent_fssp'
    monkeypatch.setattr(recognition, 'pdf_text', lambda raw: OPENED)
    created = client.post('/api/recovery/recognitions', json=dict(filename='ip.pdf', content=base64.b64encode(b'%PDF-1.4 stub').decode()))
    assert created.status_code == 201, created.text
    row = created.json()
    assert row['kind'] == 'ip_opened' and row['debtor_id'] == key and row['action'] == 'ip_opened'
    applied = client.post(f"/api/recovery/recognitions/{row['id']}/apply",
                          json=dict(debtor_id=key, action='ip_opened', reference=row['fields']['reference'], act_on=row['fields']['act_on']))
    assert applied.status_code == 200, applied.text
    card = detail(client, key)
    assert card['status'] == 'ip_opened' and card['details']['ip_number'] == '123456/26/77053-ИП'
    entry = next(item for item in card['register'] if item['kind'] == 'enforcement_case')
    assert entry['reference'] == '123456/26/77053-ИП' and entry['title'].startswith('Отделение судебных приставов') and 'Петрова' in entry['note']
