"""Organisation journal: who signed in and what they changed.

Every change request of a signed-in person is recorded after it is answered,
with the result. Reading the journal is open to the manager and the viewer
(an owner or an outside lawyer who checks the work); accountants do not see it.
"""
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query

from .database import database

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_log (
 id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL REFERENCES tenants(id),user_id TEXT,actor TEXT NOT NULL,
 action TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '',ok INTEGER NOT NULL,ip TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_log_tenant ON audit_log(tenant_id,created_at)
"""
WRITE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')
# Checking a file before upload changes nothing, so it is not a journal entry.
SKIP = re.compile(r'/(preview|check|calculate)$')
ID = r'[^/]+'
ACTIONS = (
    ('POST', r'/api/auth/logout', 'Выход'),
    ('POST', r'/api/recovery/report\.(csv|xlsx)', 'Выгрузка отчёта'),
    ('POST', r'/api/recovery/documents/zip', 'Скачаны документы архивом'),
    ('DELETE', r'/api/workflow/invitations/[^/]+', 'Отозвано приглашение'),
    ('POST', r'/api/auth/password', 'Смена пароля'),
    ('POST', r'/api/auth/confirm-email/send', 'Запрошено письмо для подтверждения почты'),
    ('POST', r'/api/invoices/import', 'Загрузка реестра'),
    ('POST', r'/api/invoices', 'Добавлен счёт'),
    ('POST', rf'/api/invoices/{ID}/payments', 'Отмечена оплата'),
    ('POST', rf'/api/invoices/{ID}/promise', 'Записано обещание оплаты'),
    ('POST', rf'/api/invoices/{ID}/status', 'Изменён статус счёта'),
    ('POST', rf'/api/invoices/{ID}/draft', 'Подготовлено письмо'),
    ('PATCH', rf'/api/messages/{ID}', 'Изменено письмо'),
    ('POST', rf'/api/messages/{ID}/approve', 'Письмо согласовано'),
    ('POST', rf'/api/messages/{ID}/send', 'Письмо отправлено'),
    ('POST', rf'/api/legal/documents/{ID}/review', 'Проверка документа юристом'),
    ('POST', rf'/api/legal/{ID}/milestones', 'Отмечен этап суда'),
    ('POST', r'/api/legal/.*', 'Работа с судебными документами'),
    ('POST', rf'/api/workflow/cases/{ID}/start', 'Дело запущено'),
    ('POST', rf'/api/workflow/cases/{ID}/pause', 'Дело на паузе'),
    ('POST', rf'/api/workflow/cases/{ID}/resume', 'Дело возобновлено'),
    ('POST', r'/api/workflow/invitations', 'Приглашение в команду'),
    ('POST', rf'/api/workflow/team/{ID}/role', 'Изменена роль сотрудника'),
    ('PUT', r'/api/workflow/policy', 'Изменены правила напоминаний'),
    ('PATCH', r'/api/settings', 'Изменены настройки'),
    ('POST', r'/api/organizations', 'Добавлена организация'),
    ('POST', rf'/api/organizations/{ID}/switch', 'Переключение организации'),
    ('POST', r'/api/organizations/documents', 'Добавлен документ организации'),
    ('DELETE', rf'/api/organizations/documents/{ID}', 'Удалён документ организации'),
    ('POST', r'/api/recovery/recognitions', 'Распознавание документа'),
    ('POST', rf'/api/portfolio/invoices/{ID}/evidence', 'Добавлен документ по долгу'),
    ('DELETE', rf'/api/portfolio/evidence/{ID}', 'Удалён документ по долгу'),
    ('POST', r'/api/commercial/.*', 'Заявка по тарифу'),
    ('PUT', rf'/api/recovery/dashboards/{ID}', 'Настройка графиков'),
    ('POST', r'/api/recovery/report-schedules', 'Создано расписание отчёта'),
    ('PUT', rf'/api/recovery/report-schedules/{ID}', 'Изменено расписание отчёта'),
    ('DELETE', rf'/api/recovery/report-schedules/{ID}', 'Удалено расписание отчёта'),
)


def initialize_schema(connection):
    for statement in SCHEMA_SQL.split(';'):
        if statement.strip():
            connection.execute(statement)


# Downloads and exports of client data are journaled like changes (who took what, when).
EXPORTS = (
    (r'/api/export', 'Выгрузка реестра'),
    (r'/api/recovery/debtors/[^/]+/package', 'Скачан пакет для суда'),
    (r'/api/recovery/documents/[^/]+/download', 'Скачан документ'),
    (r'/api/recovery/recognitions/[^/]+/file', 'Скачан распознанный документ'),
    (r'/api/legal/documents/[^/]+/download', 'Скачан документ'),
    (r'/api/portfolio/evidence/[^/]+/download', 'Скачан документ по долгу'),
    (r'/api/organizations/documents/[^/]+/download', 'Скачан документ организации'),
    (r'/api/portfolio/audit\.csv|/api/portfolio/.*export.*', 'Выгрузка журнала'),
    (r'/api/recovery/report\.(csv|xlsx)', 'Выгрузка отчёта'),
    (r'/api/audit', 'Просмотр журнала'),
)


def is_export(method, path):
    return method == 'GET' and any(re.fullmatch(pattern, path) for pattern, _ in EXPORTS)


def describe(method, path):
    if method == 'GET':
        return next((label for pattern, label in EXPORTS if re.fullmatch(pattern, path)), 'Просмотр')
    for verb, pattern, label in ACTIONS:
        if verb == method and re.fullmatch(pattern, path):
            return label
    return 'Изменение данных'


def write(connection, tenant_id, user_id, actor, action, detail, ok, ip):
    connection.execute('INSERT INTO audit_log(id,tenant_id,user_id,actor,action,detail,ok,ip,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (uuid.uuid4().hex, tenant_id, user_id, actor[:300], action, detail[:300], int(ok), ip[:64],
                        datetime.now(timezone.utc).isoformat()))


def actor_text(user):
    return f"{user['name']} <{user['email']}>" if user['name'] else user['email']


def record_request(config, user, method, path, status, ip):
    if (method not in WRITE_METHODS and not is_export(method, path)) or SKIP.search(path):
        return
    with database(config, write=True) as connection:
        write(connection, user['tenant_id'], user['id'], actor_text(user), describe(method, path), path, status < 400, ip)


def create_router(ctx):
    router = APIRouter(prefix='/api/audit', tags=['audit'])

    @router.get('')
    def journal(limit: int = Query(default=200, ge=1, le=1000), user=Depends(ctx.get_user)):
        if user['role'] not in ('manager', 'viewer'):
            ctx.problem(403, 'Журнал видят руководитель и наблюдатель')
        with database(ctx.config) as connection:
            rows = connection.execute('SELECT id,actor,action,detail,ok,ip,created_at FROM audit_log WHERE tenant_id=? ORDER BY created_at DESC,id LIMIT ?',
                                      (user['tenant_id'], limit)).fetchall()
        return {'items': [dict(row) | {'ok': bool(row['ok'])} for row in rows]}

    return router
