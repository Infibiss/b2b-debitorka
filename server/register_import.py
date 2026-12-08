"""Debtor register from CSV or Excel.

Finds the header row, suggests which column is which field and lets a person
confirm it. A confirmed mapping is remembered per organisation for the same set
of headers, so the next upload from the same accounting export needs no setup.
Unknown columns are never dropped silently: without a confirmed or remembered
mapping the import stays a preview.
"""
import csv
import hashlib
import io
import json
from typing import Literal

from pydantic import Field, StrictInt

from .accounting_import import read_xlsx
from .business_time import business_today
from .csv_import import HEADERS, REQUIRED, convert_row, header_key, parse_date, rubles_to_kopeks
from .models import Input

# A register of debts already won in court carries the writ: those invoices start at the writ stage.
WRIT_FIELDS = ('writ_number', 'writ_on', 'case_number', 'in_force_on', 'award_amount')
FIELDS = ('company', 'inn', 'email', 'number', 'issued_on', 'due_on', 'amount', 'paid_amount', 'balance', 'notes', 'currency') + WRIT_FIELDS
LABELS = {'company': 'Контрагент', 'inn': 'ИНН', 'email': 'Email', 'number': 'Номер счёта', 'issued_on': 'Дата счёта',
          'due_on': 'Срок оплаты', 'amount': 'Сумма', 'paid_amount': 'Оплачено', 'balance': 'Остаток', 'notes': 'Примечание',
          'currency': 'Валюта', 'writ_number': 'Номер исполнительного листа', 'writ_on': 'Дата листа', 'case_number': 'Номер дела',
          'in_force_on': 'Решение вступило в силу', 'award_amount': 'Присуждено'}
