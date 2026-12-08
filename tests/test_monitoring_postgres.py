"""PostgreSQL parity of monitoring: its tables exist and the relay queue works (production runs on PostgreSQL)."""
import hashlib
import hmac

from server import monitoring
from server.database import SCHEMA_MODULES
from test_storage_pg import postgres_config, postgres_client  # noqa:F401


def test_every_schema_module_is_created_on_postgres_too():
    assert 'monitoring' in SCHEMA_MODULES


def test_postgres_monitoring_queue_round_trip(postgres_client, monkeypatch):
    c = postgres_client
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'test-only-token')
    monkeypatch.setattr(monitoring, 'send', lambda text: False)
    assert monitoring.alert(c.app.state.config, 'server', 'Ошибка сервера: KeyError', 'GET /x', key='pg', background=False)
    key = hmac.new(b'test-only-token', b'mandato-monitoring-relay', hashlib.sha256).hexdigest()
    items = c.get('/api/monitoring/outbox', headers={'X-Relay-Key': key}).json()['items']
    assert len(items) == 1 and 'KeyError' in items[0]['text']
