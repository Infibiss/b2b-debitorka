"""Organisation documents: valid power of attorney and the court package."""
import base64
import io
import zipfile
from datetime import timedelta

from server.business_time import business_today
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from tests.test_recovery import ORGANIZATION, detail, ready, to_court

PDF = base64.b64encode(b'%PDF-1.4 test power of attorney').decode()


def upload(client, **changes):
    data = dict(kind='poa', number='Д-12', issued_on=str(business_today() - timedelta(days=10)),
                valid_until=str(business_today() + timedelta(days=200)), filename='доверенность.pdf', content_base64=PDF)
    data.update(changes)
    return client.post('/api/organizations/documents', json=data)


def test_upload_rules_and_listing(client):
    register(client)
    assert upload(client, valid_until=None).status_code == 422
    assert upload(client, filename='poa.exe').status_code == 422
    assert upload(client, content_base64=base64.b64encode(b'not a pdf').decode()).status_code == 422
    assert upload(client).status_code == 201
    assert upload(client, kind='egrul', valid_until=None, issued_on=str(business_today() - timedelta(days=45)), filename='egrul.pdf').status_code == 201
    items = client.get('/api/organizations/documents').json()['items']
    egrul = next(item for item in items if item['kind'] == 'egrul')
    poa = next(item for item in items if item['kind'] == 'poa')
    assert egrul['stale'] is True and poa['in_packages'] is True and poa['expired'] is False
    assert client.get(poa['download_url']).content == base64.b64decode(PDF)
    assert client.delete(f"/api/organizations/documents/{poa['id']}").json() == {'ok': True}
    assert all(item['kind'] != 'poa' for item in client.get('/api/organizations/documents').json()['items'])


def test_expired_power_of_attorney_does_not_count(client):
    key, _ = ready(client)
    assert client.put('/api/recovery/organization', json=ORGANIZATION | dict(poa_valid_until=str(business_today() - timedelta(days=1)))).status_code == 200
    evidence = {item['key']: item['present'] for item in detail(client, key)['evidence']['items']}
    assert evidence['power_of_attorney'] is False
    assert upload(client).status_code == 201
    evidence = {item['key']: item['present'] for item in detail(client, key)['evidence']['items']}
    assert evidence['power_of_attorney'] is True


def test_court_package_has_claims_debt_files_org_documents_and_inventory(client):
    key, item = ready(client)
    pdf = base64.b64encode(b'%PDF-1.4 contract').decode()
    added = client.post(f"/api/portfolio/invoices/{item['id']}/evidence", json=dict(kind='contract', reference='Договор № 12', occurred_on=str(business_today() - timedelta(days=40)), filename='dogovor.pdf', content_base64=pdf))
    assert added.status_code == 201, added.text
    assert upload(client).status_code == 201
    to_court(client, key)
    response = client.get(f'/api/recovery/debtors/{key}/package')
    assert response.status_code == 200 and response.headers['content-type'] == 'application/zip'
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    assert any(name.startswith('1 Заявления/') and name.endswith('.docx') for name in names)
    assert any(name.startswith('2 Документы по долгу/') and 'Договор № 12' in name for name in names)
    assert '3 Документы организации/Доверенность представителя.pdf' in names
    inventory = archive.read('Опись.txt').decode('utf-8-sig')
    assert 'Д-12' in inventory and 'Нет приказа или решения о назначении руководителя' in inventory
    assert 'Нет действующей доверенности' not in inventory
    assert client.get('/api/recovery/debtors/unknown/package').status_code == 404


def test_viewer_cannot_upload_but_can_download_package(client):
    key, _ = ready(client)
    invitation = client.post('/api/workflow/invitations', json={'email': 'owner@example.ru', 'role': 'viewer'}).json()
    client.post('/api/workflow/invitations/accept', json={'token': invitation['token'], 'name': 'Собственник', 'password': 'Correct-horse-24!'})
    client.post('/api/auth/logout')
    client.headers['X-CSRF-Token'] = client.post('/api/auth/login', json={'email': 'owner@example.ru', 'password': 'Correct-horse-24!'}).json()['csrf_token']
    assert upload(client).status_code == 403
    assert client.get(f'/api/recovery/debtors/{key}/package').status_code == 200
