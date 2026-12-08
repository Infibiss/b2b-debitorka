"""Debt-recovery workspace API: one debtor, three stages, one next step.

Builds on the invoice ledger, evidence store and reminder worker rather than
replacing them. Statuses and guards live in ``recovery_rules``.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from urllib.parse import quote
from fastapi.responses import Response
from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator

from . import org_documents
from . import finance as f
from . import recovery_rules as rules
from . import recovery_templates as templates
from .business_time import business_today
from .courts import court_for, directory as court_directory
from .database import database
from .legal import _ensure_rates, calculate_debt
from .legal_fees import TARIFF
from .models import Input, single_line
from .money_words import rubles_in_words

SCHEMA = '''
CREATE TABLE IF NOT EXISTS recovery_case_states (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), case_id TEXT NOT NULL, counterparty_id TEXT NOT NULL, data_json TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(tenant_id,case_id)
);
CREATE TABLE IF NOT EXISTS recovery_case_links (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), kind TEXT NOT NULL, record_id TEXT NOT NULL, case_id TEXT NOT NULL, PRIMARY KEY(tenant_id,kind,record_id)
);
CREATE TABLE IF NOT EXISTS recovery_legacy_assignments (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL, case_id TEXT NOT NULL, assigned_by TEXT NOT NULL, assigned_at TEXT NOT NULL, PRIMARY KEY(tenant_id,counterparty_id)
);
-- What went to court stays in that case, later or not-yet-due invoices form a new case.
CREATE TABLE IF NOT EXISTS recovery_court_invoices (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), invoice_id TEXT NOT NULL, case_id TEXT NOT NULL, counterparty_id TEXT NOT NULL, frozen_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,invoice_id)
);
CREATE TABLE IF NOT EXISTS recovery_case_archives (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), case_id TEXT NOT NULL, archived_at TEXT NOT NULL, PRIMARY KEY(tenant_id,case_id)
);

CREATE TABLE IF NOT EXISTS recovery_debtors (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'new', custom_status TEXT NOT NULL DEFAULT '', assignee_id TEXT,
 route TEXT, promise_date TEXT, promise_amount INTEGER, note TEXT NOT NULL DEFAULT '',
 claim_sent_on TEXT, claim_reference TEXT NOT NULL DEFAULT '', pretrial_days INTEGER NOT NULL DEFAULT 30,
 duty_amount INTEGER, duty_reference TEXT NOT NULL DEFAULT '', claim_amount INTEGER,
 filed_on TEXT, court_reference TEXT NOT NULL DEFAULT '', case_number TEXT NOT NULL DEFAULT '', act_on TEXT,
 writ_number TEXT NOT NULL DEFAULT '', writ_on TEXT, enforcement_reference TEXT NOT NULL DEFAULT '',
 order_cancelled INTEGER NOT NULL DEFAULT 0, has_court_act INTEGER NOT NULL DEFAULT 0,
 details_json TEXT NOT NULL DEFAULT '{}', stage_changed_at TEXT, updated_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,counterparty_id),
 FOREIGN KEY(counterparty_id,tenant_id) REFERENCES finance_counterparties(id,tenant_id)
);
CREATE TABLE IF NOT EXISTS recovery_log (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL,
 action TEXT NOT NULL, from_status TEXT NOT NULL, to_status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
 actor_id TEXT NOT NULL, actor_name TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recovery_archive (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL, archived_at TEXT NOT NULL, PRIMARY KEY(tenant_id,counterparty_id)
);
CREATE TABLE IF NOT EXISTS recovery_register (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL, kind TEXT NOT NULL,
 on_date TEXT NOT NULL, title TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', amount INTEGER, status TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 created_by TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recovery_register_debtor ON recovery_register(tenant_id,counterparty_id,on_date);
CREATE TABLE IF NOT EXISTS recovery_custom_templates (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), title TEXT NOT NULL, stage TEXT NOT NULL, heading TEXT NOT NULL, address TEXT NOT NULL, body TEXT NOT NULL,
 updated_by TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recovery_log_debtor ON recovery_log(tenant_id,counterparty_id,created_at);
CREATE TABLE IF NOT EXISTS recovery_organization (
 tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), data_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recovery_automation (
 tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), data_json TEXT NOT NULL, version INTEGER NOT NULL,
 updated_by TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recovery_templates (
 tenant_id TEXT NOT NULL REFERENCES tenants(id), kind TEXT NOT NULL, body TEXT NOT NULL,
 updated_by TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(tenant_id,kind)
);
CREATE TABLE IF NOT EXISTS recovery_documents (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), counterparty_id TEXT NOT NULL,
 kind TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL, content_base64 TEXT NOT NULL,
 created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(tenant_id,counterparty_id,kind,version)
);
'''

Text = Annotated[str, Field(max_length=2000)]
Line = Annotated[str, Field(max_length=300)]


def initialize_schema(connection):
    from . import recovery_contacts, recovery_dashboards, recovery_recognition, recovery_writ
    for statement in (SCHEMA + ';' + recovery_dashboards.SCHEMA + ';' + recovery_recognition.SCHEMA + ';' + recovery_writ.SCHEMA + ';' + recovery_contacts.SCHEMA).split(';'):
        if statement.strip():
            connection.execute(statement)


class ActionInput(Input):
    action: Literal[tuple(rules.ACTIONS)]  # type: ignore[valid-type]
    note: Text = ''
    reference: Line = ''
    case_number: Line = ''
    route: Literal['court_order', 'statement_of_claim'] | None = None
    promise_date: date | None = None
    promise_amount: Annotated[StrictInt, Field(gt=0, le=1_000_000_000_000_000)] | None = None
    sent_on: date | None = None
    filed_on: date | None = None
    act_on: date | None = None
    writ_on: date | None = None
    award_amount: Annotated[StrictInt, Field(gt=0, le=1_000_000_000_000_000)] | None = None
    court_name: Line = ''


class DocumentsZipInput(Input):
    ids: list[str] = Field(min_length=1, max_length=500)


class ExportInput(Input):
    ids: list[str] = Field(max_length=5000)
    stage: Literal['pretrial', 'court', 'enforcement', 'closed'] | None = None


class BulkInput(Input):
    ids: list[str] = Field(min_length=1, max_length=500)
    action: Literal['start', 'prepare_claim', 'to_court', 'hold', 'unhold', 'assign', 'custom_status', 'archive', 'unarchive', 'document']
    assignee_id: str | None = Field(default=None, max_length=100)
    custom_status: Line = ''
    kind: str = Field(default='', max_length=100)


class DebtorPatch(Input):
    custom_status: Line = ''
    assignee_id: str | None = Field(default=None, max_length=100)
    legal_address: Line = ''
    ogrn: Annotated[str, Field(max_length=15, pattern=r'^\d*$')] = ''
    contract: Line = ''
    performance_documents: Line = ''
    # Contract penalty: a daily rate, the clause that sets it and an optional cap as a share of the invoice.
    penalty_percent: Annotated[str, Field(max_length=8, pattern=r'^(\d{1,2}([.,]\d{1,4})?)?$')] = ''
    penalty_clause: Line = ''
    penalty_cap_percent: Annotated[str, Field(max_length=6, pattern=r'^(\d{1,3}([.,]\d{1,2})?)?$')] = ''
    court_name: Line = ''
    court_address: Line = ''
    bank_name: Line = ''
    contact_person: Line = ''
    phone: Annotated[str, Field(max_length=32)] = ''
    cedent: Line = ''
    # Recipients of enforcement papers.
    bank_bik: Annotated[str, Field(max_length=9, pattern=r'^(\d{9})?$')] = ''
    bank_address: Line = ''
    bank_account: Annotated[str, Field(max_length=20, pattern=r'^(\d{20})?$')] = ''
    fssp_office: Line = ''
    fssp_address: Line = ''
    bailiff: Line = ''
    ip_number: Line = ''
    fns_office: Line = ''

    @model_validator(mode='after')
    def penalty_has_a_clause(self):
        if self.penalty_percent and Decimal(self.penalty_percent.replace(',', '.')) > 0 and not self.penalty_clause.strip():
            raise ValueError('Укажите пункт договора о неустойке')
        return self


class Organization(Input):
    full_name: Line = ''
    inn: Annotated[str, Field(max_length=12, pattern=r'^(\d{10}|\d{12})?$')] = ''
    ogrn: Annotated[str, Field(max_length=15, pattern=r'^(\d{13}|\d{15})?$')] = ''
    legal_address: Line = ''
    bank_details: Text = ''
    signatory: Line = ''
    poa_number: Line = ''
    poa_valid_until: date | None = None


class Channel(Input):
    enabled: StrictBool
    min_amount: Annotated[StrictInt, Field(ge=0)]
    repeat_days: Annotated[StrictInt, Field(ge=1, le=90)]


class Channels(Input):
    email: Channel
    voice: Channel
    sms: Channel
    post: Channel


class ClaimTier(Input):
    min_amount: Annotated[StrictInt, Field(ge=0)]
    kind: Literal['claim_soft', 'claim', 'claim_final']


class Automation(Input):
    enabled: StrictBool
    min_amount: Annotated[StrictInt, Field(ge=0)]
    max_amount: Annotated[StrictInt, Field(gt=0)]
    start_after_overdue_days: Annotated[StrictInt, Field(ge=0, le=365)]
    claim_after_overdue_days: Annotated[StrictInt, Field(ge=1, le=1095)]
    auto_prepare_claim: StrictBool
    payment_control_days: Annotated[StrictInt, Field(ge=0, le=60)]
    pretrial_days: Annotated[StrictInt, Field(ge=1, le=120)]
    channels: Channels
    weekdays: list[StrictInt] = Field(min_length=1, max_length=7)
    start_hour: Annotated[StrictInt, Field(ge=0, le=23)]
    end_hour: Annotated[StrictInt, Field(ge=1, le=24)]
    month_days: list[Annotated[StrictInt, Field(ge=1, le=31)]] = Field(default_factory=list, max_length=31)
    claim_tiers: list[ClaimTier] = Field(default_factory=list, max_length=3)
    auto_to_court: StrictBool = False
    court_min_amount: Annotated[StrictInt, Field(ge=0)] = 5_000_000
    auto_enforcement: StrictBool = False
    auto_archive_paid: StrictBool = False
    reminder_subject: Line = ''
    reminder_body: Annotated[str, Field(max_length=3000)] = ''

    @field_validator('reminder_subject', 'reminder_body')
    @classmethod
    def known_placeholders(cls, value):
        from .workflow import reminder_placeholders_error
        error = reminder_placeholders_error(value)
        if error:
            raise ValueError(error)
        return value

    @model_validator(mode='after')
    def consistent(self):
        if self.max_amount < self.min_amount:
            raise ValueError('Верхняя граница суммы меньше нижней')
        if self.end_hour <= self.start_hour or len(set(self.weekdays)) != len(self.weekdays) or any(d < 0 or d > 6 for d in self.weekdays):
            raise ValueError('Проверьте расписание')
        return self


class DocumentInput(Input):
    kind: str = Field(min_length=1, max_length=100)


class PreviewInput(Input):
    """Unsaved template text tried on one debtor; nothing is stored."""
    debtor_id: str = Field(min_length=1, max_length=64)
    case_id: str | None = Field(default=None, max_length=64)
    heading: str = Field(default='', max_length=300)
    address: str = Field(default='', max_length=2000)
    body: str = Field(min_length=1, max_length=20000)


class TemplateInput(Input):
    body: str = Field(min_length=20, max_length=20000)

    @field_validator('body')
    @classmethod
    def known_variables(cls, value):
        unknown = templates.unknown_variables(value)
        if unknown:
            raise ValueError('Неизвестные переменные: ' + ', '.join(unknown))
        return value


def money(amount):
    return f.money(amount)


def day(value):
    return '.'.join(reversed(str(value).split('-'))) if value else ''


def get_automation(connection, tenant):
    row = connection.execute('SELECT data_json FROM recovery_automation WHERE tenant_id=?', (tenant,)).fetchone()
    stored = json.loads(row['data_json']) if row else {}
    return json.loads(json.dumps(rules.DEFAULT_AUTOMATION)) | stored


def get_organization(connection, tenant):
    row = connection.execute('SELECT data_json FROM recovery_organization WHERE tenant_id=?', (tenant,)).fetchone()
    return json.loads(row['data_json']) if row else {}


def state_row(connection, tenant, debtor_id, case_id=None):
    if case_id:
        row = connection.execute('SELECT data_json FROM recovery_case_states WHERE tenant_id=? AND case_id=? AND counterparty_id=?', (tenant, case_id, debtor_id)).fetchone()
        if row:
            return state_row(connection, tenant, debtor_id) | json.loads(row['data_json'])
        scopes = case_groups(connection, tenant, debtor_id)
        if len(scopes) != 1:
            return state_row_default()

    row = connection.execute('SELECT * FROM recovery_debtors WHERE tenant_id=? AND counterparty_id=?', (tenant, debtor_id)).fetchone()
    return dict(row) if row else dict(status='new', custom_status='', assignee_id=None, route=None, promise_date=None, promise_amount=None,
                                      note='', claim_sent_on=None, claim_reference='', pretrial_days=rules.DEFAULT_PRETRIAL_DAYS, duty_amount=None,
                                      duty_reference='', claim_amount=None, filed_on=None, court_reference='', case_number='', act_on=None,
                                      writ_number='', writ_on=None, enforcement_reference='', order_cancelled=0, has_court_act=0, details_json='{}',
                                      stage_changed_at=None, updated_at=None)


def debtor_rows(connection, tenant):
    """All invoices grouped by debtor; an empty state row means status 'new'."""
    groups = {}
    for row in connection.execute('SELECT * FROM invoices WHERE tenant_id=? ORDER BY due_on,id', (tenant,)):
        groups.setdefault(row['counterparty_id'], []).append(f.view_invoice(row))
    return groups


def case_groups(connection, tenant, debtor_id):
    from .workflow import case_items
    return [item for item in case_items(connection, tenant) if item['counterparty_id'] == debtor_id]


def case_link(connection, tenant, kind, record_id, case_id):
    if case_id:
        connection.execute('INSERT INTO recovery_case_links VALUES(?,?,?,?) ON CONFLICT(tenant_id,kind,record_id) DO NOTHING',
                           (tenant, kind, record_id, case_id))


def scoped_records(connection, tenant, debtor_id, table, columns='*', case_id=None):
    # Tables and column sets are internal constants, never request text.
    kind = {'recovery_log': 'log', 'recovery_documents': 'document', 'recovery_register': 'register'}[table]
    query = f'SELECT {columns} FROM {table} WHERE tenant_id=? AND counterparty_id=?'
    args = [tenant, debtor_id]
    if case_id:
        if len(case_groups(connection, tenant, debtor_id)) == 1:
            query += " AND (id IN (SELECT record_id FROM recovery_case_links WHERE tenant_id=? AND kind=? AND case_id=?) OR id NOT IN (SELECT record_id FROM recovery_case_links WHERE tenant_id=? AND kind=?))"
            args += [tenant, kind, case_id, tenant, kind]
        else:
            query += " AND id IN (SELECT record_id FROM recovery_case_links WHERE tenant_id=? AND kind=? AND case_id=?)"
            args += [tenant, kind, case_id]
    return [dict(row) for row in connection.execute(query + ' ORDER BY created_at DESC,id', tuple(args))]


def legacy_required(context, debtor_id):
    state = context['states'].get(debtor_id)
    return bool(state and state['status'] != 'new' and debtor_id not in context['legacy_assigned'])


def case_views(connection, tenant, debtor_id, context=None):
    context = context or tenant_context(connection, tenant)
    invoices = {item['id']: item for item in debtor_rows(connection, tenant).get(debtor_id, [])}
    groups = case_groups(connection, tenant, debtor_id)
    result = []
    for case in groups:
        subset = [invoices[key] for key in case['invoice_ids']]
        state = state_row(connection, tenant, debtor_id, case['id'])
        if case['contract_number']:
            state = state | dict(details_json=json.dumps(json.loads(state.get('details_json') or '{}') | dict(contract=case['contract_number']), ensure_ascii=False))
        view = summarize(debtor_id, subset, context, state=state)
        view.update(case_id=case['id'], contract_id=case['contract_id'], contract_number=case['contract_number'],
                    invoice_ids=case['invoice_ids'], invoice_numbers=[item['number'] for item in subset], counterparty_id=debtor_id, read_only=False, selected_case_id=case['id'],
                    archived=debtor_id in context['archived'] or case['id'] in context['case_archived'])
        view['legacy_review_required'] = len(groups) > 1 and legacy_required(context, debtor_id)
        view['contract'] = case['contract_number'] or view['contract']
        result.append(view)
    return result


def load_view(connection, tenant, debtor_id, case_id=None, *, mutate=False):
    context = tenant_context(connection, tenant)
    invoices = debtor_rows(connection, tenant).get(debtor_id)
    if invoices is None:
        f.fail(404, 'Должник не найден')
    cases = case_views(connection, tenant, debtor_id, context)
    if case_id:
        view = next((item for item in cases if item['case_id'] == case_id), None)
        if view is None:
            f.fail(404, 'Дело не найдено')
    elif len(cases) == 1:
        view = cases[0]
    else:
        if mutate:
            f.fail(409, 'Выберите договор или отдельный счёт')
        view = summarize(debtor_id, invoices, context)
        view.update(read_only=True, selected_case_id=None, case_id=None, status_label='Несколько дел', next_step=None,
                    legacy_review_required=legacy_required(context, debtor_id))
    if mutate and view.get('legacy_review_required'):
        f.fail(409, 'Руководителю нужно отнести прежнюю историю взыскания к одному из дел')
    view['cases'] = [public(item) for item in cases]
    view['_payments'] = payment_history(connection, tenant, (item['id'] for item in view['_invoices']))
    if view.get('read_only'):
        view['archived'] = bool(cases) and all(item['archived'] for item in cases)
    return view, context


def contact_block_reason(connection, tenant, workflow_case):
    """Rechecked both when preparing and dispatching, under the ledger write lock."""
    debtor_id = workflow_case['counterparty_id']
    context = tenant_context(connection, tenant)
    if debtor_id in context['archived']:
        return 'recovery_archived'
    scopes = case_groups(connection, tenant, debtor_id)
    if len(scopes) > 1 and legacy_required(context, debtor_id):
        return 'recovery_legacy_review'
    case_id = workflow_case['id']
    if case_id in context['case_archived']:
        return 'recovery_archived'
    state = state_row(connection, tenant, debtor_id, case_id)
    status = state['status']
    if rules.stage_of(status) != rules.PRETRIAL:
        return 'recovery_case_stopped'
    if status == 'promise' and state.get('promise_date') and state['promise_date'] >= str(business_today()):
        return 'promise_not_due'
    return None


def tenant_context(connection, tenant):
    from .integrations import latest_registry_checks
    evidence = {}
    for row in connection.execute('SELECT invoice_id,kind FROM portfolio_evidence WHERE tenant_id=?', (tenant,)):
        evidence.setdefault(row['invoice_id'], []).append(dict(invoice_id=row['invoice_id'], kind=row['kind']))
    return dict(legacy_assigned={row['counterparty_id'] for row in connection.execute('SELECT counterparty_id FROM recovery_legacy_assignments WHERE tenant_id=?', (tenant,))},
                case_archived={row['case_id'] for row in connection.execute('SELECT case_id FROM recovery_case_archives WHERE tenant_id=?', (tenant,))}, evidence=evidence, checks=latest_registry_checks(connection, tenant), automation=get_automation(connection, tenant),
                organization=get_organization(connection, tenant), today=business_today(),
                poa_uploaded=org_documents.has_valid_poa(connection, tenant),
                states={row['counterparty_id']: dict(row) for row in connection.execute('SELECT * FROM recovery_debtors WHERE tenant_id=?', (tenant,))},
                counterparties={row['id']: dict(row) for row in connection.execute('SELECT * FROM finance_counterparties WHERE tenant_id=?', (tenant,))},
                archived={row['counterparty_id'] for row in connection.execute('SELECT counterparty_id FROM recovery_archive WHERE tenant_id=?', (tenant,))})


def award(state, balance):
    """What the court awards by default: the claim price (debt and interest) plus the paid duty."""
    total = (state.get('claim_amount') or balance) + (state.get('duty_amount') or 0)
    return dict(award_total=total, award_balance=balance)


def has_poa(organization, uploaded=False, today=None):
    """A valid power of attorney: an uploaded current one, or a number whose validity has not ended."""
    if uploaded:
        return True
    until = organization.get('poa_valid_until')
    return bool(organization.get('poa_number')) and (not until or until >= (today or business_today()).isoformat())


def summarize(debtor_id, invoices, context, *, state=None):
    counterparty = context['counterparties'][debtor_id]
    state = state if state is not None else (context['states'].get(debtor_id) or state_row_default())
    open_invoices = [item for item in invoices if item['balance'] > 0]
    balance = sum(item['balance'] for item in open_invoices)
    overdue = sum(item['balance'] for item in open_invoices if item['days_overdue'] > 0)
    status = rules.effective_status(state, context['today'], balance, context['automation'])
    evidence_rows = [row for item in open_invoices for row in context['evidence'].get(item['id'], [])]
    details = json.loads(state.get('details_json') or '{}')
    evidence = rules.evidence_report([item['id'] for item in open_invoices], evidence_rows,
                                     has_poa=has_poa(context['organization'], context.get('poa_uploaded')), claim_proof=bool(state.get('claim_reference')))
    return dict(id=debtor_id, name=counterparty['name'], inn=counterparty['inn'], email=counterparty['email'],
                hold=bool(counterparty['hold']), contact_allowed=bool(counterparty['contact_allowed']),
                status=status, status_label=rules.STATUSES[status][1], stage=rules.stage_of(status), custom_status=state['custom_status'],
                assignee_id=state['assignee_id'], balance=balance, overdue_amount=overdue, invoice_count=len(invoices), open_invoice_count=len(open_invoices),
                days_overdue=max((item['days_overdue'] for item in open_invoices), default=0),
                oldest_due_on=min((item['due_on'] for item in open_invoices), default=None), route=state['route'], promise_date=state['promise_date'],
                archived=debtor_id in context.get('archived', ()), phone=details.get('phone') or '', contact_person=details.get('contact_person') or '', contract=details.get('contract') or '',
                case_number=state.get('case_number') or '', writ_number=state.get('writ_number') or '', court_name=details.get('court_name') or '', duty_amount=state.get('duty_amount'),
                stage_changed_at=state.get('stage_changed_at'), evidence_score=evidence['score'], steps=rules.steps(status),
                award=rules.award_summary(details, balance),
                next_step=rules.next_step(status, evidence=evidence, route=state.get('route'), copy_sent=bool(details.get('copy_sent_on')),
                                          paid_in_court=status == 'paid' and bool(state.get('filed_on')) and not state.get('has_court_act'),
                                          award_left=money(rules.award_remaining(details, balance)) if balance <= 0 and status != 'paid' and rules.award_remaining(details, balance) else None,
                                          reminder=rules.follow_up(state | dict(status=status), context['today'])), updated_at=state['updated_at'],
                limitation_days_left=limitation_days_left(state | dict(status=status), open_invoices, context['today']),
                _state=state, _evidence=evidence, _invoices=invoices)


def limitation_days_left(state, open_invoices, today):
    """Days until the limitation period ends for the oldest open invoice; None once it no longer applies."""
    oldest = min((item['due_on'] for item in open_invoices if item.get('due_on')), default=None)
    found = next((row for row in rules.deadlines(state, oldest, today) if row['key'] == 'limitation'), None)
    return found['days_left'] if found else None


def state_row_default():
    return dict(status='new', custom_status='', assignee_id=None, route=None, promise_date=None, promise_amount=None,
                note='', claim_sent_on=None, claim_reference='', pretrial_days=rules.DEFAULT_PRETRIAL_DAYS, duty_amount=None,
                duty_reference='', claim_amount=None, filed_on=None, court_reference='', case_number='', act_on=None,
                writ_number='', writ_on=None, enforcement_reference='', order_cancelled=0, has_court_act=0, details_json='{}',
                stage_changed_at=None, updated_at=None)


def public(view):
    return {key: value for key, value in view.items() if not key.startswith('_')}


def all_debtors(connection, tenant, context=None):
    context = context or tenant_context(connection, tenant)
    return [load_view(connection, tenant, debtor_id)[0] for debtor_id in debtor_rows(connection, tenant)]


def all_cases(connection, tenant, context=None):
    """Operational amounts and stages belong to cases, never the debtor overview."""
    context = context or tenant_context(connection, tenant)
    return [view for debtor_id in debtor_rows(connection, tenant)
            for view in case_views(connection, tenant, debtor_id, context)]


def payment_history(connection, tenant, invoice_ids):
    """Dated payments per invoice, net of reversals: the penalty or interest base falls the day after each one."""
    history = {}
    ids = list(invoice_ids)
    if not ids:
        return history
    marks = ','.join('?' * len(ids))
    for row in connection.execute(f'SELECT invoice_id, paid_on, amount - reversed_amount AS net FROM payments WHERE tenant_id=? AND invoice_id IN ({marks}) ORDER BY paid_on, id',
                                  (tenant, *ids)):
        if row['net'] > 0:
            history.setdefault(row['invoice_id'], []).append((str(row['paid_on'])[:10], row['net']))
    return history


def percent_text(value):
    return value.replace('.', ',')


def contract_penalty(details):
    """The contract's penalty, when the card names a rate; otherwise the claim uses Art. 395 interest."""
    rate = (details.get('penalty_percent') or '').replace(',', '.')
    if not rate or Decimal(rate) <= 0:
        return None
    cap = (details.get('penalty_cap_percent') or '').replace(',', '.')
    return dict(rate=rate, clause=details.get('penalty_clause') or 'договору', cap=cap if cap and Decimal(cap) > 0 else None)


