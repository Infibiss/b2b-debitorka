"""Password change in the workspace, email confirmation and requisites by INN."""
import smtplib

import pytest

from tests.test_api import client, register  # noqa: F401  (fixture)
from server import account_help, integration_providers
from server.database import database

PASSWORD = 'Correct-horse-24!'


@pytest.fixture
def service_mail(client, monkeypatch):
    client.app.state.config.app_url = 'https://mandato.example'
    client.headers['Origin'] = 'https://mandato.example'
    monkeypatch.setenv('AUTH_SMTP_HOST', 'mail.example')
    monkeypatch.setenv('AUTH_SMTP_FROM', 'accounts@example.ru')
    sent = []
    monkeypatch.setattr(account_help, 'send_confirmation', lambda email, link: sent.append((email, link)))
    return sent


def test_password_change_keeps_this_session_and_ends_others(client):
    register(client)
    other = client.__class__(client.app)
    other.post('/api/auth/login', json={'email': 'finance@example.ru', 'password': PASSWORD})
    assert other.get('/api/auth/me').status_code == 200

    assert client.post('/api/auth/password', json={'current_password': 'wrong-password', 'new_password': 'New-correct-horse-25!'}).status_code == 403
    assert client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': 'short'}).status_code == 422
    assert client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': PASSWORD}).status_code == 422
    changed = client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': 'New-correct-horse-25!'})
    assert changed.status_code == 200, changed.text
    assert client.get('/api/auth/me').status_code == 200
    assert other.get('/api/auth/me').status_code == 401
    assert client.post('/api/auth/login', json={'email': 'finance@example.ru', 'password': PASSWORD}).status_code == 401
    assert client.post('/api/auth/login', json={'email': 'finance@example.ru', 'password': 'New-correct-horse-25!'}).status_code == 200


def test_registration_sends_confirmation_and_link_confirms_once(client, service_mail):
    created = client.post('/api/auth/register', json={'name': 'Анна', 'company': 'ООО Поставка', 'email': 'finance@example.ru', 'password': PASSWORD})
    assert created.json()['confirmation_required'] is True
    assert len(service_mail) == 1 and service_mail[0][0] == 'finance@example.ru'
    token = service_mail[0][1].split('#confirm=')[1]
    with database(client.app.state.config) as c:
        assert token not in str([dict(row) for row in c.execute('SELECT * FROM email_tokens')])
    confirmed = client.post('/api/auth/confirm-email', json={'token': token}).json()
    assert confirmed['detail'] == 'Почта подтверждена' and confirmed['user']['confirmation_available'] is True
    client.headers['X-CSRF-Token'] = confirmed['csrf_token']
    assert client.get('/api/auth/me').json()['user']['email_confirmed'] is True
    assert client.post('/api/auth/confirm-email', json={'token': token}).status_code == 400
    # Already confirmed: asking again sends nothing.
    assert client.post('/api/auth/confirm-email/send').status_code == 202
    assert len(service_mail) == 1


def test_confirmation_without_service_mail_is_not_offered(client):
    register(client)
    me = client.get('/api/auth/me').json()['user']
    assert me['confirmation_available'] is False
    assert client.post('/api/auth/confirm-email/send').status_code == 503


