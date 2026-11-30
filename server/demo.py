"""Demo workspace: one click from the site, no registration.

Each visitor gets a separate temporary organisation filled with fictional debtors at every
stage, moved there by the same actions a real client uses. Nothing leaves the service from a
demo: sending letters, connecting mail, invitations, integrations, payments, AI and register
lookups are refused. The sign-in lasts a day."""
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request

DEMO_HOURS = 24
HOURLY_LIMIT = 200  # all visitors together; the per-address limit is the sign-in limit

SCHEMA = '''
CREATE TABLE IF NOT EXISTS demo_workspaces (
 tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), user_id TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS demo_workspaces_created ON demo_workspaces(created_at)
'''

# (method or None for any, path pattern): what a demo may not do.
REFUSED = (
    ('WRITE', r'/api/messages/[^/]+/send'),
    ('WRITE', r'/api/workflow/(mail/setup|invitations.*|inbound|contracts)'),
    ('WRITE', r'/api/auth/(password|confirm-email/send)'),
    ('WRITE', r'/api/mail/setup'),
    ('WRITE', r'/api/(integrations|commercial|partner|yandex|agent|negotiation|financing)(/.*)?'),
    ('WRITE', r'/api/recovery/report-schedules(/.*)?'),
    ('WRITE', r'/api/organizations'),
    ('ANY', r'/api/recovery/organization/lookup'),
)
REFUSAL = 'В демо-кабинете это недоступно: здесь ничего не уходит наружу. Создайте свой кабинет, чтобы подключить почту и сервисы'

ORGANIZATION = dict(full_name='ООО «Демо Поставка»', inn='7700000001', ogrn='1027700000001', legal_address='г. Москва, ул. Примерная, д. 1, офис 10',
                    bank_details='р/с 40702810000000000001 в АО «Банк», БИК 044525000', signatory='Генеральный директор А. А. Примеров', poa_number='Д-1')

# name, inn, amount in kopeks, days overdue, scenario
DEBTORS = (
    ('ООО «Северный ветер»', '7801000001', 18_450_000, 12, 'new'),
    ('ООО «Ладога-Опт»', '7802000002', 9_630_000, 26, 'reminders'),
    ('ООО «Цветная линия»', '7803000003', 14_200_000, 41, 'promise'),
    ('ООО «Техстрой-Юг»', '6101000004', 41_200_000, 78, 'ready_for_court'),
    ('ООО «Вектор Логистик»', '1601000005', 26_875_000, 95, 'filed'),
    ('ООО «Балтийская мануфактура»', '3901000006', 53_500_000, 160, 'enforcement'),
    ('ООО «Меридиан»', '5401000007', 7_420_000, 33, 'paid'),
)


def initialize_schema(connection):
    for statement in SCHEMA.split(';'):
        if statement.strip():
            connection.execute(statement)


def until(connection, tenant_id):
    row = connection.execute('SELECT expires_at FROM demo_workspaces WHERE tenant_id=?', (tenant_id,)).fetchone()
    return row['expires_at'] if row else None


def refused(connection, tenant_id, method, path):
    import re
    if not until(connection, tenant_id):
        return False
    write = method not in ('GET', 'HEAD', 'OPTIONS')
    return any((kind == 'ANY' or write) and re.fullmatch(pattern, path) for kind, pattern in REFUSED)


def _patch(connection, tenant, key, details):
    from . import recovery
    view, _ = recovery.load_view(connection, tenant, key, mutate=True)
    state = view['_state']
    merged = json.loads(state.get('details_json') or '{}') | details
    recovery.upsert_state(connection, tenant, key, state['status'], dict(details_json=json.dumps(merged, ensure_ascii=False)), case_id=view['case_id'])


