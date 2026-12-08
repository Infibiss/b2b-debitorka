"""Several contacts per debtor: accounting, the director, a lawyer. One email is the address for letters.

The address for letters is written to all the debtor's invoices, so the mailing pipeline keeps one recipient per
case and all its checks. A contact marked «не актуален» never receives letters. A bounce (a delivery status
report that names one of our own outgoing Message-IDs) marks the address as not delivered, takes it off the
invoices and opens a task for a person: reminders stop until someone chooses another address.
"""
from __future__ import annotations

import re
from email.message import EmailMessage
from typing import Annotated, Literal

from fastapi import Depends
from pydantic import Field, field_validator

from . import finance as f
from .models import Input, valid_email

SCHEMA = '''
CREATE TABLE IF NOT EXISTS recovery_contacts (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL, kind TEXT NOT NULL,
 value TEXT NOT NULL, role TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', actual INTEGER NOT NULL DEFAULT 1,
 bounced_at TEXT, note TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(tenant_id,counterparty_id,kind,value)
);
CREATE INDEX IF NOT EXISTS recovery_contacts_debtor ON recovery_contacts(tenant_id,counterparty_id)
'''

Text = Annotated[str, Field(max_length=200)]


class ContactInput(Input):
    kind: Literal['email', 'phone']
    value: Annotated[str, Field(min_length=3, max_length=254)]
    role: Text = ''
    name: Text = ''
    actual: bool = True
    note: Annotated[str, Field(max_length=1000)] = ''

    @field_validator('value')
    @classmethod
    def strip(cls, value):
        return value.strip()


def normal(kind, value):
    if kind == 'email':
        return valid_email(value)
    digits = re.sub(r'\D', '', value)
    if not 10 <= len(digits) <= 15:
        raise ValueError('Телефон: от 10 до 15 цифр')
    return '+7' + digits[-10:] if len(digits) == 11 and digits[0] in '78' or len(digits) == 10 else '+' + digits


def mailing_email(connection, tenant, debtor_id):
    """The address letters go to now: one email shared by the debtor's open invoices, or ''."""
    emails = {row['email'] for row in connection.execute('SELECT email FROM invoices WHERE tenant_id=? AND counterparty_id=? AND amount+adjustment_amount-paid_amount>0',
                                                         (tenant, debtor_id))}
    return emails.pop() if len(emails) == 1 else ''


def set_mailing_email(connection, tenant, debtor_id, email, detail):
    """Write the address to every invoice of the debtor. Unsent drafts go back to drafts, like a manual contact change."""
    # An address that lived only on invoices stays in the contacts instead of disappearing.
    for row in connection.execute("SELECT DISTINCT email FROM invoices WHERE tenant_id=? AND counterparty_id=? AND email NOT IN ('',?)", (tenant, debtor_id, email)).fetchall():
        connection.execute("INSERT INTO recovery_contacts(id,tenant_id,counterparty_id,kind,value,role,created_by,created_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,counterparty_id,kind,value) DO NOTHING",
                           (f.uid(), tenant, debtor_id, 'email', row['email'], 'Из реестра', 'system', f.timestamp()))
    for row in connection.execute('SELECT id FROM invoices WHERE tenant_id=? AND counterparty_id=? AND email!=?', (tenant, debtor_id, email)).fetchall():
        connection.execute('UPDATE invoices SET email=? WHERE id=? AND tenant_id=?', (email, row['id'], tenant))
        f.bump(connection, tenant, row['id'], 'contact_changed')
        f.emit(connection, tenant, row['id'], 'contact_updated', 'Контакт обновлён', detail)
    connection.execute('UPDATE finance_counterparties SET email=? WHERE id=? AND tenant_id=?', (email, debtor_id, tenant))


