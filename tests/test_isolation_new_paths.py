"""Another organisation reaches none of the paths added in URRobot stages 1–4: organisation
documents, the court package, case evidence, money under the writ and the action journal.
The data workshop's check: own and foreign documents on every significant path."""
import base64
from datetime import timedelta

from server.business_time import business_today
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from tests.test_enforcement_stage4 import order_in_enforcement, pay
from tests.test_org_documents import upload
from tests.test_recovery import act, detail

PDF = base64.b64encode(b'%PDF-1.4 contract').decode()


def test_another_organisation_reaches_none_of_the_new_paths(client):
    key, item = order_in_enforcement(client)
    act(client, key, 'send_fssp', reference='ОСП 1')
    document = upload(client)
    assert document.status_code == 201, document.text
    document_id = document.json()['id']
    evidence = client.post(f"/api/portfolio/invoices/{item['id']}/evidence", json=dict(
        kind='contract', reference='Договор № 3', occurred_on=str(business_today() - timedelta(days=30)),
        filename='dogovor.pdf', content_base64=PDF))
    assert evidence.status_code == 201, evidence.text
    evidence_id = evidence.json()['id']
    pay(client, key, 1_000_000, 'ПП 7')
    writ_id = detail(client, key)['writ_payments'][0]['id']
    assert client.get('/api/audit').json()['items']

    client.post('/api/auth/logout')
    register(client, 'other@example.ru')

    assert client.get('/api/organizations/documents').json()['items'] == []
    assert client.get(f'/api/organizations/documents/{document_id}/download').status_code == 404
    assert client.delete(f'/api/organizations/documents/{document_id}').status_code == 404
    assert client.get(f'/api/recovery/debtors/{key}/package').status_code == 404
    assert client.get(f"/api/portfolio/invoices/{item['id']}/evidence").status_code == 404
    assert client.get(f'/api/portfolio/evidence/{evidence_id}/download').status_code == 404
    assert client.delete(f'/api/portfolio/evidence/{evidence_id}').status_code == 404
    paid = client.post(f'/api/recovery/debtors/{key}/writ-payments', json=dict(amount=100, paid_on=str(business_today()), source='fssp', reference='Чужое'))
    assert paid.status_code == 404
    assert client.post(f'/api/recovery/writ-payments/{writ_id}/reverse', json=dict(reason='Чужое')).status_code == 404
    assert client.get('/api/recovery/bank-payments/open').json()['items'] == []
    journal = client.get('/api/audit').json()['items']
    # Its own journal records only its own refused attempts, never the first organisation's actions.
    assert all('ПП 7' not in row['detail'] for row in journal)
    assert all(not row['ok'] for row in journal if key in row['detail'])

    # The first organisation still has everything.
    client.post('/api/auth/logout')
    login = client.post('/api/auth/login', json={'email': 'finance@example.ru', 'password': 'Correct-horse-24!'})
    assert login.status_code == 200, login.text
    client.headers['X-CSRF-Token'] = login.json()['csrf_token']
    assert [row['id'] for row in client.get('/api/organizations/documents').json()['items']] == [document_id]
    assert detail(client, key)['writ_payments'][0]['reference'] == 'ПП 7'