def sanctions(invoices, today, details, payments):
    """Contract penalty or Art. 395 interest per overdue invoice; each partial payment lowers the base from the next day.

    A missing rate leaves that invoice without a sum, and the total is then omitted rather than guessed.
    """
    penalty = contract_penalty(details)
    rows = []
    for item in invoices:
        due = date.fromisoformat(item['due_on'])
        if item['balance'] <= 0 or due >= today:
            rows.append(dict(item=item, amount=None, paid=[], due=False))
            continue
        options = dict(sanction='art395')
        if penalty:
            cap = int(Decimal(item['amount']) * Decimal(penalty['cap']) / 100) if penalty['cap'] else None
            options = dict(sanction='penalty', penalty_daily_percent=penalty['rate'], penalty_basis=penalty['clause'], penalty_agreed=True, penalty_cap_amount=cap)
        paid = payments.get(item['id'], [])
        try:
            start = item['amount'] - (item.get('opening_paid_amount') or 0)
            result = calculate_debt(principal=start, due_on=due, through_on=today, reductions=[dict(signed_reduction=amount, effective_on=date.fromisoformat(on)) for on, amount in paid], **options) if paid and start > 0 else None
            # A history that does not add up to today's balance (corrections, odd dates) is not used: the plain balance is.
            if result is None or result['principal_amount'] != item['balance']:
                paid, result = [], calculate_debt(principal=item['balance'], due_on=due, through_on=today, **options)
            rows.append(dict(item=item, amount=result['penalty_amount' if penalty else 'interest_amount'], paid=paid, due=True))
        except ValueError:
            rows.append(dict(item=item, amount=None, paid=[], due=True))
    counted = [row for row in rows if row['due']]
    failed = any(row['amount'] is None for row in counted)
    return dict(penalty=penalty, rows=rows, total=None if failed or not counted else sum(row['amount'] for row in counted),
                since=min((row['item']['due_on'] for row in counted), default=None), paid=any(row['paid'] for row in counted))