def seed(connection, tenant, user):
    """Fictional debtors moved through the real rules; a failed scenario leaves a plain debtor."""
    from . import finance, recovery
    from . import recovery_rules as rules
    from .business_time import business_today
    from .finance_imports import create_invoice
    from .recovery import ActionInput, apply_action
    from .recovery_writ import WritPaymentInput, record as writ_record

    today = business_today()
    stamp = datetime.now(timezone.utc).isoformat()
    connection.execute('INSERT INTO recovery_organization VALUES(?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET data_json=excluded.data_json',
                       (tenant, json.dumps(ORGANIZATION, ensure_ascii=False), stamp))

    def act(key, action, **data):
        apply_action(connection, tenant, key, ActionInput(action=action, **data), user['id'], user['name'], 'manager')

    def claim(key, days_ago):
        act(key, 'start')
        act(key, 'prepare_claim')
        act(key, 'send_claim', sent_on=str(today - timedelta(days=days_ago)), reference='80091' + str(10_000_000 + days_ago))
        view, _ = recovery.load_view(connection, tenant, key, mutate=True)
        recovery.upsert_state(connection, tenant, key, view['_state']['status'], dict(claim_sent_on=str(today - timedelta(days=days_ago))), case_id=view['case_id'])

    for index, (name, inn, amount, overdue, scenario) in enumerate(DEBTORS, start=1):
        due = today - timedelta(days=overdue)
        invoice = create_invoice(connection, tenant, dict(company=name, inn=inn, email=f'buh{index}@example.com', number=f'СЧ-{100 + index}',
                                                           issued_on=str(due - timedelta(days=30)), due_on=str(due), amount=amount,
                                                           notes='Поставка по договору'))
        key = invoice['counterparty_id']
        for kind, reference in (('contract', f'Договор поставки № {20 + index} от {(due - timedelta(days=60)).strftime("%d.%m.%Y")}'),
                                ('performance', f'УПД № {300 + index} от {(due - timedelta(days=30)).strftime("%d.%m.%Y")}')):
            connection.execute('INSERT INTO portfolio_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                               (secrets.token_hex(16), tenant, invoice['id'], kind, reference, str(due - timedelta(days=30)), '', '', '', '', stamp, user['id']))
        _patch(connection, tenant, key, dict(legal_address=f'г. Санкт-Петербург, ул. Образцовая, д. {index}', ogrn=f'102780000000{index}',
                                             contract=f'№ {20 + index} от {(due - timedelta(days=60)).strftime("%d.%m.%Y")}',
                                             performance_documents=f'УПД № {300 + index}', contact_person='Бухгалтерия',
                                             court_name='Арбитражный суд города Санкт-Петербурга и Ленинградской области',
                                             court_address='г. Санкт-Петербург, Суворовский пр., д. 50/52'))
        try:
            if scenario == 'reminders':
                act(key, 'start')
            elif scenario == 'promise':
                act(key, 'start')
                act(key, 'promise', promise_date=str(today + timedelta(days=5)), promise_amount=amount, note='Обещали оплатить после поступления от заказчика')
            elif scenario == 'ready_for_court':
                claim(key, 35)
            elif scenario == 'filed':
                claim(key, 50)
                act(key, 'to_court')
                act(key, 'set_route', route=rules.COURT_ORDER)
                act(key, 'duty_paid', reference='Платёжное поручение № 412')
                act(key, 'send_to_lawyer')
                act(key, 'lawyer_approve')
                act(key, 'file', filed_on=str(today - timedelta(days=6)), reference='Мой арбитр, заявление № 1123')
            elif scenario == 'enforcement':
                claim(key, 120)
                act(key, 'to_court')
                act(key, 'set_route', route=rules.COURT_ORDER)
                act(key, 'duty_paid', reference='Платёжное поручение № 377')
                act(key, 'send_to_lawyer')
                act(key, 'lawyer_approve')
                act(key, 'file', filed_on=str(today - timedelta(days=70)), reference='Мой арбитр, заявление № 998')
                act(key, 'order_issued', case_number='А56-10422/2026', act_on=str(today - timedelta(days=55)))
                act(key, 'to_enforcement')
                act(key, 'send_fssp', reference='ОСП по Центральному району')
                writ_record(connection, tenant, key, None, WritPaymentInput(amount=15_000_000, paid_on=today - timedelta(days=9), source='fssp',
                                                                           reference='Платёжное поручение ФССП № 5521'), user | dict(role='manager'))
            elif scenario == 'paid':
                act(key, 'start')
                finance.record_manual_payment(connection, tenant, invoice['id'], amount, str(today - timedelta(days=3)), 'Платёжное поручение № 88', user['id'])
        except Exception:  # noqa: BLE001 — a demo must open even if one scenario stops early
            import logging
            logging.getLogger('mandato').exception('Demo scenario %s stopped', scenario)


def start(config, create_session, identifier, password_hash):
    from .database import database
    from fastapi import HTTPException
    now = datetime.now(timezone.utc)
    with database(config, write=True) as connection:
        recent = connection.execute('SELECT COUNT(*) AS n FROM demo_workspaces WHERE created_at>?', ((now - timedelta(hours=1)).isoformat(),)).fetchone()['n']
        if recent >= HOURLY_LIMIT:
            raise HTTPException(429, 'Демо-кабинетов сейчас слишком много. Попробуйте через час')
        tenant_id, user_id = identifier(), identifier()
        company = 'ООО «Демо Поставка»'
        user = dict(id=user_id, tenant_id=tenant_id, name='Гость', company=company, email=f'demo-{user_id[:12]}@example.com')
        connection.execute('INSERT INTO tenants VALUES(?,?,?)', (tenant_id, company, now.isoformat()))
        connection.execute('INSERT INTO users VALUES(?,?,?,?,?,?)', (user_id, tenant_id, user['name'], user['email'], password_hash, now.isoformat()))
        connection.execute('INSERT INTO workflow_memberships VALUES(?,?,?,?)', (user_id, tenant_id, 'manager', now.isoformat()))
        connection.execute('INSERT INTO settings(tenant_id,sender_name,reply_to) VALUES(?,?,?)', (tenant_id, company, user['email']))
        connection.execute('INSERT INTO email_confirmations(user_id,email,confirmed_at) VALUES(?,?,?)', (user_id, user['email'], now.isoformat()))
        expires = now + timedelta(hours=DEMO_HOURS)
        connection.execute('INSERT INTO demo_workspaces VALUES(?,?,?,?)', (tenant_id, user_id, now.isoformat(), expires.isoformat()))
        seed(connection, tenant_id, user)
        response = create_session(connection, user, config, 201)
        connection.execute('UPDATE sessions SET expires_at=? WHERE user_id=?', (expires.isoformat(), user_id))
    return response


def create_router(ctx):
    router = APIRouter(prefix='/api/demo', tags=['demo'])

    @router.post('', status_code=201)
    def open_demo(request: Request):
        main = __import__('server.main', fromlist=['create_session'])
        return start(ctx.config, main.create_session, ctx.identifier, main.PASSWORDS.hash(secrets.token_urlsafe(32)))

    return router
