"""Read-only viewer role and the organisation journal of sign-ins and changes."""
import sqlite3

from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from server.database import database

PASSWORD = 'Correct-horse-24!'


def sign_in(client, email):
    client.post('/api/auth/logout')
    response = client.post('/api/auth/login', json={'email': email, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response.json()


def invite(client, email, role):
    invitation = client.post('/api/workflow/invitations', json={'email': email, 'role': role})
    assert invitation.status_code == 201, invitation.text
    accepted = client.post('/api/workflow/invitations/accept', json={'token': invitation.json()['token'], 'name': 'Ольга', 'password': PASSWORD})
    assert accepted.status_code == 201 and accepted.json()['role'] == role
    return accepted.json()['user']['id']


def test_viewer_sees_everything_and_changes_nothing(client):
    register(client)
    item = invoice(client)
    invite(client, 'owner@example.ru', 'viewer')
    assert sign_in(client, 'owner@example.ru')['user']['role'] == 'viewer'
    assert client.get('/api/invoices').json()['items'][0]['id'] == item['id']
    assert client.get(f"/api/invoices/{item['id']}").status_code == 200
    assert client.get('/api/workflow/team').json()['role'] == 'viewer'
    for method, path, body in (('post', '/api/invoices', {}), ('post', f"/api/invoices/{item['id']}/payments", {}),
                               ('post', '/api/workflow/invitations', {'email': 'x@example.ru'}), ('patch', '/api/settings', {})):
        refused = getattr(client, method)(path, json=body)
        assert refused.status_code == 403 and 'Наблюдатель' in refused.json()['detail'], path
    assert len(client.get('/api/invoices').json()['items']) == 1
    journal = client.get('/api/audit').json()['items']
    assert any(entry['action'] == 'Добавлен счёт' and not entry['ok'] and 'owner@example.ru' in entry['actor'] for entry in journal)
    assert client.post('/api/auth/logout').status_code == 200


def test_manager_changes_roles_and_journal_is_private(client):
    register(client)
    accountant = invite(client, 'books@example.ru', 'accountant')
    sign_in(client, 'books@example.ru')
    assert client.get('/api/audit').status_code == 403
    assert client.post(f'/api/workflow/team/{accountant}/role', json={'role': 'manager'}).status_code == 403

    sign_in(client, 'finance@example.ru')
    me = client.get('/api/workflow/team').json()['me']
    assert client.post(f'/api/workflow/team/{me}/role', json={'role': 'viewer'}).status_code == 409
    assert client.post(f'/api/workflow/team/{accountant}/role', json={'role': 'owner'}).status_code == 422
    changed = client.post(f'/api/workflow/team/{accountant}/role', json={'role': 'viewer'})
    assert changed.status_code == 200 and changed.json()['role'] == 'viewer'
    assert client.post('/api/auth/login', json={'email': 'books@example.ru', 'password': 'wrong-password-1'}).status_code == 401
    client.headers['X-CSRF-Token'] = sign_in(client, 'finance@example.ru')['csrf_token']

    actions = [entry['action'] for entry in client.get('/api/audit').json()['items']]
    for expected in ('Вход', 'Неудачная попытка входа', 'Изменена роль сотрудника', 'Приглашение в команду', 'Выход'):
        assert expected in actions, expected

    other = register(client, 'stranger@example.ru')
    assert other['user']['role'] == 'manager'
    assert all('books@example.ru' not in entry['actor'] for entry in client.get('/api/audit').json()['items'])


def test_old_database_gains_viewer_role(tmp_path, monkeypatch):
    from server.database import initialize
    from server.main import create_app
    path = tmp_path / 'old.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_ENV', 'test')
    app = create_app()
    initialize(app.state.config)
    with sqlite3.connect(path) as raw:
        raw.execute('PRAGMA foreign_keys=OFF')
        raw.execute('DROP TABLE workflow_memberships')
        raw.execute("CREATE TABLE workflow_memberships (user_id TEXT PRIMARY KEY REFERENCES users(id),tenant_id TEXT NOT NULL REFERENCES tenants(id),role TEXT NOT NULL CHECK(role IN('manager','accountant')),created_at TEXT NOT NULL)")
        raw.execute('ALTER TABLE workflow_invitations DROP COLUMN role')
    initialize(app.state.config)
    with database(app.state.config) as connection:
        definition = connection.execute("SELECT sql FROM sqlite_master WHERE name='workflow_memberships'").fetchone()[0]
        assert "'viewer'" in definition
        assert any(row[1] == 'role' for row in connection.execute('PRAGMA table_info(workflow_invitations)'))