def sanction_label(penalty):
    return 'неустойка по договору' if penalty else 'проценты по ст. 395 ГК РФ'


def sanction_paragraph(result, today):
    """The claim's sentence about interest or penalty; empty when there is nothing to claim or no rate to count it."""
    if not result['total']:
        return ''
    penalty, period = result['penalty'], f"за период с {day(result['since'])} по {day(today)}"
    if penalty:
        cap = f", но не более {percent_text(penalty['cap'])} % от суммы счёта" if penalty['cap'] else ''
        text = f"Неустойка по {penalty['clause']} ({percent_text(penalty['rate'])} % от суммы долга за каждый день просрочки{cap}) {period} составляет {money(result['total'])} руб."
    else:
        text = f"Проценты по статье 395 ГК РФ {period} составляют {money(result['total'])} руб."
    return text + (' Расчёт учитывает частичные оплаты с даты их поступления.' if result['paid'] else '')


def calculation_text(result, today):
    """One line per invoice: the balance, partial payments with dates and the interest or penalty."""
    lines, label = [], sanction_label(result['penalty'])
    for row in result['rows']:
        item = row['item']
        if not row['due']:
            lines.append(f"Счёт № {item['number']}: {money(item['balance'])} руб., срок оплаты {day(item['due_on'])} не наступил.")
            continue
        paid = ('; частичные оплаты: ' + ', '.join(f'{money(amount)} руб. {day(on)}' for on, amount in row['paid'])) if row['paid'] else ''
        if row['amount'] is None:
            lines.append(f"Счёт № {item['number']}: долг {money(item['balance'])} руб., просрочка с {day(item['due_on'])}{paid}.")
        else:
            lines.append(f"Счёт № {item['number']}: долг {money(item['balance'])} руб., просрочка с {day(item['due_on'])} по {day(today)}{paid}, {label} {money(row['amount'])} руб.")
    return '\n'.join(lines)


def recipient_values(details):
    """Where enforcement papers go. Without a named office the text says so plainly."""
    office, address = details.get('fssp_office') or '', details.get('fssp_address') or ''
    fssp = ('В ' + office if office else 'В отделение судебных приставов по адресу Должника') + ('\nАдрес: ' + address if address else '')
    bank_name = details.get('bank_name') or ''
    bank = '\n'.join(filter(None, (bank_name, 'БИК ' + details['bank_bik'] if details.get('bank_bik') else '',
                                   'Адрес: ' + details['bank_address'] if details.get('bank_address') else ''))) if bank_name else ''
    ip_number, ip_on, bailiff = details.get('ip_number') or '', details.get('ip_on') or '', details.get('bailiff') or ''
    ip = ''
    if ip_number:
        ip = f'Исполнительное производство № {ip_number}' + (f' от {day(ip_on)}' if ip_on else '') + (f', судебный пристав-исполнитель {bailiff}' if bailiff else '')
        ip = ip if ip.endswith('.') else ip + '.'
    account = details.get('bank_account') or ''
    return {'fssp.recipient': fssp, 'fssp.office': office, 'fssp.address': address, 'ip_number': ip_number, 'ip_on': day(ip_on), 'bailiff': bailiff,
            'ip_reference': ip, 'bank.recipient': bank, 'bank.bik': details.get('bank_bik'), 'bank.address': details.get('bank_address'), 'bank.account': account,
            'fns.recipient': 'В ' + details['fns_office'] if details.get('fns_office') else 'В Федеральную налоговую службу'}


