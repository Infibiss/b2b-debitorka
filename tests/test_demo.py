"""Demo workspace: one click, fictional debtors on every stage, nothing leaves the service."""
from tests.test_api import client  # noqa: F401  (fixture)


def open_demo(client):
    response = client.post('/api/demo')
    assert response.status_code == 201, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response.json()


def test_demo_opens_with_debtors_on_every_stage(client):
    body = open_demo(client)
    assert body['user']['role'] == 'manager' and body['user']['email_confirmed'] is True
    me = client.get('/api/auth/me').json()['user']
    assert me['demo_until']
    items = client.get('/api/recovery/debtors').json()['items']
    assert len(items) == 7
    stages = {item['name']: (item['stage'], item['status']) for item in items}
    assert stages['ООО «Северный ветер»'] == ('pretrial', 'new')
    assert stages['ООО «Цветная линия»'][1] == 'promise'
    assert stages['ООО «Техстрой-Юг»'][1] == 'ready_for_court'
    assert stages['ООО «Вектор Логистик»'] == ('court', 'filed')
    assert stages['ООО «Балтийская мануфактура»'][0] == 'enforcement'
    assert stages['ООО «Меридиан»'][0] == 'closed'
    enforced = next(item for item in items if item['name'] == 'ООО «Балтийская мануфактура»')
    card = client.get(f"/api/recovery/debtors/{enforced['id']}").json()
    assert card['award']['recovered'] == 15_000_000 and card['writ_payments']
    # The workspace works like a real one: documents, exports.
    assert client.get('/api/recovery/report.xlsx').status_code == 200
    ready = next(item for item in items if item['name'] == 'ООО «Техстрой-Юг»')
    assert client.post(f"/api/recovery/debtors/{ready['id']}/documents", json=dict(kind='claim')).status_code in (200, 201)


def test_demo_refuses_anything_that_leaves_the_service(client):
    open_demo(client)
    me = client.get('/api/workflow/team').json()['members'][0]['id']
    refused = [
        client.post('/api/workflow/invitations', json=dict(email='someone@example.ru', role='accountant')),
        client.post('/api/mail/setup', json=dict(email='a@example.ru')),
        client.post('/api/auth/password', json=dict(current_password='x', new_password='Long-enough-pass-1')),
        client.post('/api/recovery/report-schedules', json=dict(name='x', columns=['name'], weekdays=[1], hour=9, recipients=[me])),
        client.get('/api/recovery/organization/lookup?inn=7707083893'),
        client.post('/api/commercial/trial', json={}),
        client.post('/api/organizations', json=dict(company='Ещё одна')),
    ]
    assert all(response.status_code == 403 for response in refused), [r.status_code for r in refused]
    assert 'демо' in refused[0].json()['detail']
    assert client.get('/api/audit').json()['items']


def test_demos_are_separate_and_real_accounts_are_untouched(client):
    open_demo(client)
    first = {item['id'] for item in client.get('/api/recovery/debtors').json()['items']}
    client.post('/api/auth/logout')
    client.cookies.clear()
    open_demo(client)
    second = {item['id'] for item in client.get('/api/recovery/debtors').json()['items']}
    assert first.isdisjoint(second)
    client.post('/api/auth/logout')
    client.cookies.clear()
    from tests.test_api import register
    register(client)
    assert client.get('/api/auth/me').json()['user']['demo_until'] is None
    assert client.get('/api/recovery/debtors').json()['items'] == []
    assert client.post('/api/workflow/invitations', json=dict(email='colleague@example.ru', role='accountant')).status_code != 403