def contacts(connection, tenant, debtor_id):
    """Stored contacts plus addresses that so far live only on invoices, so nothing the client loaded is hidden."""
    rows = [dict(row) for row in connection.execute('SELECT * FROM recovery_contacts WHERE tenant_id=? AND counterparty_id=? ORDER BY created_at,id', (tenant, debtor_id))]
    known = {(row['kind'], row['value']) for row in rows}
    for row in connection.execute("SELECT DISTINCT email FROM invoices WHERE tenant_id=? AND counterparty_id=? AND email!=''", (tenant, debtor_id)):
        if ('email', row['email']) not in known:
            rows.append(dict(id=None, kind='email', value=row['email'], role='Из реестра', name='', actual=1, bounced_at=None, note=''))
    current = mailing_email(connection, tenant, debtor_id)
    for row in rows:
        row['actual'] = bool(row['actual'])
        row['for_letters'] = row['kind'] == 'email' and row['value'] == current
    return dict(items=rows, mailing_email=current)


def debtor_exists(connection, tenant, debtor_id):
    if not connection.execute('SELECT 1 AS x FROM finance_counterparties WHERE id=? AND tenant_id=?', (debtor_id, tenant)).fetchone():
        f.fail(404, 'Должник не найден')


def save_contact(connection, tenant, debtor_id, data, user, key=None):
    debtor_exists(connection, tenant, debtor_id)
    try:
        value = normal(data.kind, data.value)
    except ValueError as error:
        f.fail(422, str(error))
    fields = (data.kind, value, data.role.strip(), data.name.strip(), int(data.actual), data.note.strip())
    try:
        if key:
            old = connection.execute('SELECT * FROM recovery_contacts WHERE id=? AND tenant_id=? AND counterparty_id=?', (key, tenant, debtor_id)).fetchone()
            if not old:
                f.fail(404, 'Контакт не найден')
            connection.execute('UPDATE recovery_contacts SET kind=?,value=?,role=?,name=?,actual=?,note=?,bounced_at=CASE WHEN value=? THEN bounced_at END WHERE id=? AND tenant_id=?',
                               (*fields, value, key, tenant))
            if old['kind'] == 'email' and old['value'] == mailing_email(connection, tenant, debtor_id) and (value != old['value'] or not data.actual):
                set_mailing_email(connection, tenant, debtor_id, value if data.actual else '', f"Адрес для писем: {old['value']} → {value if data.actual else 'не указан'}")
        else:
            key = f.uid()
            connection.execute('INSERT INTO recovery_contacts(id,tenant_id,counterparty_id,kind,value,role,name,actual,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                               (key, tenant, debtor_id, *fields, user['id'], f.timestamp()))
    except Exception as error:
        if 'unique' in str(error).lower() or 'duplicate' in str(error).lower():
            f.fail(409, 'Такой контакт уже есть')
        raise
    return key


def choose_for_letters(connection, tenant, debtor_id, key):
    row = connection.execute('SELECT * FROM recovery_contacts WHERE id=? AND tenant_id=? AND counterparty_id=?', (key, tenant, debtor_id)).fetchone()
    if not row:
        f.fail(404, 'Контакт не найден')
    if row['kind'] != 'email' or not row['actual']:
        f.fail(409, 'Для писем подходит только актуальная почта')
    previous = mailing_email(connection, tenant, debtor_id) or 'не указан'
    set_mailing_email(connection, tenant, debtor_id, row['value'], f"Адрес для писем: {previous} → {row['value']}")


def record_bounce(connection, tenant, job, recipient):
    """Delivery failed: the address stops receiving letters and a person decides what next."""
    from .workflow import _exception
    if recipient != job['recipient']:
        return False
    debtor_id = job['counterparty_id']
    stamp = f.timestamp()
    existing = connection.execute("SELECT id FROM recovery_contacts WHERE tenant_id=? AND counterparty_id=? AND kind='email' AND value=?", (tenant, debtor_id, recipient)).fetchone()
    if existing:
        connection.execute('UPDATE recovery_contacts SET actual=0,bounced_at=? WHERE id=?', (stamp, existing['id']))
    else:
        connection.execute("INSERT INTO recovery_contacts(id,tenant_id,counterparty_id,kind,value,role,actual,bounced_at,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (f.uid(), tenant, debtor_id, 'email', recipient, 'Из реестра', 0, stamp, '', 'system', stamp))
    if mailing_email(connection, tenant, debtor_id) == recipient:
        set_mailing_email(connection, tenant, debtor_id, '', f'Письмо на {recipient} не доставлено: адрес снят')
    _exception(connection, tenant, job['case_id'], job['invoice_id'], 'contact_bounced', f'Письмо на {recipient} не доставлено. Укажите другой адрес в контактах должника.', 'bounce:' + job['id'])
    return True


def bounce_of(msg: EmailMessage):
    """(our Message-ID, failed recipient) from a delivery status report, or None for any other message."""
    if msg.get_content_type() != 'multipart/report' or msg.get_param('report-type', '').lower() != 'delivery-status':
        return None
    status, original = None, None
    for part in msg.iter_parts():
        kind = part.get_content_type()
        if kind == 'message/delivery-status':
            text = '\n'.join(str(block) for block in part.get_payload()) if part.is_multipart() else part.get_payload(decode=True).decode('utf-8', 'replace')
            failed = re.search(r'^Action:\s*failed\s*$', text, re.I | re.M)
            target = re.search(r'^Final-Recipient:\s*rfc822\s*;\s*<?([^\s<>]+@[^\s<>]+)>?\s*$', text, re.I | re.M)
            if failed and target:
                status = target.group(1).lower()
        elif kind in ('message/rfc822', 'text/rfc822-headers', 'message/rfc822-headers'):
            payload = part.get_payload()
            inner = payload[0] if isinstance(payload, list) and payload else None
            header = str(inner.get('Message-ID', '')) if inner is not None else ''
            if not header:
                raw = part.get_payload(decode=True) or b''
                found = re.search(rb'^Message-ID:\s*(<[^<>\s]{1,250}>)', raw, re.I | re.M)
                header = found.group(1).decode() if found else ''
            if re.fullmatch(r'<[^<>\s]{1,250}>', header.strip()):
                original = header.strip()
    return (original, status) if original and status else None


def add_routes(router, ctx):
    @router.get('/debtors/{debtor_id}/contacts')
    def contact_list(debtor_id: str, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            debtor_exists(c, user['tenant_id'], debtor_id)
            return contacts(c, user['tenant_id'], debtor_id)

    @router.post('/debtors/{debtor_id}/contacts', status_code=201)
    def contact_add(debtor_id: str, data: ContactInput, for_letters: bool = False, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            key = save_contact(c, user['tenant_id'], debtor_id, data, user)
            if for_letters:
                choose_for_letters(c, user['tenant_id'], debtor_id, key)
            return contacts(c, user['tenant_id'], debtor_id)

    @router.put('/debtors/{debtor_id}/contacts/{key}')
    def contact_edit(debtor_id: str, key: str, data: ContactInput, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            save_contact(c, user['tenant_id'], debtor_id, data, user, key)
            return contacts(c, user['tenant_id'], debtor_id)

    @router.post('/debtors/{debtor_id}/contacts/{key}/for-letters')
    def contact_for_letters(debtor_id: str, key: str, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            choose_for_letters(c, user['tenant_id'], debtor_id, key)
            return contacts(c, user['tenant_id'], debtor_id)

    @router.delete('/debtors/{debtor_id}/contacts/{key}')
    def contact_delete(debtor_id: str, key: str, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            row = c.execute('SELECT * FROM recovery_contacts WHERE id=? AND tenant_id=? AND counterparty_id=?', (key, user['tenant_id'], debtor_id)).fetchone()
            if not row:
                ctx.problem(404, 'Контакт не найден')
            if row['kind'] == 'email' and row['value'] == mailing_email(c, user['tenant_id'], debtor_id):
                ctx.problem(409, 'Сначала выберите другой адрес для писем')
            c.execute('DELETE FROM recovery_contacts WHERE id=? AND tenant_id=?', (key, user['tenant_id']))
            return contacts(c, user['tenant_id'], debtor_id)
