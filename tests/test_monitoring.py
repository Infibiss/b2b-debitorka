"""Errors reach the team once per problem, without personal data; server health reports changes only."""
import importlib.util
import json
import os
import time
from pathlib import Path

from server import courts, monitoring
from server.database import database
from tests.test_api import client, register  # noqa: F401


def events(client):
    with database(client.app.state.config) as c:
        return [dict(row) for row in c.execute('SELECT * FROM monitoring_events ORDER BY first_at')]


def test_same_problem_is_sent_once_then_only_after_the_quiet_period(client, monkeypatch):
    sent = []
    monkeypatch.setattr(monitoring, 'send', lambda text: sent.append(text) or True)
    config = client.app.state.config
    assert monitoring.alert(config, 'server', 'Ошибка сервера: KeyError', 'GET /x', key='k1', background=False)
    assert not monitoring.alert(config, 'server', 'Ошибка сервера: KeyError', 'GET /x', key='k1', background=False)
    assert len(sent) == 1 and events(client)[0]['count'] == 2
    with database(config, write=True) as c:
        c.execute("UPDATE monitoring_events SET notified_at='2020-01-01T00:00:00+00:00' WHERE key='k1'")
    assert monitoring.alert(config, 'server', 'Ошибка сервера: KeyError', 'GET /x', key='k1', background=False)
    assert 'Повторов: 3' in sent[-1]


def test_server_failure_is_recorded_with_place_but_without_its_text(client, monkeypatch):
    register(client)
    monkeypatch.setattr(monitoring, 'send', lambda text: True)

    def broken():
        raise RuntimeError('ivanov@example.ru secret')
    monkeypatch.setattr(courts, 'directory', broken)
    monkeypatch.setattr('server.recovery.court_directory', broken)
    from fastapi.testclient import TestClient
    browser = TestClient(client.app, raise_server_exceptions=False)
    browser.cookies.update(client.cookies)
    response = browser.get('/api/recovery/courts')
    assert response.status_code == 500 and response.json()['code']
    row = next(item for item in events(client) if item['kind'] == 'server')
    assert row['title'] == 'Ошибка сервера: RuntimeError'
    assert 'GET /api/recovery/courts' in row['detail'] and 'tests/test_monitoring.py' in row['detail']
    assert 'ivanov' not in row['title'] + row['detail'] and 'secret' not in row['detail']


def test_browser_error_needs_a_session_and_keeps_only_file_and_section(client, monkeypatch):
    monkeypatch.setattr(monitoring, 'send', lambda text: True)
    payload = dict(message='TypeError: x is undefined', source='https://mandato.ru/assets/index-abc.js?v=1', line=12, page='debtors&debtor=42')
    assert client.post('/api/monitoring/client-error', json=payload).status_code in (401, 403)
    register(client)
    assert client.post('/api/monitoring/client-error', json=payload).status_code == 204
    row = next(item for item in events(client) if item['kind'] == 'client')
    assert row['title'] == 'Ошибка в браузере: TypeError: x is undefined' and row['detail'] == 'index-abc.js:12 · debtors&debtor=42'


def load_health():
    path = Path(__file__).resolve().parents[1] / 'infra' / 'yandex' / 'health_check.py'
    spec = importlib.util.spec_from_file_location('health_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_server_health_reports_a_problem_once_and_its_recovery(tmp_path, monkeypatch):
    health = load_health()
    sent = []
    monkeypatch.setattr(health, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(health, 'BACKUPS', tmp_path)
    monkeypatch.setattr(health, 'DEPLOY_STATE', tmp_path / 'deploy.json')
    monkeypatch.setattr(health, 'OPERATOR_FLAG', tmp_path / 'flag')
    monkeypatch.setattr(health, 'send', lambda config, text: sent.append(text))
    monkeypatch.setattr(health, 'check_site', lambda: None)
    monkeypatch.setattr(health, 'check_containers', lambda: None)
    monkeypatch.setattr(health, 'check_cert', lambda: (None, 60))
    old = tmp_path / 'agentpay-20261201T000000Z-1.dump'
    old.write_bytes(b'x')
    os.utime(old, (time.time() - 30 * 3600, time.time() - 30 * 3600))
    health.main()
    health.main()
    problems = [text for text in sent if 'бэкап' in text and 'Восстановлено' not in text and 'в порядке' not in text]
    assert len(problems) == 1 and '30 ч назад' in problems[0]
    (tmp_path / 'agentpay-20261208T000000Z-2.dump').write_bytes(b'x')
    health.main()
    assert any(text.startswith('Mandato · сервер\nВосстановлено: Последний бэкап базы 30 ч назад') for text in sent)
    assert 'backup' not in json.loads((tmp_path / 'state.json').read_text())


def test_closed_perimeter_keeps_alerts_inside(monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'test-only')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-1')
    monkeypatch.setenv('MANDATO_OFFLINE', 'true')
    assert not monitoring.configured() and monitoring.send('x') is False
    monkeypatch.setenv('MANDATO_OFFLINE', 'false')
    assert monitoring.configured()


def test_relay_reads_and_acknowledges_the_queue_with_the_derived_key(client, monkeypatch):
    import hashlib
    import hmac
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'test-only-token')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-1')
    monkeypatch.setattr(monitoring, 'send', lambda text: False)  # the VM cannot reach Telegram
    config = client.app.state.config
    assert monitoring.alert(config, 'server', 'Ошибка сервера: KeyError', 'GET /x', key='relay', background=False)
    key = hmac.new(b'test-only-token', b'mandato-monitoring-relay', hashlib.sha256).hexdigest()
    origin = {'Origin': client.app.state.config.app_url} if client.app.state.config.app_url else {}
    assert client.get('/api/monitoring/outbox').status_code == 404
    assert client.get('/api/monitoring/outbox', headers={'X-Relay-Key': 'wrong'}).status_code == 404
    items = client.get('/api/monitoring/outbox', headers={'X-Relay-Key': key}).json()['items']
    assert len(items) == 1 and 'KeyError' in items[0]['text']
    # The host health check queues its own messages the same way.
    assert client.post('/api/monitoring/outbox', json={'text': 'Mandato · сервер\nДиск заполнен на 90%'}, headers={'X-Relay-Key': key, **origin}).status_code == 204
    items = client.get('/api/monitoring/outbox', headers={'X-Relay-Key': key}).json()['items']
    assert len(items) == 2
    assert client.post('/api/monitoring/outbox/ack', json={'ids': [row['id'] for row in items]}, headers={'X-Relay-Key': key, **origin}).status_code == 204
    assert client.get('/api/monitoring/outbox', headers={'X-Relay-Key': key}).json()['items'] == []
    monkeypatch.setenv('MANDATO_OFFLINE', 'true')
    assert client.get('/api/monitoring/outbox', headers={'X-Relay-Key': key}).status_code == 404
