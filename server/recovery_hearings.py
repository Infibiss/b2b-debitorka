"""Court hearings: the next hearing of a case in court, shown among its deadlines and reminded by mail.

The date lives in the case details (hearing_on, hearing_time, hearing_place). The worker mails the person
responsible the day before and on the day; without an assignee the company's managers get it. One reminder
per case per day, so restarts do not repeat it.
"""
from __future__ import annotations

import json
import logging
import os
import smtplib
from datetime import date, timedelta
from typing import Annotated

from fastapi import Depends
from pydantic import Field

from . import finance as f
from . import recovery_rules as rules
from .business_time import business_today
from .models import Input

Line = Annotated[str, Field(max_length=300)]


class HearingInput(Input):
    on: date | None = None
    time: Annotated[str, Field(max_length=5, pattern=r'^(([01]\d|2[0-3]):[0-5]\d)?$')] = ''
    place: Line = ''


def hearing_text(details):
    on = details.get('hearing_on')
    if not on:
        return ''
    text = date.fromisoformat(on).strftime('%d.%m.%Y') + (' в ' + details['hearing_time'] if details.get('hearing_time') else '')
    return text + (', ' + details['hearing_place'] if details.get('hearing_place') else '')


def save_hearing(connection, tenant, debtor_id, case_id, data, user):
    from .recovery import load_view, log, upsert_state
    view, _ = load_view(connection, tenant, debtor_id, case_id, mutate=True)
    if rules.stage_of(view['status']) != rules.COURT:
        f.fail(409, 'Заседание указывается, пока дело в суде')
    if data.on and data.on < business_today():
        f.fail(422, 'Дата заседания уже прошла')
    state = view['_state']
    details = json.loads(state.get('details_json') or '{}')
    for key in ('hearing_on', 'hearing_time', 'hearing_place', 'hearing_reminded_on'):
        details.pop(key, None)
    if data.on:
        details |= dict(hearing_on=str(data.on), hearing_time=data.time, hearing_place=data.place.strip())
    upsert_state(connection, tenant, debtor_id, state['status'], dict(details_json=json.dumps(details, ensure_ascii=False)), case_id=view['case_id'])
    detail = hearing_text(details) or 'Заседание снято'
    log(connection, tenant, debtor_id, 'hearing', state['status'], state['status'], detail, user['id'], user['name'], case_id=view['case_id'])
    return dict(ok=True, hearing=detail if data.on else '')


def recipients(connection, tenant, assignee_id):
    from .organizations import team
    people = team(connection, tenant)
    if assignee_id:
        chosen = [row['email'] for row in people if row['id'] == assignee_id]
        if chosen:
            return chosen
    managers = {row['user_id'] for row in connection.execute(
        "SELECT user_id FROM workflow_memberships WHERE tenant_id=? AND role='manager' UNION SELECT user_id FROM organization_memberships WHERE tenant_id=? AND role='manager'",
        (tenant, tenant))}
    return [row['email'] for row in people if row['id'] in managers]


def due_hearings(connection, today):
    """Case states with a hearing today or tomorrow that were not reminded today: (table, key, tenant, debtor, state)."""
    soon = {str(today), str(today + timedelta(days=1))}
    rows = []
    for row in connection.execute("SELECT tenant_id,counterparty_id,case_id,data_json FROM recovery_case_states WHERE data_json LIKE '%hearing_on%'"):
        state = json.loads(row['data_json'])
        rows.append(('case', row['case_id'], row['tenant_id'], row['counterparty_id'], state))
    for row in connection.execute("SELECT * FROM recovery_debtors WHERE details_json LIKE '%hearing_on%'"):
        rows.append(('debtor', row['counterparty_id'], row['tenant_id'], row['counterparty_id'], dict(row)))
    result = []
    for table, key, tenant, debtor, state in rows:
        details = json.loads(state.get('details_json') or '{}')
        if details.get('hearing_on') in soon and details.get('hearing_reminded_on') != str(today) and rules.stage_of(state.get('status', '')) == rules.COURT:
            result.append((table, key, tenant, debtor, state, details))
    return result


def mark_reminded(connection, table, key, tenant, state, details, today):
    details = details | dict(hearing_reminded_on=str(today))
    if table == 'debtor':
        connection.execute('UPDATE recovery_debtors SET details_json=? WHERE tenant_id=? AND counterparty_id=?', (json.dumps(details, ensure_ascii=False), tenant, key))
    else:
        state = state | dict(details_json=json.dumps(details, ensure_ascii=False))
        connection.execute('UPDATE recovery_case_states SET data_json=? WHERE tenant_id=? AND case_id=?', (json.dumps(state, ensure_ascii=False), tenant, key))


def run_hearing_reminders(config, send=None):
    """Mail the hearings of today and tomorrow. Returns how many reminders went out."""
    from .account_help import send_service_mail
    from .database import database
    send = send or send_service_mail
    if send is send_service_mail and not (os.getenv('AUTH_SMTP_HOST') and os.getenv('AUTH_SMTP_FROM')):
        return 0
    today, sent = business_today(), 0
    with database(config) as connection:
        due = due_hearings(connection, today)
    for table, key, tenant, debtor, state, details in due:
        with database(config) as connection:
            name = connection.execute('SELECT company FROM invoices WHERE tenant_id=? AND counterparty_id=? ORDER BY due_on LIMIT 1', (tenant, debtor)).fetchone()
            people = recipients(connection, tenant, state.get('assignee_id'))
        when = 'сегодня' if details['hearing_on'] == str(today) else 'завтра'
        case = state.get('case_number') or ''
        subject = f"Mandato: заседание {when} — {name['company'] if name else 'должник'}"
        body = (f"Судебное заседание {when}: {hearing_text(details)}.\n"
                f"Должник: {name['company'] if name else '—'}" + (f", дело № {case}" if case else '') + ".\n\nКарточка дела в Mandato: раздел «Должники», этап «Суд».")
        try:
            for email in people:
                send(email, subject, body)
        except (OSError, smtplib.SMTPException):  # One mailbox failure must not stop the others.
            logging.getLogger(__name__).error('Hearing reminder failed')
            continue
        with database(config, write=True) as connection:
            mark_reminded(connection, table, key, tenant, state, details, today)
        sent += 1
    return sent


def add_routes(router, ctx):
    @router.post('/debtors/{debtor_id}/hearing')
    def hearing(debtor_id: str, data: HearingInput, case_id: str | None = None, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config, write=True) as c:
            return save_hearing(c, user['tenant_id'], debtor_id, case_id, data, user)