def document_values(view, organization, *, duty=None):
    state, today = view['_state'], business_today()
    details = json.loads(state.get('details_json') or '{}')
    invoices = claimable_invoices(view['_invoices'], today)
    principal = sum(item['balance'] for item in invoices)
    result = sanctions(invoices, today, details, view.get('_payments') or {})
    claim_total = principal + (result['total'] or 0)
    table = '\n'.join(f"Счёт № {item['number']} от {day(item['issued_on'])}, срок оплаты {day(item['due_on'])}: {money(item['balance'])} руб." for item in invoices)
    interest_text = sanction_paragraph(result, today)
    signatory = organization.get('signatory') or ''
    return {
        'creditor.name': organization.get('full_name'), 'creditor.inn': organization.get('inn'), 'creditor.ogrn': organization.get('ogrn'),
        'creditor.address': organization.get('legal_address'), 'creditor.bank_details': organization.get('bank_details'), 'creditor.signatory': signatory,
        'debtor.name': view['name'], 'debtor.inn': view['inn'], 'debtor.ogrn': details.get('ogrn'), 'debtor.address': details.get('legal_address'),
        # One-off supplies without a written contract: the invoices are the basis.
        'contract': details.get('contract') or 'в упрощённой форме: ' + ', '.join('счёт № ' + item['number'] for item in invoices) + ' и документы о передаче (п. 3 ст. 434, п. 3 ст. 438 ГК РФ)',
        'performance_documents': details.get('performance_documents'), 'invoices': table, 'interest_text': interest_text or ' ',
        'principal': money(principal), 'balance': money(view['balance']), 'claim_total': money(claim_total), 'duty': money(duty or state.get('duty_amount') or 0),
        'today': day(today), 'pretrial_days': state.get('pretrial_days') or rules.DEFAULT_PRETRIAL_DAYS, 'claim_sent_on': day(state.get('claim_sent_on')),
        'claim_reference': state.get('claim_reference'), 'court.name': details.get('court_name'), 'court.address': details.get('court_address'),
        'case_number': state.get('case_number'), 'act_on': day(state.get('act_on')), 'writ_number': state.get('writ_number'), 'writ_on': day(state.get('writ_on')),
        'bank.name': details.get('bank_name'), 'calculation': calculation_text(result, today), 'law_articles': '309, 310, 330' if result['penalty'] else '309, 310, 395', 'contact_person': details.get('contact_person'),
        'balance_words': rubles_in_words(view['balance']), 'claim_total_words': rubles_in_words(claim_total),
        'order_duty': money(details.get('order_duty_paid') or 0),
        'award_total': money(details.get('award_total') or 0),
        'enforcement_amount': money(rules.award_remaining(details, view['balance']) if details.get('award_total') else view['balance']), 'decision_on': day(details.get('decision_on') or state.get('act_on')),
        'cedent': details.get('cedent'), 'copy_reference': details.get('copy_reference'),
        **recipient_values(details),
        'in_force_on': day(details.get('in_force_on')),
        'award_recovered': money((rules.award_summary(details, view['balance']) or {}).get('recovered') or 0),
        'pay_by': day(today + timedelta(days=int(state.get('pretrial_days') or rules.DEFAULT_PRETRIAL_DAYS))),
    }, claim_total


def load_template(connection, tenant, kind):
    if kind.startswith('custom:'):
        row = connection.execute('SELECT * FROM recovery_custom_templates WHERE id=? AND tenant_id=?', (kind[7:], tenant)).fetchone()
        if not row:
            f.fail(404, 'Шаблон не найден')
        return dict(stage=row['stage'], title=row['title'], heading=row['heading'], address=row['address'], body=row['body'])
    if kind not in templates.DEFAULTS:
        f.fail(404, 'Шаблон не найден')
    base = dict(templates.DEFAULTS[kind])
    row = connection.execute('SELECT body FROM recovery_templates WHERE tenant_id=? AND kind=?', (tenant, kind)).fetchone()
    if row:
        base['body'] = row['body']
    return base


def generate_document(connection, tenant, view, kind, actor_id, organization):
    template = load_template(connection, tenant, kind)
    values, _ = document_values(view, organization)
    missing = templates.missing_variables(template, values)
    if missing:
        f.fail(422, 'Заполните: ' + ', '.join(templates.VARIABLES[key] for key in missing))
    content = templates.build_docx(template, values)
    version = (connection.execute('SELECT MAX(version) AS v FROM recovery_documents WHERE tenant_id=? AND counterparty_id=? AND kind=?', (tenant, view['id'], kind)).fetchone()['v'] or 0) + 1
    document_id = f.uid()
    connection.execute('INSERT INTO recovery_documents VALUES(?,?,?,?,?,?,?,?,?)',
                       (document_id, tenant, view['id'], kind, version, hashlib.sha256(content).hexdigest(), base64.b64encode(content).decode(), actor_id, f.timestamp()))
    case_link(connection, tenant, 'document', document_id, view.get('case_id'))
    return document_id


def upsert_state(connection, tenant, debtor_id, status, values, case_id=None, *, force_case=False):
    if case_id and not force_case and len(case_groups(connection, tenant, debtor_id)) == 1 and not connection.execute('SELECT case_id FROM recovery_case_states WHERE tenant_id=? AND counterparty_id=?', (tenant, debtor_id)).fetchone():
        case_id = None
    if case_id:
        current = state_row(connection, tenant, debtor_id, case_id)
        state = current | values | dict(status=status, updated_at=f.timestamp())
        if rules.stage_of(status) != rules.stage_of(current['status']) or not current['updated_at']:
            state['stage_changed_at'] = state['updated_at']
        connection.execute('INSERT INTO recovery_case_states VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,case_id) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at',
                           (tenant, case_id, debtor_id, json.dumps(state, ensure_ascii=False), state['updated_at']))
        return
    stamp = f.timestamp()
    current = connection.execute('SELECT status FROM recovery_debtors WHERE tenant_id=? AND counterparty_id=?', (tenant, debtor_id)).fetchone()
    previous_stage = rules.stage_of(current['status']) if current else rules.PRETRIAL
    if not current:
        connection.execute('INSERT INTO recovery_debtors(tenant_id,counterparty_id,status,updated_at) VALUES(?,?,?,?)', (tenant, debtor_id, status, stamp))
    fields = dict(values, status=status, updated_at=stamp)
    if rules.stage_of(status) != previous_stage or not current:
        fields['stage_changed_at'] = stamp
    assignments = ','.join(f'{key}=?' for key in fields)
    connection.execute(f'UPDATE recovery_debtors SET {assignments} WHERE tenant_id=? AND counterparty_id=?', (*fields.values(), tenant, debtor_id))


def adopt_history(connection, tenant, debtor_id, case_id, actor_id):
    """The debtor's shared state, log and documents become this case's own, so a second case can start clean."""
    legacy = state_row(connection, tenant, debtor_id)
    upsert_state(connection, tenant, debtor_id, legacy['status'], legacy, case_id=case_id, force_case=True)
    for table, kind in (('recovery_log', 'log'), ('recovery_documents', 'document'), ('recovery_register', 'register')):
        for row in connection.execute(f'SELECT id FROM {table} WHERE tenant_id=? AND counterparty_id=? AND id NOT IN (SELECT record_id FROM recovery_case_links WHERE tenant_id=? AND kind=?)',
                                      (tenant, debtor_id, tenant, kind)).fetchall():
            case_link(connection, tenant, kind, row['id'], case_id)
    connection.execute('INSERT INTO recovery_legacy_assignments VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,counterparty_id) DO NOTHING', (tenant, debtor_id, case_id, actor_id, f.timestamp()))
    return legacy


def apply_imported_writs(connection, user, entries):
    """Register rows that already carry a writ: the invoices of one writ become one case at the writ stage.

    The award is the sum of the rows' awards (a row without one counts its balance), unless several rows repeat
    the same figure: then it is the writ's total, written on each row.
    """
    tenant, groups, stamp = user['tenant_id'], {}, f.timestamp()
    for invoice, writ in entries:
        groups.setdefault((invoice['counterparty_id'], writ['writ_number']), []).append((invoice, writ))
    applied, errors = 0, []
    for (debtor_id, number), rows in groups.items():
        case_id = 'invoice:' + rows[0][0]['id']
        for invoice, _ in rows:
            connection.execute('INSERT INTO recovery_court_invoices VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,invoice_id) DO NOTHING', (tenant, invoice['id'], case_id, debtor_id, stamp))
        awards = [writ['award_amount'] for _, writ in rows]
        repeated = len(rows) > 1 and None not in awards and len(set(awards)) == 1
        award = awards[0] if repeated else sum(amount or f.balance(invoice) for (invoice, _), amount in zip(rows, awards))
        first = rows[0][1]
        data = ActionInput(action='writ_in_hand', reference=number, writ_on=first['writ_on'], act_on=first['in_force_on'], case_number=first['case_number'], award_amount=award)
        try:
            apply_action(connection, tenant, debtor_id, data, user['id'], user['name'], user['role'], case_id=case_id)
            applied += 1
        except HTTPException as error:
            errors.append(dict(writ_number=number, message=str(error.detail)))
    return dict(writs=applied, writ_errors=errors)


def claimable_invoices(invoices, today):
    """Only overdue unpaid invoices are claimed: one not yet due would be refused by the court and cost duty."""
    return [item for item in invoices if item['balance'] > 0 and item['due_on'] < str(today)]


def freeze_court_invoices(connection, tenant, debtor_id, view, actor_id):
    """Fix what goes to court. The case keeps its own state, so invoices outside it form a separate case."""
    case_id = view['case_id']
    # A single case keeps its state on the debtor; it moves to the case before anything can split off.
    if not connection.execute('SELECT 1 AS x FROM recovery_case_states WHERE tenant_id=? AND counterparty_id=?', (tenant, debtor_id)).fetchone():
        adopt_history(connection, tenant, debtor_id, case_id, actor_id)
    stamp = f.timestamp()
    for item in claimable_invoices(view['_invoices'], business_today()):
        connection.execute('INSERT INTO recovery_court_invoices VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,invoice_id) DO NOTHING', (tenant, item['id'], case_id, debtor_id, stamp))


