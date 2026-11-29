"""Money received under a court act: from the bailiffs' deposit account, from the
debtor's bank on a writ, or from the debtor directly.

One receipt first pays the open invoices of the case (oldest due first) through
ordinary ledger payments, then the rest of the award (interest under art. 395 and
the state duty), which the invoice ledger cannot hold. The case closes by itself
when nothing of the award is left. A receipt can never exceed what is left of the
award, and a linked bank statement row can never be spent twice. Amounts are kopeks.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends
from pydantic import Field, StrictInt

from . import finance as f
from . import recovery_rules as rules
from .business_time import business_today
from .models import Input

SCHEMA = '''
CREATE TABLE IF NOT EXISTS recovery_writ_payments (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL, case_id TEXT NOT NULL DEFAULT '',
 amount INTEGER NOT NULL CHECK(amount>0), invoice_amount INTEGER NOT NULL CHECK(invoice_amount>=0), award_amount INTEGER NOT NULL CHECK(award_amount>=0),
 paid_on TEXT NOT NULL, source TEXT NOT NULL, reference TEXT NOT NULL, bank_payment_id TEXT,
 reversed_at TEXT, reversed_by TEXT, reverse_reason TEXT NOT NULL DEFAULT '',
 created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(tenant_id,counterparty_id,reference)
);
CREATE INDEX IF NOT EXISTS recovery_writ_payments_debtor ON recovery_writ_payments(tenant_id,counterparty_id,paid_on)
'''
SOURCES = {'fssp': 'ФССП', 'bank': 'Банк должника по листу', 'debtor': 'Должник напрямую'}


class WritPaymentInput(Input):
    amount: Annotated[StrictInt, Field(gt=0, le=1_000_000_000_000_000)]
    paid_on: date
    source: Literal['fssp', 'bank', 'debtor']
    reference: str = Field(min_length=1, max_length=200)
    bank_payment_id: str | None = Field(default=None, max_length=100)


class ReverseInput(Input):
    reason: str = Field(min_length=1, max_length=2000)


def initialize_schema(connection):
    for statement in SCHEMA.split(';'):
        if statement.strip():
            connection.execute(statement)


def rows(connection, tenant, debtor_id, case_id=None):
    query = 'SELECT * FROM recovery_writ_payments WHERE tenant_id=? AND counterparty_id=?'
    args = [tenant, debtor_id]
    if case_id:
        query += ' AND case_id=?'
        args.append(case_id)
    return [dict(row) | dict(source_label=SOURCES.get(row['source'], row['source'])) for row in connection.execute(query + ' ORDER BY paid_on DESC,created_at DESC', tuple(args))]


def open_bank_payments(connection, tenant):
    """Statement rows with money not yet spread over invoices or writs."""
    return [f.bank_view(row) for row in connection.execute(
        'SELECT * FROM finance_bank_payments WHERE tenant_id=? AND confirmed=1 AND amount-allocated_amount-returned_amount>0 ORDER BY paid_on DESC,created_at DESC LIMIT 50', (tenant,))]


def _save_details(connection, tenant, view, details):
    from .recovery import upsert_state
    upsert_state(connection, tenant, view['id'], view['_state']['status'], dict(details_json=json.dumps(details, ensure_ascii=False)), case_id=view.get('case_id'))


def record(connection, tenant, debtor_id, case_id, data: WritPaymentInput, user):
    from .recovery import load_view, log, money
    view, _ = load_view(connection, tenant, debtor_id, case_id, mutate=True)
    # A repeated request with the same receipt number returns the receipt already recorded.
    old = connection.execute('SELECT * FROM recovery_writ_payments WHERE tenant_id=? AND counterparty_id=? AND reference=?', (tenant, debtor_id, data.reference)).fetchone()
    if old:
        if old['amount'] != data.amount or old['source'] != data.source:
            f.fail(409, 'Поступление с таким номером уже внесено с другими данными')
        return dict(old)
    if view['stage'] == rules.CLOSED:
        f.fail(409, 'Дело закрыто')
    state = view['_state']
    details = json.loads(state.get('details_json') or '{}')
    left = rules.award_remaining(details, view['balance'])
    if left is None:
        f.fail(409, 'Сначала внесите судебный акт или лист: без присуждённой суммы поступление не к чему отнести')
    stamp, case_key = f.timestamp(), view.get('case_id') or ''
    if data.amount > left:
        f.fail(422, f'Сумма больше остатка по судебному акту: осталось {money(left)} ₽')
    paid_on = str(data.paid_on)
    if data.paid_on > business_today():
        f.fail(422, 'Дата поступления не может быть в будущем')
    bank_id = data.bank_payment_id
    if bank_id:
        bank = connection.execute('SELECT * FROM finance_bank_payments WHERE id=? AND tenant_id=? AND confirmed=1', (bank_id, tenant)).fetchone()
        if bank is None:
            f.fail(404, 'Банковское поступление не найдено')
        paid_on = bank['paid_on']  # The statement is the source of the date.
        changed = connection.execute('UPDATE finance_bank_payments SET allocated_amount=allocated_amount+? WHERE id=? AND tenant_id=? AND amount-allocated_amount-returned_amount>=?',
                                     (data.amount, bank_id, tenant, data.amount))
        if changed.rowcount != 1:
            f.fail(422, 'В выбранном поступлении из выписки нет столько нераспределённых денег')
    writ_id = f.uid()
    rest = data.amount
    # Principal first, then interest and duty (art. 319 of the Civil Code as read by the Supreme Court, Plenum 54 § 37).
    for item in sorted((item for item in view['_invoices'] if item['balance'] > 0), key=lambda item: (item['due_on'], item['id'])):
        if rest <= 0:
            break
        part = min(rest, item['balance'])
        changed = connection.execute('UPDATE invoices SET paid_amount=paid_amount+? WHERE id=? AND tenant_id=? AND amount+adjustment_amount-paid_amount>=?', (part, item['id'], tenant, part))
        if changed.rowcount != 1:
            f.fail(409, 'Остаток счёта изменился, обновите карточку')
        connection.execute('INSERT INTO payments(id,tenant_id,invoice_id,amount,paid_on,reference,created_at,bank_payment_id,reversed_amount) VALUES(?,?,?,?,?,?,?,?,0)',
                           (f.uid(), tenant, item['id'], part, paid_on, 'writ:' + writ_id, stamp, bank_id))
        f.bump(connection, tenant, item['id'])
        f.sync_promises(connection, tenant, item['id'], part)
        f.emit(connection, tenant, item['id'], 'writ_payment', 'Поступление по судебному акту', f'{money(part)} ₽ · {SOURCES[data.source]} · {data.reference}')
        rest -= part
    invoice_part = data.amount - rest
    details['award_paid_extra'] = (details.get('award_paid_extra') or 0) + rest
    details['last_writ_payment_on'] = max(paid_on, details.get('last_writ_payment_on') or '')
    _save_details(connection, tenant, view, details)
    connection.execute('INSERT INTO recovery_writ_payments(id,tenant_id,counterparty_id,case_id,amount,invoice_amount,award_amount,paid_on,source,reference,bank_payment_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (writ_id, tenant, debtor_id, case_key, data.amount, invoice_part, rest, paid_on, data.source, data.reference, bank_id, user['id'], stamp))
    status = view['_state']['status']
    log(connection, tenant, debtor_id, 'writ_payment', status, status, f'{money(data.amount)} ₽ · {SOURCES[data.source]} · {data.reference}', user['id'], user['name'], case_id=view.get('case_id'))
    return dict(connection.execute('SELECT * FROM recovery_writ_payments WHERE id=?', (writ_id,)).fetchone())


def reverse(connection, tenant, writ_id, data: ReverseInput, user):
    """Undo a receipt entered by mistake: the invoice payments, the award part and the statement link."""
    from .recovery import load_view, log, money
    row = connection.execute('SELECT * FROM recovery_writ_payments WHERE id=? AND tenant_id=?', (writ_id, tenant)).fetchone()
    if row is None:
        f.fail(404, 'Поступление не найдено')
    if row['reversed_at']:
        f.fail(409, 'Поступление уже отменено')
    view, _ = load_view(connection, tenant, row['counterparty_id'], row['case_id'] or None, mutate=True)
    released = 0
    for payment in connection.execute("SELECT * FROM payments WHERE tenant_id=? AND reference=?", (tenant, 'writ:' + writ_id)).fetchall():
        open_amount = payment['amount'] - payment['reversed_amount']
        if open_amount <= 0:
            continue
        connection.execute('UPDATE payments SET reversed_amount=reversed_amount+? WHERE id=? AND tenant_id=?', (open_amount, payment['id'], tenant))
        connection.execute('UPDATE invoices SET paid_amount=paid_amount-? WHERE id=? AND tenant_id=?', (open_amount, payment['invoice_id'], tenant))
        connection.execute('INSERT INTO finance_reversals VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (f.uid(), tenant, payment['id'], payment['invoice_id'], open_amount, 'correction', data.reason, payment['paid_on'], user['id'], f.timestamp()))
        f.bump(connection, tenant, payment['invoice_id'])
        f.sync_promises(connection, tenant, payment['invoice_id'], -open_amount)
        f.emit(connection, tenant, payment['invoice_id'], 'payment_reversed', 'Поступление по судебному акту отменено', data.reason)
        released += open_amount
    if row['bank_payment_id']:
        connection.execute('UPDATE finance_bank_payments SET allocated_amount=allocated_amount-? WHERE id=? AND tenant_id=?',
                           (released + row['award_amount'], row['bank_payment_id'], tenant))
    details = json.loads(view['_state'].get('details_json') or '{}')
    details['award_paid_extra'] = max(0, (details.get('award_paid_extra') or 0) - row['award_amount'])
    _save_details(connection, tenant, view, details)
    connection.execute('UPDATE recovery_writ_payments SET reversed_at=?,reversed_by=?,reverse_reason=? WHERE id=? AND tenant_id=?',
                       (f.timestamp(), user['id'], data.reason, writ_id, tenant))
    status = view['_state']['status']
    log(connection, tenant, row['counterparty_id'], 'writ_payment_reversed', status, status, f"{money(row['amount'])} ₽ · {data.reason}", user['id'], user['name'], case_id=view.get('case_id'))
    return dict(ok=True)


def add_routes(router, ctx):
    @router.post('/debtors/{debtor_id}/writ-payments', status_code=201)
    def add_payment(debtor_id: str, data: WritPaymentInput, case_id: str | None = None, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            return record(c, user['tenant_id'], debtor_id, case_id, data, user)

    @router.get('/bank-payments/open')
    def bank_open(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            return dict(items=open_bank_payments(c, user['tenant_id']))

    @router.post('/writ-payments/{writ_id}/reverse')
    def reverse_payment(writ_id: str, data: ReverseInput, user=Depends(ctx.get_user)):
        if user['role'] != 'manager':
            ctx.problem(403, 'Отменить поступление может руководитель')
        with ctx.database(ctx.config, write=True) as c:
            return reverse(c, user['tenant_id'], writ_id, data, user)