PARTY = {'suggestions': [{'value': 'ООО "БЕРЁЗКА"', 'data': {
    'inn': '7701234567', 'kpp': '770101001', 'ogrn': '1027700000001', 'type': 'LEGAL',
    'name': {'full_with_opf': 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "БЕРЁЗКА"', 'short_with_opf': 'ООО "БЕРЁЗКА"'},
    'address': {'value': 'г Москва', 'unrestricted_value': '101000, г Москва, ул Мясницкая, д 1'},
    'management': {'name': 'Иванов Иван Иванович', 'post': 'ГЕНЕРАЛЬНЫЙ ДИРЕКТОР'},
    'state': {'status': 'ACTIVE'}}}]}


def test_requisites_by_inn(client, monkeypatch):
    register(client)
    monkeypatch.delenv('DADATA_API_KEY', raising=False)
    monkeypatch.delenv('MANDATO_INTEGRATIONS_JSON', raising=False)
    assert client.get('/api/recovery/organization/lookup?inn=7701234567').status_code == 503
    monkeypatch.setenv('DADATA_API_KEY', 'test-only-key')
    calls = []
    monkeypatch.setattr(integration_providers, 'request_json', lambda url, headers, body, **_: calls.append(body) or PARTY)
    found = client.get('/api/recovery/organization/lookup?inn=7701234567').json()
    assert found['full_name'].startswith('ОБЩЕСТВО С ОГРАНИЧЕННОЙ') and found['ogrn'] == '1027700000001'
    assert found['legal_address'] == '101000, г Москва, ул Мясницкая, д 1'
    assert found['signatory'] == 'Генеральный директор Иванов Иван Иванович' and found['kind'] == 'organization'
    assert calls == [{'query': '7701234567', 'count': 10, 'branch_type': 'MAIN'}]
    assert client.get('/api/recovery/organization/lookup?inn=7701234568').status_code == 404
    assert client.get('/api/recovery/organization/lookup?inn=12345').status_code == 422


def test_signup_with_inn_waits_for_confirmation_and_link_opens_the_workspace(client, service_mail, monkeypatch):
    monkeypatch.delenv('DADATA_API_KEY', raising=False)
    monkeypatch.delenv('MANDATO_INTEGRATIONS_JSON', raising=False)
    created = client.post('/api/auth/register', json={'name': 'Анна', 'company': 'ООО Берёзка', 'inn': '7701234567', 'email': 'new@example.ru', 'password': PASSWORD})
    assert created.status_code == 201 and created.json() == {'confirmation_required': True, 'email': 'new@example.ru'}
    assert 'mandato_session' not in created.cookies
    assert client.get('/api/auth/me').status_code == 401
    refused = client.post('/api/auth/login', json={'email': 'new@example.ru', 'password': PASSWORD})
    assert refused.status_code == 403 and 'Подтвердите почту' in refused.json()['detail']
    token = service_mail[0][1].split('#confirm=')[1]
    confirmed = client.post('/api/auth/confirm-email', json={'token': token})
    assert confirmed.status_code == 200 and confirmed.json()['user']['email_confirmed'] is True
    client.headers['X-CSRF-Token'] = confirmed.json()['csrf_token']
    assert client.get('/api/recovery/organization').json()['inn'] == '7701234567'
    client.post('/api/auth/logout')
    assert client.post('/api/auth/login', json={'email': 'new@example.ru', 'password': PASSWORD}).status_code == 200


def test_login_reports_smtp_failure_and_allows_retry(client, monkeypatch, caplog):
    register(client)
    client.app.state.config.app_url = 'https://mandato.example'
    client.headers['Origin'] = 'https://mandato.example'
    monkeypatch.setenv('AUTH_SMTP_HOST', 'mail.example')
    monkeypatch.setenv('AUTH_SMTP_FROM', 'accounts@example.ru')
    credentials = {'email': 'finance@example.ru', 'password': PASSWORD}

    def reject(email, link):
        raise smtplib.SMTPDataError(554, (email + ' ' + link).encode())

    monkeypatch.setattr(account_help, 'send_confirmation', reject)
    refused = client.post('/api/auth/login', json=credentials)
    assert refused.status_code == 503 and 'Не удалось отправить' in refused.json()['detail']
    assert 'SMTP code 554' in caplog.text and 'finance@example.ru' not in caplog.text and '#confirm=' not in caplog.text
    with database(client.app.state.config) as c:
        assert c.execute('SELECT 1 FROM email_tokens').fetchone() is None

    sent = []
    monkeypatch.setattr(account_help, 'send_confirmation', lambda email, link: sent.append(email))
    assert client.post('/api/auth/login', json=credentials).status_code == 403
    assert client.post('/api/auth/login', json=credentials).status_code == 403
    assert sent == [credentials['email']]


def test_signup_rejects_a_malformed_inn(client):
    response = client.post('/api/auth/register', json={'name': 'Анна', 'company': 'ООО', 'inn': '12345', 'email': 'bad@example.ru', 'password': PASSWORD})
    assert response.status_code == 422


def test_signup_fills_company_details_from_the_register(client, monkeypatch):
    monkeypatch.setenv('DADATA_API_KEY', 'test-only-key')
    monkeypatch.setattr(integration_providers, 'request_json', lambda url, headers, body, **_: PARTY)
    created = client.post('/api/auth/register', json={'name': 'Анна', 'company': 'Берёзка', 'inn': '7701234567', 'email': 'fill@example.ru', 'password': PASSWORD})
    assert created.status_code == 201
    client.headers['X-CSRF-Token'] = created.json()['csrf_token']
    organization = client.get('/api/recovery/organization').json()
    assert organization['ogrn'] == '1027700000001' and organization['signatory'] == 'Генеральный директор Иванов Иван Иванович'


def test_requisites_by_inn_name_the_tax_office(client, monkeypatch):
    import copy
    register(client)
    monkeypatch.setenv('DADATA_API_KEY', 'test-only-key')
    party = copy.deepcopy(PARTY)
    party['suggestions'][0]['data']['address']['data'] = {'tax_office': '7701'}
    unit = {'suggestions': [{'value': 'Инспекция ФНС России № 1 по г.Москве', 'data': {'code': '7701', 'name': 'Инспекция Федеральной налоговой службы № 1 по г.Москве', 'address': '101000, г Москва'}}]}
    urls = []
    def answer(url, headers, body, **_):
        urls.append(url.rsplit('/', 1)[1])
        return party if url.endswith('/party') else unit
    monkeypatch.setattr(integration_providers, 'request_json', answer)
    found = client.get('/api/recovery/organization/lookup?inn=7701234567').json()
    # Named so that it reads after "В " in the application to the tax office.
    assert found['fns_office'] == 'Инспекцию Федеральной налоговой службы № 1 по г.Москве' and 'tax_office' not in found
    assert urls == ['party', 'fns_unit']
    # Without the directory answer the code is still named.
    unit['suggestions'] = []
    assert client.get('/api/recovery/organization/lookup?inn=7701234567').json()['fns_office'] == 'налоговую инспекцию с кодом 7701'