def log(connection, tenant, debtor_id, action, before, after, detail, actor_id, actor_name, case_id=None):
    key = f.uid()
    case_link(connection, tenant, 'log', key, case_id)
    connection.execute('INSERT INTO recovery_log VALUES(?,?,?,?,?,?,?,?,?,?)', (key, tenant, debtor_id, action, before, after, detail, actor_id, actor_name, f.timestamp()))


def set_reminders(connection, tenant, view, *, active):
    """Link the debtor to the existing reminder worker: start it or stop it."""
    from .workflow import case_items, current_policy
    invoice_ids = {item['id'] for item in view['_invoices']}
    if active and not current_policy(connection, tenant)['enabled']:
        return False
    stamp = f.timestamp()
    for case in case_items(connection, tenant):
        if not set(case['invoice_ids']) & invoice_ids:
            continue
        connection.execute('''INSERT INTO workflow_cases(tenant_id,case_id,active,paused,reason,started_by,updated_at) VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(tenant_id,case_id) DO UPDATE SET active=excluded.active,paused=excluded.paused,reason=excluded.reason,updated_at=excluded.updated_at''',
                           (tenant, case['id'], 1, 0 if active else 1, 'Этап взыскания', 'recovery', stamp))
    return active


def apply_action(connection, tenant, debtor_id, data: ActionInput, actor_id, actor_name, role, case_id=None):
    view, context = load_view(connection, tenant, debtor_id, case_id, mutate=True)
    case_id = view['case_id']
    status, action = view['status'], data.action
    allowed, target, manager_only, required = rules.ACTIONS[action]
    if status not in allowed:
        f.fail(409, f'Действие недоступно в статусе «{view["status_label"]}»')
    if manager_only and role != 'manager':
        f.fail(403, 'Это решение принимает руководитель')
    for name in required:
        if getattr(data, name) in (None, ''):
            f.fail(422, f'Заполните поле: {name}')
    state = view['_state']
    details = json.loads(state.get('details_json') or '{}')
    route = data.route or state.get('route')
    claim_total = view['balance']
    if action in ('set_route', 'to_court'):
        _, claim_total = document_values(view, context['organization'])
    facts = dict(evidence=view['_evidence'], solvency=rules.solvency_report(context['checks'].get(view['inn'])), claim_sent_on=state.get('claim_sent_on'),
                 route=route, claim_amount=claim_total, disputed=status == 'dispute', order_cancelled=bool(state.get('order_cancelled')),
                 has_court_act=bool(state.get('has_court_act')), kind=rules.debtor_kind(view['inn']), balance=view['balance'],
                 copy_sent_on=details.get('copy_sent_on'))
    reason = rules.guard(action, status, facts=facts)
    if reason:
        f.fail(409, reason)
    if action == 'promise' and (data.promise_date < business_today() or (data.promise_amount or 0) > view['balance']):
        f.fail(422, 'Проверьте дату и сумму обещания')
    if action == 'reopen' and view['balance'] <= 0:
        f.fail(409, 'Долг полностью оплачен')

    values, detail, stored = {}, data.note, False
    open_ids = [item['id'] for item in view['_invoices'] if item['balance'] > 0]
    if action == 'start':
        stored = set_reminders(connection, tenant, view, active=True)
    elif action == 'promise':
        values = dict(promise_date=str(data.promise_date), promise_amount=data.promise_amount)
        detail = day(data.promise_date) + (f', {money(data.promise_amount)} ₽' if data.promise_amount else '')
    elif action == 'dispute':
        for key in open_ids:
            connection.execute("UPDATE invoices SET status='disputed' WHERE id=? AND tenant_id=? AND status='open'", (key, tenant))
        values = dict(note=data.note)
    elif action == 'resolve_dispute':
        for key in open_ids:
            connection.execute("UPDATE invoices SET status='open' WHERE id=? AND tenant_id=? AND status='disputed'", (key, tenant))
        values = dict(note=data.note)
    elif action == 'prepare_claim':
        generate_document(connection, tenant, view, rules.claim_kind(view['balance'], context['automation']), actor_id, context['organization'])
    elif action == 'send_claim':
        values = dict(claim_sent_on=str(data.sent_on), claim_reference=data.reference, pretrial_days=context['automation']['pretrial_days'])
        detail = data.reference
    elif action == 'to_court':
        if not claimable_invoices(view['_invoices'], business_today()):
            f.fail(409, 'В суд передаются только просроченные счета, а срок оплаты ещё не наступил')
        freeze_court_invoices(connection, tenant, debtor_id, view, actor_id)
        recommendation = rules.recommend_route(claim_total, disputed=status == 'dispute', order_cancelled=bool(state.get('order_cancelled')))
        values = dict(route=recommendation['route'], claim_amount=claim_total)
        detail = recommendation['reason']
        set_reminders(connection, tenant, view, active=False)
    elif action == 'set_route':
        values = dict(route=data.route, claim_amount=claim_total, duty_amount=rules.duty_amount(claim_total, data.route))
        detail = f"{money(values['duty_amount'])} ₽"
    elif action == 'duty_paid':
        values, detail = dict(duty_reference=data.reference), data.reference
    elif action == 'send_to_lawyer':
        generate_document(connection, tenant, view, route, actor_id, context['organization'])
    elif action == 'copy_sent':
        details |= dict(copy_sent_on=str(data.sent_on), copy_reference=data.reference)
        values, detail = dict(details_json=json.dumps(details, ensure_ascii=False)), data.reference
    elif action == 'file':
        values, detail = dict(filed_on=str(data.filed_on), court_reference=data.reference), data.reference
    elif action in ('accepted', 'order_issued'):
        values = dict(case_number=data.case_number)
        if action == 'order_issued':
            details |= award(state, view['balance'])
            values |= dict(act_on=str(data.act_on), has_court_act=1, details_json=json.dumps(details, ensure_ascii=False))
        detail = data.case_number
    elif action == 'order_cancelled':
        # The duty paid for the order is offset against the lawsuit duty: keep it.
        if state.get('duty_amount') and state.get('duty_reference'):
            details |= dict(order_duty_paid=state['duty_amount'], order_duty_reference=state['duty_reference'])
        details.pop('copy_sent_on', None)
        for key in ('award_total', 'award_balance', 'award_paid_extra'):
            details.pop(key, None)  # A cancelled order awards nothing.
        values = dict(order_cancelled=1, route=rules.LAWSUIT, has_court_act=0, act_on=str(data.act_on), claim_amount=None, duty_amount=None,
                      details_json=json.dumps(details, ensure_ascii=False))
    elif action == 'decision_won':
        # The decision date stays when the entry-into-force date is recorded later.
        details |= dict(decision_on=str(data.act_on)) | award(state, view['balance'])
        values = dict(act_on=str(data.act_on), details_json=json.dumps(details, ensure_ascii=False))
    elif action == 'in_force':
        details |= dict(in_force_on=str(data.act_on))
        values = dict(act_on=str(data.act_on), has_court_act=1, details_json=json.dumps(details, ensure_ascii=False))
    elif action == 'to_enforcement' and status == 'order_issued':
        target, values = 'writ_received', dict(writ_number=state['case_number'], writ_on=state['act_on'])
    elif action == 'writ_received':
        values, detail = dict(writ_number=data.reference, writ_on=str(data.act_on)), data.reference
    elif action == 'writ_in_hand':
        # The court part happened outside Mandato: no claim, no duty, the writ states the award.
        if data.writ_on > business_today() or data.act_on > business_today():
            f.fail(422, 'Даты листа и вступления в силу не могут быть в будущем')
        for key in ('award_paid_extra', 'writ_returned_on', 'presented_on', 'last_writ_payment_on'):
            details.pop(key, None)
        details |= dict(award_total=data.award_amount, award_balance=view['balance'], in_force_on=str(data.act_on), writ_in_hand=True)
        if data.court_name:
            details['court_name'] = data.court_name
        values = dict(case_number=data.case_number, act_on=str(data.act_on), writ_number=data.reference, writ_on=str(data.writ_on), has_court_act=1,
                      details_json=json.dumps(details, ensure_ascii=False))
        detail = f'{data.reference}, присуждено {money(data.award_amount)} ₽'
        set_reminders(connection, tenant, view, active=False)
    elif action in ('send_bank', 'send_fssp'):
        details |= dict(presented_on=str(business_today()), presented_to='bank' if action == 'send_bank' else 'fssp')
        values, detail = dict(enforcement_reference=data.reference, details_json=json.dumps(details, ensure_ascii=False)), data.reference
    elif action in ('recall_bank', 'bank_returned', 'ip_ended'):
        # The original is back with the creditor: the writ term starts anew (229-FZ art. 22).
        details |= dict(writ_returned_on=str(data.act_on))
        if data.note:
            details['writ_return_reason'] = data.note
        values, detail = dict(details_json=json.dumps(details, ensure_ascii=False)), data.note or day(data.act_on)
    elif action == 'ip_opened':
        details |= dict(ip_number=data.reference, ip_on=str(data.act_on))
        values, detail = dict(details_json=json.dumps(details, ensure_ascii=False)), data.reference
    elif action == 'bankruptcy_intent':
        values = dict(act_on=str(data.act_on))

    if action in ('settle', 'write_off', 'withdraw', 'decision_lost'):
        set_reminders(connection, tenant, view, active=False)
    elif action == 'reopen':
        stored = set_reminders(connection, tenant, view, active=True)
    upsert_state(connection, tenant, debtor_id, target, values, case_id=case_id)
    log(connection, tenant, debtor_id, action, status, target, detail, actor_id, actor_name, case_id=case_id)
    return dict(status=target, reminders_active=stored)