# Checked in order; the first field whose word occurs in a header wins.
SYNONYMS = (
    # Writ columns go first: their headers also contain «дата», «номер» and «сумма».
    ('writ_on', ('дата листа', 'дата исполнительного', 'лист выдан', 'дата выдачи листа')),
    ('in_force_on', ('вступ', 'законную силу')),
    ('award_amount', ('присужд', 'по решению', 'по листу', 'по исполнительному')),
    ('writ_number', ('исполнительн', 'номер листа', '№ листа', 'writ')),
    ('case_number', ('номер дела', '№ дела', 'дело №', 'номер судебного дела', 'case number')),
    ('inn', ('инн', 'inn')),
    ('email', ('email', 'e-mail', 'почта')),
    ('due_on', ('срок', 'оплатить до', 'due')),
    ('issued_on', ('дата', 'date')),
    ('paid_amount', ('оплачено', 'оплата', 'paid')),
    ('balance', ('остаток', 'задолженн', 'долг', 'сальдо', 'balance', 'outstanding')),
    ('amount', ('сумма', 'итого', 'amount')),
    ('number', ('номер', '№', 'счет', 'счёт', 'документ', 'number')),
    ('company', ('контрагент', 'покупатель', 'заказчик', 'должник', 'клиент', 'организац', 'наименование', 'company')),
    ('notes', ('примечан', 'коммент', 'notes')),
    ('currency', ('валют', 'currency')),
)
OPTIONAL_MONEY = ('paid_amount', 'balance', 'currency')
MAX_ROWS = 10_000
MAX_COLUMNS = 100
# base64 of a 2 MB Excel file plus JSON
REGISTER_BODY_BYTES = 3_200_000
REGISTER_PATHS = ('/api/invoices/import', '/api/invoices/import/preview')
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS invoice_import_profiles (
 tenant_id TEXT NOT NULL REFERENCES tenants(id),signature TEXT NOT NULL,mapping_json TEXT NOT NULL,
 header_row INTEGER NOT NULL,actor_id TEXT NOT NULL,updated_at TEXT NOT NULL,PRIMARY KEY(tenant_id,signature)
)
"""


class RegisterInput(Input):
    content: str = Field(min_length=1, max_length=3_000_000)
    format: Literal['csv', 'xlsx'] = 'csv'
    sheet: str | None = Field(default=None, max_length=100)
    header_row: StrictInt | None = Field(default=None, ge=1, le=1000)
    mapping: dict[str, StrictInt] | None = Field(default=None, max_length=len(FIELDS))


def initialize_schema(connection):
    connection.execute(SCHEMA_SQL)


def table_rows(data):
    """All rows of the file as text cells, and the sheet names for Excel."""
    if data.format == 'xlsx':
        rows, sheets = read_xlsx(data.content, data.sheet, cached_values=True, max_rows=MAX_ROWS)
        return rows, sheets
    content = data.content.lstrip('﻿')
    lines = content.splitlines()
    sample = '\n'.join(lines[:30])
    delimiter = max((';', ',', '\t'), key=sample.count) if sample else ';'
    try:
        rows = []
        for index, row in enumerate(csv.reader(io.StringIO(content), delimiter=delimiter, strict=True), 1):
            if index > MAX_ROWS + 1000:
                raise ValueError('Не более 10 000 счетов')
            if len(row) > MAX_COLUMNS:
                raise ValueError('Не более 100 столбцов')
            rows.append(row)
        return rows, []
    except csv.Error as error:
        raise ValueError('Некорректное экранирование CSV') from error


def field_for(header):
    key = header_key(header)
    if not key or 'п/п' in key:
        return None
    exact = HEADERS.get(key)
    if exact:
        return exact
    for field, words in SYNONYMS:
        if any(word in key for word in words):
            return field
    return None


def suggest(headers):
    mapping = {}
    for index, header in enumerate(headers):
        field = field_for(header)
        if field and field not in mapping:
            mapping[field] = index
    # A register with one money column usually calls it «долг»: that is the amount owed.
    if 'amount' not in mapping and 'balance' in mapping and 'paid_amount' not in mapping:
        mapping['amount'] = mapping.pop('balance')
    return mapping


def detect_header(rows):
    best, best_score = 0, 0
    for index, row in enumerate(rows[:30]):
        score = len(REQUIRED.intersection(suggest(row)))
        if score > best_score:
            best, best_score = index, score
    return best if best_score >= 3 else 0


def signature(headers):
    return hashlib.sha256('\x1f'.join(header_key(h) for h in headers).encode()).hexdigest()


def strictly_known(headers):
    keys = [HEADERS.get(header_key(h)) for h in headers if h.strip()]
    return all(keys) and len(set(keys)) == len(keys)


def explicit_mapping(mapping, headers):
    unknown = set(mapping).difference(FIELDS)
    if unknown:
        raise ValueError('Неизвестные поля сопоставления')
    if any(not 0 <= index < len(headers) for index in mapping.values()):
        raise ValueError('Столбец сопоставления не найден в файле')
    if len(set(mapping.values())) != len(mapping):
        raise ValueError('Один столбец выбран для нескольких полей')
    return dict(mapping)


def writ_of(cells):
    """The writ named in a row, or None; ValueError says what is missing or wrong."""
    if not any(cells.values()):
        return None
    if not cells.get('writ_number'):
        raise ValueError('Укажите номер исполнительного листа')
    missing = [LABELS[key] for key in ('writ_on', 'case_number', 'in_force_on') if not cells.get(key)]
    if missing:
        raise ValueError('Для исполнительного листа заполните: ' + ', '.join(missing))
    writ_on, in_force_on = parse_date(cells['writ_on']), parse_date(cells['in_force_on'])
    if writ_on > str(business_today()) or in_force_on > str(business_today()):
        raise ValueError('Даты листа и вступления в силу не могут быть в будущем')
    if in_force_on > writ_on:
        raise ValueError('Лист выдаётся после вступления решения в силу: проверьте даты')
    award = rubles_to_kopeks(cells['award_amount']) if cells.get('award_amount') else None
    if award == 0:
        raise ValueError('Присуждённая сумма должна быть больше нуля')
    return dict(writ_number=cells['writ_number'][:100], writ_on=writ_on, case_number=cells['case_number'][:100], in_force_on=in_force_on, award_amount=award)


def convert(rows, header_index, mapping, writs=None):
    items, errors = [], []
    writs = [] if writs is None else writs
    for index in range(header_index + 1, len(rows)):
        line, row = index + 1, rows[index]
        if not any(str(value).strip() for value in row):
            continue
        cells = {field: (row[position].strip() if position < len(row) else '') for field, position in mapping.items()}
        # Totals and sub-headings carry no number or dates and no real counterparty.
        company = cells.get('company', '').casefold()
        if not any(cells.get(field) for field in ('number', 'issued_on', 'due_on')) and (not company or company.startswith(('итог', 'всего'))):
            continue
        if len(items) + len(errors) >= MAX_ROWS:
            errors.append({'row': line, 'message': 'Не более 10 000 счетов'})
            break
        for field in OPTIONAL_MONEY:
            if field in cells and not cells[field]:
                del cells[field]
        try:
            writ = writ_of({key: cells.pop(key) for key in WRIT_FIELDS if key in cells})
            items.append(convert_row(cells))
            writs.append(writ)
        except ValueError as error:
            errors.append({'row': line, 'message': str(error)})
    return items, errors


def load_profile(connection, tenant_id, key):
    row = connection.execute('SELECT mapping_json FROM invoice_import_profiles WHERE tenant_id=? AND signature=?', (tenant_id, key)).fetchone()
    return json.loads(row['mapping_json']) if row else None


def save_profile(connection, tenant_id, parsed, actor_id, stamp):
    connection.execute('''INSERT INTO invoice_import_profiles(tenant_id,signature,mapping_json,header_row,actor_id,updated_at) VALUES(?,?,?,?,?,?)
        ON CONFLICT(tenant_id,signature) DO UPDATE SET mapping_json=excluded.mapping_json,header_row=excluded.header_row,actor_id=excluded.actor_id,updated_at=excluded.updated_at''',
                       (tenant_id, parsed['signature'], json.dumps(parsed['mapping'], sort_keys=True), parsed['header_row'], actor_id, stamp))


def parse_register(connection, tenant_id, data):
    """Preview of a register file: items, row errors and how its columns were read."""
    result = dict(items=[], errors=[], writs=[], columns=[], mapping={}, header_row=1, sheets=[], sheet=data.sheet,
                  mapping_required=False, profile_applied=False, signature='')
    try:
        rows, result['sheets'] = table_rows(data)
    except ValueError as error:
        result['errors'] = [{'row': 1, 'message': str(error)}]
        return result
    if result['sheets'] and not data.sheet:
        result['sheet'] = result['sheets'][0]
    if not any(any(str(value).strip() for value in row) for row in rows):
        result['errors'] = [{'row': 1, 'message': 'Файл пустой'}]
        return result
    header_index = data.header_row - 1 if data.header_row else detect_header(rows)
    if header_index >= len(rows):
        result['errors'] = [{'row': header_index + 1, 'message': 'В файле нет такой строки'}]
        return result
    headers = [str(value).strip() for value in rows[header_index]]
    while headers and not headers[-1]:
        headers.pop()
    key = signature(headers)
    samples = next((row for row in rows[header_index + 1:] if any(str(v).strip() for v in row)), [])
    result.update(header_row=header_index + 1, signature=key,
                  columns=[dict(index=i, header=h, sample=(samples[i].strip()[:60] if i < len(samples) else '')) for i, h in enumerate(headers)])
    try:
        if data.mapping is not None:
            mapping = explicit_mapping(data.mapping, headers)
        else:
            remembered = load_profile(connection, tenant_id, key)
            result['profile_applied'] = remembered is not None
            mapping = remembered or suggest(headers)
            result['mapping_required'] = remembered is None and not strictly_known(headers)
    except ValueError as error:
        result['errors'] = [{'row': header_index + 1, 'message': str(error)}]
        return result
    result['mapping'] = mapping
    missing = [field for field in FIELDS if field in REQUIRED and field not in mapping]
    if missing:
        result['mapping_required'] = True
        result['errors'] = [{'row': header_index + 1, 'message': 'Выберите столбцы: ' + ', '.join(LABELS[field] for field in missing)}]
        return result
    result['items'], result['errors'] = convert(rows, header_index, mapping, result['writs'])
    if not result['items'] and not result['errors']:
        result['errors'] = [{'row': header_index + 2, 'message': 'Нет счетов'}]
    return result
