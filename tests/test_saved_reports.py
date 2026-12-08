"""Own reports kept under a name: personal by default, team-wide only by a manager."""
from tests.test_recovery import client, ready  # noqa: F401

REPORT = dict(name='Просрочка больше 60 дней', columns=['name', 'balance', 'days'], stage='pretrial', min_days=60)


def test_report_is_saved_updated_and_deleted(client):
    ready(client)
    created = client.post('/api/recovery/saved-reports', json=REPORT)
    assert created.status_code == 201, created.text
    key = created.json()['id']
    [item] = client.get('/api/recovery/saved-reports').json()['items']
    assert item == dict(id=key, name=REPORT['name'], columns=REPORT['columns'], stage='pretrial', min_days=60, shared=False, mine=True)
    assert client.put(f'/api/recovery/saved-reports/{key}', json=REPORT | dict(name='Больше 90', min_days=90)).status_code == 200
    assert client.get('/api/recovery/saved-reports').json()['items'][0]['min_days'] == 90
    assert client.delete(f'/api/recovery/saved-reports/{key}').status_code == 200
    assert client.get('/api/recovery/saved-reports').json()['items'] == []


def test_report_rejects_unknown_columns_and_foreign_keys(client):
    ready(client)
    assert client.post('/api/recovery/saved-reports', json=REPORT | dict(columns=['name', 'password'])).status_code == 422
    assert client.post('/api/recovery/saved-reports', json=REPORT | dict(name='')).status_code == 422
    assert client.put('/api/recovery/saved-reports/missing', json=REPORT).status_code == 404
    assert client.delete('/api/recovery/saved-reports/missing').status_code == 404


def test_shared_report_is_visible_to_the_manager_who_made_it(client):
    ready(client)
    assert client.post('/api/recovery/saved-reports', json=REPORT | dict(shared=True)).status_code == 201
    assert client.get('/api/recovery/saved-reports').json()['items'][0]['shared'] is True


def test_another_organisation_sees_and_touches_none_of_them(client):
    from tests.test_api import register
    ready(client)
    key = client.post('/api/recovery/saved-reports', json=REPORT | dict(shared=True)).json()['id']
    client.post('/api/auth/logout')
    register(client, 'other@example.ru')
    assert client.get('/api/recovery/saved-reports').json()['items'] == []
    assert client.put(f'/api/recovery/saved-reports/{key}', json=REPORT).status_code == 404
    assert client.delete(f'/api/recovery/saved-reports/{key}').status_code == 404