def onboarding(connection, tenant, context, debtors):
    organization, policy_saved = context['organization'], connection.execute('SELECT 1 AS x FROM recovery_automation WHERE tenant_id=?', (tenant,)).fetchone()
    from .workflow_delivery import smtp_configured
    required = ('full_name', 'inn', 'ogrn', 'legal_address', 'bank_details', 'signatory')
    items = [
        dict(key='organization', label='Заполнить реквизиты компании', hint='Они подставятся в претензии и заявления.', done=all(organization.get(key) for key in required), target='settings:organization'),
        dict(key='debtors', label='Загрузить должников', hint='Excel-реестр или выгрузка из 1С.', done=bool(debtors), target='debtors:import'),
        dict(key='evidence', label='Добавить документы по долгу', hint='Договор и акт или УПД: без них суд не примет долг.', done=any(item['evidence_score'] >= 50 for item in debtors), target='debtors'),
        dict(key='poa', label='Указать доверенность представителя', hint='Обычная письменная доверенность с печатью: загрузите скан со сроком действия.', done=has_poa(organization, context.get('poa_uploaded')), target='settings:organization'),
        dict(key='mail', label='Подключить почту для писем должникам', hint='Письма будут уходить с вашего адреса.', done=smtp_configured(tenant), target='settings:connections'),
        dict(key='automation', label='Утвердить правила автоматизации', hint='С какой суммы и как часто писать.', done=bool(policy_saved), target='settings:automation'),
    ]
    return dict(items=items, done=sum(item['done'] for item in items), total=len(items))


def report_rows(debtors):
    totals = {stage: dict(stage=stage, count=0, amount=0) for stage in rules.STAGES}
    for item in debtors:
        totals[item['stage']]['count'] += 1
        totals[item['stage']]['amount'] += item['balance']
    return [totals[stage] for stage in rules.STAGES]


def csv_safe(value):
    value = str(value if value is not None else '')
    return "'" + value if value[:1] in ('=', '+', '-', '@', '\t', '\r') else value


def run_automation(config):
    """Move debtors on the client's approved rules. Never goes to court by itself."""
    moved = 0
    with database(config) as connection:
        tenants = [row['tenant_id'] for row in connection.execute('SELECT tenant_id FROM recovery_automation')]
    for tenant in tenants:
        with database(config, write=True) as connection:
            context = tenant_context(connection, tenant)
            if not context['automation'].get('enabled'):
                continue
            month_days = context['automation'].get('month_days') or []
            if month_days and context['today'].day not in month_days:
                continue
            views = [view for debtor_id in debtor_rows(connection, tenant) for view in case_views(connection, tenant, debtor_id, context)]
            for view in views:
                if view['archived']:
                    continue
                if view['stage'] == rules.CLOSED and context['automation'].get('auto_archive_paid') and view['balance'] <= 0:
                    connection.execute('INSERT INTO recovery_case_archives VALUES(?,?,?) ON CONFLICT(tenant_id,case_id) DO NOTHING', (tenant, view['case_id'], f.timestamp()))
                    continue
                action = rules.automation_decision(view['status'], balance=view['balance'], days_overdue=view['days_overdue'],
                                                   contact_allowed=view['contact_allowed'] and not view['hold'], automation=context['automation'],
                                                   act_on=view['_state'].get('act_on'), today=context['today'])
                if not action:
                    continue
                try:
                    apply_action(connection, tenant, view['id'], ActionInput(action=action), 'automation', 'Mandato', 'manager', case_id=view['case_id'])
                    moved += 1
                except HTTPException:
                    continue  # Missing details stay visible as this debtor's next step.
    return moved


def promised_amount(debtor):
    """Money promised on invoices, or the whole balance when the debtor as a whole promised to pay."""
    by_invoice = sum(item.get('promised_amount') or 0 for item in debtor['_invoices'] if item['balance'] > 0)
    return min(debtor['balance'], max(by_invoice, (debtor['_state'].get('promise_amount') or debtor['balance']) if debtor['status'] == 'promise' else 0))


def mail_ready(tenant):
    from .workflow_delivery import smtp_configured
    return smtp_configured(tenant)


def safe_name(text, limit=80):
    cleaned = ''.join(ch if ch.isalnum() or ch in ' .,-_№()«»' else '_' for ch in str(text)).strip(' .')
    return (cleaned or 'документ')[:limit]


def court_package_zip(view, context, generated, evidence, numbers, org):
    """Generated claims, the debt documents and the organisation's documents, with an inventory."""
    import io
    import zipfile
    today = context['today']
    lines = [f"Пакет документов: {view['name']}" + (f", ИНН {view['inn']}" if view['inn'] else ''), f'Собран {today.strftime("%d.%m.%Y")} в Mandato.', '']
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        lines.append('1. Заявления и претензии')
        for index, row in enumerate(generated, 1):
            name = f"1 Заявления/{index:02d} {safe_name(row['title'])} (версия {row['version']}).docx"
            archive.writestr(name, base64.b64decode(row['content']))
            lines.append(f"   — {row['title']}, версия {row['version']}")
        if not generated:
            lines.append('   — пока нет: подготовьте заявление в карточке должника')
        lines += ['', '2. Документы по долгу']
        for index, row in enumerate(evidence, 1):
            content = base64.b64decode(row['content_base64'])
            if hashlib.sha256(content).hexdigest() != row['sha256']:
                continue
            label = rules.EVIDENCE_LABELS.get(row['kind'], 'Документ')
            extension = row['filename'][row['filename'].rfind('.'):] if '.' in row['filename'] else ''
            archive.writestr(f"2 Документы по долгу/{index:02d} счёт {safe_name(numbers.get(row['invoice_id'], ''), 30)} — {safe_name(row['reference'] or label)}{extension}", content)
            lines.append(f"   — счёт {numbers.get(row['invoice_id'], '')}: {row['reference'] or label}")
        if not evidence:
            lines.append('   — файлов нет')
        lines += ['', '3. Документы организации']
        for kind, row in org.items():
            try:
                content = org_documents.file_content(row)
            except ValueError:
                continue
            extension = row['filename'][row['filename'].rfind('.'):] if '.' in row['filename'] else ''
            archive.writestr(f"3 Документы организации/{safe_name(org_documents.KINDS[kind])}{extension}", content)
            note = f" № {row['number']}" if row['number'] else ''
            note += f", действует до {date.fromisoformat(row['valid_until']).strftime('%d.%m.%Y')}" if row['valid_until'] else ''
            lines.append(f"   — {org_documents.KINDS[kind]}{note}")
        if not org:
            lines.append('   — не загружены: добавьте их в «Настройки → Реквизиты компании»')
        warnings = []
        if not has_poa(context['organization'], 'poa' in org, today):
            warnings.append('Нет действующей доверенности представителя.')
        if 'appointment' not in org:
            warnings.append('Нет приказа или решения о назначении руководителя: суд может запросить подтверждение полномочий.')
        egrul = org.get('egrul')
        if egrul and egrul['issued_on'] and (today - date.fromisoformat(egrul['issued_on'])).days > org_documents.EGRUL_FRESH_DAYS:
            warnings.append('Выписке из ЕГРЮЛ больше 30 дней: лучше заказать свежую.')
        for key in view['_evidence']['missing']:
            if key != 'power_of_attorney':
                warnings.append('Не хватает: ' + rules.EVIDENCE_LABELS[key].lower() + '.')
        warnings.append('Выписку из ЕГРЮЛ на должника приложите свежую, не старше 30 дней.')
        lines += ['', 'Проверьте перед подачей:'] + ['   — ' + item for item in warnings]
        archive.writestr('Опись.txt', '\ufeff' + '\r\n'.join(lines))
    return buffer.getvalue()


def document_title(kind, custom):
    if kind.startswith('custom:'):
        return (custom.get(kind[7:]) or {}).get('title', 'Свой документ')
    return templates.DEFAULTS[kind]['title'] if kind in templates.DEFAULTS else kind


def bulk_one(connection, data, debtor_id, user):
    tenant, stamp = user['tenant_id'], f.timestamp()
    if debtor_id not in debtor_rows(connection, tenant):
        f.fail(404, 'Должник не найден')
    if data.action in ('hold', 'unhold'):
        connection.execute('UPDATE finance_counterparties SET hold=? WHERE id=? AND tenant_id=?', (int(data.action == 'hold'), debtor_id, tenant))
    elif data.action in ('assign', 'custom_status'):
        view, _ = load_view(connection, tenant, debtor_id, mutate=True)
        state = view['_state']
        field = dict(assignee_id=data.assignee_id) if data.action == 'assign' else dict(custom_status=single_line(data.custom_status))
        upsert_state(connection, tenant, debtor_id, state['status'], field, case_id=view['case_id'])
    elif data.action == 'archive':
        connection.execute('INSERT INTO recovery_archive VALUES(?,?,?) ON CONFLICT(tenant_id,counterparty_id) DO NOTHING', (tenant, debtor_id, stamp))
    elif data.action == 'unarchive':
        connection.execute('DELETE FROM recovery_archive WHERE tenant_id=? AND counterparty_id=?', (tenant, debtor_id))
    elif data.action == 'document':
        view, context = load_view(connection, tenant, debtor_id, mutate=True)
        document_id = generate_document(connection, tenant, view, data.kind, user['id'], context['organization'])
        log(connection, tenant, debtor_id, 'bulk_document', '', '', data.kind, user['id'], user['name'])
        return document_id
    else:
        apply_action(connection, tenant, debtor_id, ActionInput(action=data.action), user['id'], user['name'], user['role'])
        return
    log(connection, tenant, debtor_id, 'bulk_' + data.action, '', '', data.custom_status or data.kind, user['id'], user['name'])


