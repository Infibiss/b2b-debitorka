"""PostgreSQL parity of saved reports: the new table is created and the routes work the same."""
from test_storage_pg import postgres_config, postgres_client  # noqa:F401


def test_postgres_saved_report_round_trip(postgres_client):
    c = postgres_client
    body = dict(name='Больше 60 дней', columns=['name', 'balance'], stage='', min_days=60, shared=True)
    created = c.post('/api/recovery/saved-reports', json=body)
    assert created.status_code == 201, created.text
    key = created.json()['id']
    assert c.get('/api/recovery/saved-reports').json()['items'][0]['shared'] is True
    assert c.put(f'/api/recovery/saved-reports/{key}', json=body | dict(name='Больше 90', min_days=90)).status_code == 200
    assert c.get('/api/recovery/saved-reports').json()['items'][0]['min_days'] == 90
    assert c.delete(f'/api/recovery/saved-reports/{key}').status_code == 200
    assert c.get('/api/recovery/saved-reports').json()['items'] == []
