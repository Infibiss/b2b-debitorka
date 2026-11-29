"""URRobot stage 2: own reminder text, email threshold, words and dates in documents, evidence removal."""
import base64
from datetime import timedelta

from server import workflow
from server.business_time import business_today
from server.database import database
from server.money_words import rubles_in_words
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from tests.test_recovery import ORGANIZATION, DETAILS

def automation(client, **changes):
    current = client.get('/api/recovery/automation').json()
    current.pop('mail_connected', None)
    current.update(changes)
    return client.put('/api/recovery/automation', json=current)


def test_amount_in_words():
    assert rubles_in_words(12505050) == 'Сто двадцать пять тысяч пятьдесят рублей 50 копеек'
    assert rubles_in_words(52133350) == 'Пятьсот двадцать одна тысяча триста тридцать три рубля 50 копеек'
    assert rubles_in_words(200000) == 'Две тысячи рублей 00 копеек'
    assert rubles_in_words(100000000) == 'Один миллион рублей 00 копеек'
    assert rubles_in_words(1) == 'Ноль рублей 01 копейка'


def test_reminder_text_placeholders_and_threshold(client, monkeypatch):
    register(client)
    item = invoice(client)
    assert automation(client, reminder_body='Добрый день! {неизвестно}').status_code == 422
    with database(client.app.state.config) as c:
        tenant = c.execute('SELECT tenant_id FROM users').fetchone()['tenant_id']
    for key, value in {'SMTP_TENANT_ID': tenant, 'SMTP_HOST': 'smtp.example.ru', 'SMTP_FROM': 'finance@example.ru'}.items():
        monkeypatch.setenv(key, value)
    channels = client.get('/api/recovery/automation').json()['channels']
    every_day = dict(weekdays=list(range(7)), start_hour=0, end_hour=24, enabled=True)
    high = channels | {'email': channels['email'] | {'min_amount': item['balance'] + 100}}
    saved = automation(client, channels=high, reminder_subject='Счёт {документ}', reminder_body='Компания {компания}: долг {сумма} ₽\n{счета}', **every_day)
    assert saved.status_code == 200, saved.text
    case = client.get('/api/workflow/cases').json()['items'][0]
    assert client.post('/api/workflow/cases/' + case['id'] + '/start', json={}).status_code == 200
    assert workflow.schedule_jobs(client.app.state.config) == 0
    low = channels | {'email': channels['email'] | {'min_amount': 0}}
    assert automation(client, channels=low, reminder_subject='Счёт {документ}', reminder_body='Компания {компания}: долг {сумма} ₽\n{счета}', **every_day).status_code == 200
    assert workflow.schedule_jobs(client.app.state.config) == 1
    with database(client.app.state.config) as c:
        job = c.execute('SELECT subject,body FROM workflow_jobs').fetchone()
    assert job['subject'] == 'Счёт счёта № СЧ-24'
    assert job['body'].startswith('Компания ООО Поставка: долг 1 250,50 ₽\n№ СЧ-24: остаток 1 250,50 ₽')


def test_document_values_have_words_and_pay_by(client):
    from server import recovery
    register(client)
    item = invoice(client, amount=12505050)
    key = item['counterparty_id']
    assert client.put('/api/recovery/organization', json=ORGANIZATION).status_code == 200
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS).status_code == 200
    with database(client.app.state.config) as c:
        tenant = c.execute('SELECT tenant_id FROM users').fetchone()['tenant_id']
        view, _ = recovery.load_view(c, tenant, key)
    values, claim_total = recovery.document_values(view, ORGANIZATION)
    assert values['balance_words'] == 'Сто двадцать пять тысяч пятьдесят рублей 50 копеек'
    assert values['pay_by'] == recovery.day(business_today() + timedelta(days=30))
    assert values['claim_total_words'] == rubles_in_words(claim_total)


def test_evidence_up_to_10_mb_and_deletion(client):
    register(client)
    item = invoice(client)
    big = base64.b64encode(b'%PDF-1.4 ' + b'0' * 3_000_000).decode()
    added = client.post(f"/api/portfolio/invoices/{item['id']}/evidence", json=dict(kind='contract', reference='Договор № 7', occurred_on=str(business_today()), filename='contract.pdf', content_base64=big))
    assert added.status_code == 201, added.text
    too_big = base64.b64encode(b'%PDF-1.4 ' + b'0' * 10_000_001).decode()
    assert client.post(f"/api/portfolio/invoices/{item['id']}/evidence", json=dict(kind='contract', reference='Огромный', occurred_on=str(business_today()), filename='x.pdf', content_base64=too_big)).status_code in (413, 422)
    assert client.delete(f"/api/portfolio/evidence/{added.json()['id']}").json() == {'ok': True}
    assert client.get(f"/api/portfolio/invoices/{item['id']}/evidence").json()['items'] == []
    assert client.delete(f"/api/portfolio/evidence/{added.json()['id']}").status_code == 404
    actions = [entry['action'] for entry in client.get('/api/audit').json()['items']]
    assert 'Удалён документ по долгу' in actions and 'Добавлен документ по долгу' in actions