def create_router(ctx):
    router = APIRouter(prefix='/api/recovery', tags=['recovery'])
    from . import recovery_ops, recovery_writ
    recovery_ops.add_routes(router, ctx)
    recovery_writ.add_routes(router, ctx)
    from . import recovery_hearings
    recovery_hearings.add_routes(router, ctx)
    from . import recovery_contacts
    recovery_contacts.add_routes(router, ctx)

    def manager(user):
        if user['role'] != 'manager':
            ctx.problem(403, 'Это решение принимает руководитель')

    def refresh_rates():
        try:
            _ensure_rates(ctx, business_today())
        except (ValueError, RuntimeError, OSError):
            pass  # Interest is omitted from drafts rather than guessed.

    @router.get('/meta')
    def meta(user=Depends(ctx.get_user)):
        return dict(statuses={key: dict(stage=value[0], label=value[1]) for key, value in rules.STATUSES.items()}, action_labels=rules.ACTION_LABELS,
                    actions={key: dict(manager_only=value[2], required=value[3]) for key, value in rules.ACTIONS.items()},
                    document_kinds={key: dict(title=value['title'], stage=value['stage']) for key, value in templates.DEFAULTS.items()},
                    variables=templates.VARIABLES, tariff=TARIFF)

    @router.get('/dashboard')
    def dashboard(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            context = tenant_context(c, user['tenant_id'])
            debtors = [item for item in all_debtors(c, user['tenant_id'], context) if not item['archived']]
            setup = onboarding(c, user['tenant_id'], context, debtors)
            scopes = [item for item in all_cases(c, user['tenant_id'], context) if not item['archived']]
        order = {'today': 0, 'soon': 1, 'later': 2}
        tasks = sorted((item for item in scopes if not item.get('legacy_review_required') and item['stage'] != rules.CLOSED and item['next_step'] and item['next_step']['action']),
                       key=lambda item: (order[item['next_step']['urgency']], -item['balance']))
        closing = [dict(debtor_id=item['id'], case_id=item.get('case_id'), name=item['name'], **deadline) for item in scopes if item['stage'] != rules.CLOSED
                   for deadline in rules.deadlines(item['_state'], item['oldest_due_on'], context['today']) if deadline['days_left'] <= 30]
        open_debtors = [item for item in scopes if item['stage'] != rules.CLOSED]
        from .recovery_ops import analytics
        with ctx.database(ctx.config) as c:
            insight = analytics(c, user['tenant_id'], debtors, context['today'])
        return dict(analytics=insight, onboarding=setup, stages=report_rows(scopes), tasks=[public(item) for item in tasks[:10]], task_count=len(tasks),
                    deadlines=sorted(closing, key=lambda item: item['days_left'])[:10],
                    totals=dict(debtors=len({item['id'] for item in open_debtors}), balance=sum(item['balance'] for item in open_debtors), overdue=sum(item['overdue_amount'] for item in open_debtors),
                                promised=sum(promised_amount(item) for item in open_debtors)))

    @router.get('/debtors')
    def debtors(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            items = all_debtors(c, user['tenant_id'])
        return dict(items=[public(item) for item in sorted(items, key=lambda item: -item['balance'])])

    @router.get('/debtors/{debtor_id}')
    def debtor(debtor_id: str, case_id: str | None = None, user=Depends(ctx.get_user)):
        from .financing import offers
        tenant = user['tenant_id']
        with ctx.database(ctx.config) as c:
            from .commercial import current_plan
            plan_id = current_plan(c, tenant, ctx.now())
            view, context = load_view(c, tenant, debtor_id, case_id)
            case_id = view.get('case_id')
            state = view['_state']
            solvency = rules.solvency_report(context['checks'].get(view['inn']))
            logs = scoped_records(c, tenant, debtor_id, 'recovery_log', case_id=case_id)
            documents = scoped_records(c, tenant, debtor_id, 'recovery_documents', 'id,kind,version,created_at', case_id=case_id)
            financing = offers(c, tenant, view, solvency, context['today'])
            custom = {row['id']: dict(row) for row in c.execute('SELECT id,title,stage FROM recovery_custom_templates WHERE tenant_id=?', (tenant,))}
            register = scoped_records(c, tenant, debtor_id, 'recovery_register', case_id=case_id)
            from .recovery_writ import rows as writ_rows
            writ_payments = writ_rows(c, tenant, debtor_id, case_id)
            from .recovery_recognition import KIND_LABELS as recognized_kinds
            recognized = [dict(id=row['id'], filename=row['filename'], title=recognized_kinds.get(row['kind'], 'Документ'), applied_at=row['applied_at'])
                          for row in c.execute("SELECT id,filename,kind,applied_at FROM recovery_recognitions WHERE tenant_id=? AND debtor_id=? AND status='applied' ORDER BY applied_at DESC",
                                               (tenant, debtor_id))]
        route = view['route'] or rules.recommend_route(view['balance'], disputed=view['status'] == 'dispute', order_cancelled=bool(state.get('order_cancelled')))['route']
        recommendation = rules.recommend_route(view['balance'], disputed=view['status'] == 'dispute', order_cancelled=bool(state.get('order_cancelled')))
        fields = {key: state.get(key) for key in ('claim_sent_on', 'claim_reference', 'duty_amount', 'duty_reference', 'filed_on', 'court_reference', 'case_number', 'act_on', 'writ_number', 'writ_on', 'enforcement_reference', 'promise_amount', 'note')}
        return public(view) | dict(invoices=view['_invoices'], evidence=view['_evidence'], solvency=solvency, deadlines=rules.deadlines(state | dict(status=view['status']), view['oldest_due_on'], context['today']),
                                   economics=rules.economics(view['balance'], route, TARIFF, plan_id) if view['balance'] else None, recommendation=recommendation,
                                   details=json.loads(state.get('details_json') or '{}'), actions=[] if view.get('read_only') or view.get('legacy_review_required') else rules.available_actions(view['status'], route=view['route']), log=logs,
                                   documents=[row | dict(title=document_title(row['kind'], custom)) for row in documents], recognized=recognized, custom_templates=[dict(kind='custom:' + key, title=value['title'], stage=value['stage']) for key, value in custom.items()],
                                   register=register, writ_payments=writ_payments, financing=financing, mail_connected=mail_ready(tenant), **fields)

    @router.get('/debtors/{debtor_id}/package')
    def court_package(debtor_id: str, case_id: str | None = None, user=Depends(ctx.get_user)):
        tenant = user['tenant_id']
        with ctx.database(ctx.config) as c:
            view, context = load_view(c, tenant, debtor_id, case_id)
            custom = {row['id']: dict(row) for row in c.execute('SELECT id,title,stage FROM recovery_custom_templates WHERE tenant_id=?', (tenant,))}
            latest = {}
            for row in scoped_records(c, tenant, debtor_id, 'recovery_documents', 'id,kind,version,created_at', case_id=view.get('case_id')):
                latest.setdefault(row['kind'], row)
            generated = [dict(row) | dict(content=c.execute('SELECT content_base64 FROM recovery_documents WHERE id=? AND tenant_id=?', (row['id'], tenant)).fetchone()['content_base64'],
                                          title=document_title(row['kind'], custom)) for row in latest.values()]
            open_ids = [item['id'] for item in view['_invoices'] if item['balance'] > 0] or [item['id'] for item in view['_invoices']]
            numbers = {item['id']: item['number'] for item in view['_invoices']}
            evidence = [dict(row) for invoice_id in open_ids for row in c.execute(
                "SELECT invoice_id,kind,reference,filename,content_base64,sha256 FROM portfolio_evidence WHERE tenant_id=? AND invoice_id=? AND filename!='' ORDER BY created_at,id", (tenant, invoice_id))]
            org = org_documents.current(c, tenant, context['today'])
        content = court_package_zip(view, context, generated, evidence, numbers, org)
        return Response(content, media_type='application/zip', headers={
            'Content-Disposition': "attachment; filename=\"mandato-package.zip\"; filename*=UTF-8''" + quote(f"Пакет для суда — {view['name']}.zip"[:150]),
            'Cache-Control': 'private, no-store'})

    @router.post('/debtors/{debtor_id}/legacy-assignment')
    def assign_legacy(debtor_id: str, case_id: str, user=Depends(ctx.get_user)):
        manager(user)
        tenant = user['tenant_id']
        with ctx.database(ctx.config, write=True) as c:
            view, context = load_view(c, tenant, debtor_id, case_id)
            if not legacy_required(context, debtor_id):
                ctx.problem(409, 'Прежняя история уже распределена или отсутствует')
            if c.execute('SELECT case_id FROM recovery_case_states WHERE tenant_id=? AND case_id=?', (tenant, case_id)).fetchone():
                ctx.problem(409, 'В выбранном деле уже есть своя история')
            legacy = adopt_history(c, tenant, debtor_id, case_id, user['id'])
            # Human reviews contact authority again after assigning the old aggregate.
            for item in case_views(c, tenant, debtor_id):
                set_reminders(c, tenant, item, active=False)
            log(c, tenant, debtor_id, 'legacy_assigned', legacy['status'], legacy['status'], 'Прежняя история отнесена к делу ' + case_id, user['id'], user['name'], case_id=case_id)
        return dict(ok=True, case_id=case_id)

    @router.patch('/debtors/{debtor_id}')
    def patch_debtor(debtor_id: str, data: DebtorPatch, case_id: str | None = None, user=Depends(ctx.get_user)):
        tenant = user['tenant_id']
        with ctx.database(ctx.config, write=True) as c:
            view, _ = load_view(c, tenant, debtor_id, case_id, mutate=True)
            state, case_id = view['_state'], view['case_id']
            # Only the editable fields change: the award, dates and court facts stay.
            details = json.loads(state.get('details_json') or '{}') | data.model_dump(exclude={'custom_status', 'assignee_id'})
            upsert_state(c, tenant, debtor_id, state['status'], dict(custom_status=single_line(data.custom_status), assignee_id=data.assignee_id, details_json=json.dumps(details, ensure_ascii=False)), case_id=case_id)
        return dict(ok=True)

    @router.post('/debtors/{debtor_id}/actions')
    def action(debtor_id: str, data: ActionInput, case_id: str | None = None, user=Depends(ctx.get_user)):
        if data.action in ('prepare_claim', 'set_route', 'send_to_lawyer', 'to_court'):
            refresh_rates()
        with ctx.database(ctx.config, write=True) as c:
            return apply_action(c, user['tenant_id'], debtor_id, data, user['id'], user['name'], user['role'], case_id=case_id)

    @router.post('/debtors/bulk')
    def bulk(data: BulkInput, user=Depends(ctx.get_user)):
        refresh_rates()
        results = []
        for debtor_id in data.ids:
            try:
                with ctx.database(ctx.config, write=True) as c:
                    document_id = bulk_one(c, data, debtor_id, user)
                results.append(dict(id=debtor_id, ok=True) | (dict(document_id=document_id) if document_id else {}))
            except HTTPException as error:
                results.append(dict(id=debtor_id, ok=False, error=error.detail))
        return dict(items=results, done=sum(item['ok'] for item in results))

    @router.post('/debtors/{debtor_id}/documents', status_code=201)
    def create_document(debtor_id: str, data: DocumentInput, case_id: str | None = None, user=Depends(ctx.get_user)):
        refresh_rates()
        tenant = user['tenant_id']
        with ctx.database(ctx.config, write=True) as c:
            view, context = load_view(c, tenant, debtor_id, case_id, mutate=True)
            return dict(id=generate_document(c, tenant, view, data.kind, user['id'], context['organization']))

    @router.post('/documents/zip')
    def documents_zip(data: DocumentsZipInput, user=Depends(ctx.get_user)):
        """Documents made in one bulk run, in one archive: «Должник — документ.docx»."""
        import zipfile
        tenant = user['tenant_id']
        with ctx.database(ctx.config) as c:
            custom = {row['id']: dict(row) for row in c.execute('SELECT id,title,stage FROM recovery_custom_templates WHERE tenant_id=?', (tenant,))}
            rows = []
            for document_id in dict.fromkeys(data.ids):
                row = c.execute('''SELECT d.kind,d.version,d.content_base64,p.name FROM recovery_documents d
                    JOIN finance_counterparties p ON p.id=d.counterparty_id AND p.tenant_id=d.tenant_id WHERE d.id=? AND d.tenant_id=?''', (document_id, tenant)).fetchone()
                if row:
                    rows.append(row)
        if not rows:
            ctx.problem(404, 'Документы не найдены')
        buffer = io.BytesIO()
        used = set()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for row in rows:
                name = f"{safe_name(row['name'], 60)} — {safe_name(document_title(row['kind'], custom), 60)}"
                unique, n = name, 2
                while unique in used:
                    unique, n = f'{name} ({n})', n + 1
                used.add(unique)
                archive.writestr(unique + '.docx', base64.b64decode(row['content_base64']))
        return Response(buffer.getvalue(), media_type='application/zip',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote('Документы Mandato.zip'), 'Cache-Control': 'private, no-store'})

    @router.get('/documents/{document_id}/download')
    def download(document_id: str, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            row = c.execute('SELECT kind,version,content_base64 FROM recovery_documents WHERE id=? AND tenant_id=?', (document_id, user['tenant_id'])).fetchone()
        if not row:
            ctx.problem(404, 'Документ не найден')
        return Response(base64.b64decode(row['content_base64']), media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                        headers={'Content-Disposition': f'attachment; filename="mandato-{row["kind"]}-v{row["version"]}.docx"', 'Cache-Control': 'private, no-store'})

    @router.get('/organization')
    def organization(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            saved = get_organization(c, user['tenant_id'])
        return dict(full_name=user['company']) | {key: value for key, value in saved.items() if value}

    @router.get('/organization/lookup')
    def lookup_organization(inn: Annotated[str, Query(pattern=r'^(\d{10}|\d{12})$')], user=Depends(ctx.get_user)):
        from . import integration_providers as providers
        settings = providers.binding(user['tenant_id'], 'dadata')
        if not providers.configured(settings, 'dadata'):
            ctx.problem(503, 'Поиск по ИНН пока не подключён. Заполните реквизиты вручную')
        try:
            found = providers.read_party(settings, inn)
        except providers.ProviderUnavailable:
            ctx.problem(502, 'Реестр сейчас не отвечает. Попробуйте позже или заполните реквизиты вручную')
        if not found:
            ctx.problem(404, 'Организация с таким ИНН не найдена')
        # The tax office where the company is registered: the addressee of the request for its bank accounts.
        code = found.pop('tax_office', '')
        if code:
            try:
                unit = providers.read_fns_unit(settings, code)
            except providers.ProviderUnavailable:
                unit = None
            found['fns_office'] = unit['name'] if unit else f'налоговую инспекцию с кодом {code}'
        # A claim goes to the court of the defendant's region (art. 35 APK).
        court = court_for(found.get('legal_address'))
        if court:
            found |= dict(court_name=court['name'], court_address=court['address'])
        return found

    @router.get('/courts')
    def court_list(address: Annotated[str, Query(max_length=500)] = '', user=Depends(ctx.get_user)):
        """All arbitration courts of first instance, and the one for this address when it is clear."""
        return dict(items=court_directory(), match=court_for(address) if address else None)

    @router.put('/organization')
    def save_organization(data: Organization, user=Depends(ctx.get_user)):
        manager(user)
        with ctx.database(ctx.config, write=True) as c:
            payload = json.dumps(data.model_dump(mode='json'), ensure_ascii=False)
            c.execute('''INSERT INTO recovery_organization VALUES(?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at''', (user['tenant_id'], payload, ctx.now()))
        return data.model_dump(mode='json')

    @router.get('/automation')
    def automation(user=Depends(ctx.get_user)):
        from .workflow_delivery import smtp_configured
        with ctx.database(ctx.config) as c:
            return get_automation(c, user['tenant_id']) | dict(mail_connected=smtp_configured(user['tenant_id']))

    @router.put('/automation')
    def save_automation(data: Automation, user=Depends(ctx.get_user)):
        from .workflow import current_policy
        from .workflow_delivery import smtp_configured
        manager(user)
        tenant, stamp, mail = user['tenant_id'], ctx.now(), smtp_configured(user['tenant_id'])
        payload = data.model_dump()
        with ctx.database(ctx.config, write=True) as c:
            row = c.execute('SELECT version FROM recovery_automation WHERE tenant_id=?', (tenant,)).fetchone()
            c.execute('''INSERT INTO recovery_automation VALUES(?,?,?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET data_json=excluded.data_json,version=excluded.version,updated_by=excluded.updated_by,updated_at=excluded.updated_at''',
                      (tenant, json.dumps(payload), (row['version'] if row else 0) + 1, user['id'], stamp))
            # Email reminders run through the established worker and its stored policy.
            old = current_policy(c, tenant)
            policy = dict(enabled=bool(data.enabled and data.channels.email.enabled and mail), cooldown_days=data.channels.email.repeat_days, weekdays=data.weekdays,
                          start_hour=data.start_hour, end_hour=data.end_hour, auto_record_promises=old.get('auto_record_promises', True), auto_record_disputes=old.get('auto_record_disputes', True), version=old['version'] + 1,
                          min_amount=data.channels.email.min_amount, reminder_subject=data.reminder_subject, reminder_body=data.reminder_body)
            c.execute('INSERT INTO workflow_policies VALUES(?,?,?,?,?,?)', (f.uid(), tenant, policy['version'], f._request_json(policy), user['id'], stamp))
        return payload | dict(mail_connected=mail)

    @router.get('/templates')
    def template_list(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            return dict(items=[dict(kind=kind, title=item['title'], stage=item['stage'], body=load_template(c, user['tenant_id'], kind)['body'], default_body=item['body']) for kind, item in templates.DEFAULTS.items()], variables=templates.VARIABLES)

    @router.post('/templates/preview')
    def template_preview(data: PreviewInput, user=Depends(ctx.get_user)):
        """Fill the text being edited with one debtor's data, so the author sees the result before saving."""
        unknown = templates.unknown_variables(data.heading + data.address + data.body)
        if unknown:
            ctx.problem(422, 'Неизвестные переменные: ' + ', '.join(unknown))
        refresh_rates()
        tenant = user['tenant_id']
        with ctx.database(ctx.config) as c:
            view, context = load_view(c, tenant, data.debtor_id, data.case_id)
            values, _ = document_values(view, context['organization'])
        template = dict(heading=data.heading, address=data.address, body=data.body)
        missing = templates.missing_variables(template, values)
        return dict(heading=templates.render(data.heading, values), address=templates.render(data.address, values), body=templates.render(data.body, values),
                    missing=[dict(key=key, label=templates.VARIABLES[key]) for key in missing])

    @router.put('/templates/{kind}')
    def template_save(kind: str, data: TemplateInput, user=Depends(ctx.get_user)):
        manager(user)
        if kind not in templates.DEFAULTS:
            ctx.problem(404, 'Шаблон не найден')
        with ctx.database(ctx.config, write=True) as c:
            c.execute('''INSERT INTO recovery_templates VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,kind) DO UPDATE SET body=excluded.body,updated_by=excluded.updated_by,updated_at=excluded.updated_at''', (user['tenant_id'], kind, data.body, user['id'], ctx.now()))
        return dict(kind=kind)

    @router.delete('/templates/{kind}')
    def template_reset(kind: str, user=Depends(ctx.get_user)):
        manager(user)
        with ctx.database(ctx.config, write=True) as c:
            c.execute('DELETE FROM recovery_templates WHERE tenant_id=? AND kind=?', (user['tenant_id'], kind))
        return dict(kind=kind)

    @router.get('/report')
    def report(user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            debtors = all_cases(c, user['tenant_id'])
            recovered = c.execute('SELECT COALESCE(SUM(p.amount-p.reversed_amount),0) AS amount FROM payments p WHERE p.tenant_id=?', (user['tenant_id'],)).fetchone()['amount']
            duties = sum(item['_state'].get('duty_amount') or 0 for item in debtors if item['_state'].get('duty_reference'))
        return dict(stages=report_rows(debtors), recovered_amount=recovered, duties_paid_amount=duties,
                    by_status=[dict(status=status, label=rules.STATUSES[status][1], count=sum(item['status'] == status for item in debtors), amount=sum(item['balance'] for item in debtors if item['status'] == status)) for status in rules.STATUSES if any(item['status'] == status for item in debtors)])

    def debtors_export(c, tenant, ids=None, stage=None, kind='csv'):
        from .organizations import team as team_rows
        from . import recovery_export as export
        names = {row['id']: row['name'] for row in team_rows(c, tenant)}
        debtors = all_cases(c, tenant)
        if ids is not None:
            order = {debtor_id: index for index, debtor_id in enumerate(ids)}
            debtors = sorted((item for item in debtors if item['id'] in order), key=lambda item: order[item['id']])
        if stage:
            debtors = [item for item in debtors if item['stage'] == stage]
        today = business_today()
        data = export.rows(debtors, names, today)
        headers = {'Cache-Control': 'private, no-store'}
        if kind == 'xlsx':
            return Response(export.to_xlsx(data, today), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                            headers=headers | {'Content-Disposition': 'attachment; filename="mandato-debtors.xlsx"'})
        return Response(export.to_csv(data), media_type='text/csv; charset=utf-8', headers=headers | {'Content-Disposition': 'attachment; filename="mandato-debtors.csv"'})

    @router.get('/report.{kind}')
    def report_file(kind: Literal['csv', 'xlsx'], user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            return debtors_export(c, user['tenant_id'], kind=kind)

    @router.post('/report.{kind}')
    def report_file_shown(kind: Literal['csv', 'xlsx'], data: ExportInput, user=Depends(ctx.get_user)):
        """What the list shows: the tab, filters and search, or only the selected debtors."""
        with ctx.database(ctx.config) as c:
            return debtors_export(c, user['tenant_id'], data.ids, data.stage, kind)

    return router
