"""Debtor register from Excel: header row search, confirmed column mapping, remembered setup."""
import base64
import importlib
import io
from datetime import datetime

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    for key in ('DATABASE_URL', 'APP_URL', 'RENDER_EXTERNAL_URL', 'SMTP_HOST', 'SMTP_FROM'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('APP_ENV', 'test')
    monkeypatch.setenv('SECURE_COOKIES', 'false')
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'register.db'))
    main = importlib.import_module('server.main')
    clients = []

    def make(email):
        client = TestClient(main.create_app())
        client.__enter__()
        clients.append(client)
        response = client.post('/api/auth/register', json={'name': 'Бухгалтер', 'company': 'Поставщик ' + email, 'email': email, 'password': 'Register-testing-2026'})
        assert response.status_code == 201, response.text
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def workbook(rows, extra_sheet=False):
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = 'Долги'
    for row in rows:
        sheet.append(row)
    if extra_sheet:
        book.create_sheet('Пусто')
    buffer = io.BytesIO()
    book.save(buffer)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


HEADERS = ['№ п/п', 'Наименование контрагента', 'ИНН', 'Счёт №', 'Дата документа', 'Оплатить до', 'Сумма долга, руб.', 'Менеджер']


def accounting_export(*numbers):
    rows = [['Реестр дебиторской задолженности на 01.11.2026'], [], HEADERS]
    for index, number in enumerate(numbers, 1):
        rows.append([index, 'ООО Берёзка', '7701234567', number, datetime(2026, 9, 1), datetime(2026, 9, 15), 125050.5, 'Ирина'])
    rows.append([None, 'Итого', None, None, None, None, 125050.5 * len(numbers), None])
    return workbook(rows, extra_sheet=True)


def test_excel_register_needs_confirmed_mapping_then_remembers_it(make_client):
    client = make_client('register@example.ru')
    content = accounting_export('A-1', 'A-2')
    preview = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx'}).json()
    assert preview['header_row'] == 3 and preview['sheets'] == ['Долги', 'Пусто']
    assert preview['mapping'] == {'company': 1, 'inn': 2, 'number': 3, 'issued_on': 4, 'due_on': 5, 'amount': 6}
    assert preview['mapping_required'] is True and preview['profile_applied'] is False
    assert preview['errors'] == [] and [item['number'] for item in preview['items']] == ['A-1', 'A-2']
    assert preview['items'][0]['amount'] == 12505050
    assert preview['items'][0]['issued_on'] == '2026-09-01' and preview['items'][0]['due_on'] == '2026-09-15'
    assert preview['columns'][7] == {'index': 7, 'header': 'Менеджер', 'sample': 'Ирина'}

    # The unused «Менеджер» column is not dropped silently: a person confirms the mapping.
    refused = client.post('/api/invoices/import', json={'content': content, 'format': 'xlsx'})
    assert refused.status_code == 422 and client.get('/api/invoices').json()['items'] == []
    confirmed = client.post('/api/invoices/import', json={'content': content, 'format': 'xlsx', 'mapping': preview['mapping']})
    assert confirmed.json() == {'imported': 2, 'skipped': 0}

    later = accounting_export('A-1', 'A-2', 'A-3')
    again = client.post('/api/invoices/import/preview', json={'content': later, 'format': 'xlsx'}).json()
    assert again['profile_applied'] is True and again['mapping_required'] is False and again['duplicate_count'] == 2
    assert client.post('/api/invoices/import', json={'content': later, 'format': 'xlsx'}).json() == {'imported': 1, 'skipped': 2}

    # Another organisation does not see this setup.
    other = make_client('other@example.ru')
    assert other.post('/api/invoices/import/preview', json={'content': later, 'format': 'xlsx'}).json()['profile_applied'] is False


def test_person_can_fix_mapping_and_header_row(make_client):
    client = make_client('fix@example.ru')
    rows = [['Покупатель', 'Номер', 'Дата', 'Срок', 'Сумма', 'Оплачено'], ['ООО Юг', 'Б-7', '01.09.2026', '15.09.2026', '1000', '250']]
    content = workbook(rows)
    preview = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx'}).json()
    assert preview['items'][0]['paid_amount'] == 25000
    without_paid = {key: value for key, value in preview['mapping'].items() if key != 'paid_amount'}
    fixed = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx', 'mapping': without_paid}).json()
    assert fixed['items'][0]['paid_amount'] == 0 and fixed['mapping_required'] is False

    duplicate = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx', 'mapping': without_paid | {'notes': 0}}).json()
    assert duplicate['items'] == [] and 'нескольких' in duplicate['errors'][0]['message']
    unknown = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx', 'mapping': {'status': 1}}).json()
    assert unknown['items'] == [] and unknown['errors']
    missing = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx', 'mapping': {'company': 0}}).json()
    assert missing['mapping_required'] is True and 'Срок оплаты' in missing['errors'][0]['message']
    wrong_row = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx', 'header_row': 2}).json()
    assert wrong_row['header_row'] == 2 and wrong_row['items'] == []


def test_semicolon_csv_with_extra_column_and_row_numbers(make_client):
    client = make_client('csv@example.ru')
    content = 'Контрагент;Номер счёта;Дата счёта;Срок оплаты;Сумма;Ответственный\nООО Север;С-1;01.10.2026;21.10.2026;1 250,50;Ирина\nООО Юг;С-2;01.10.2026;31.09.2026;10;Ирина\n'
    preview = client.post('/api/invoices/import/preview', json={'content': content}).json()
    assert preview['mapping_required'] is True and preview['errors'] == [{'row': 3, 'message': 'Дата должна быть ДД.ММ.ГГГГ или ГГГГ-ММ-ДД'}]


def test_damaged_or_old_excel_is_a_clear_error(make_client):
    client = make_client('bad@example.ru')
    for value in ('not-base64', 'UEsDBA=='):
        result = client.post('/api/invoices/import/preview', json={'content': value, 'format': 'xlsx'})
        assert result.status_code == 200 and result.json()['items'] == [] and result.json()['errors']


WRIT_HEADERS = ['Контрагент', 'ИНН', 'Номер счёта', 'Дата счёта', 'Срок оплаты', 'Сумма', 'Номер исполнительного листа', 'Дата листа',
                'Номер дела', 'Дата вступления в силу', 'Сумма по исполнительному листу']


def writ_register(*rows):
    return workbook([WRIT_HEADERS, *rows])


def test_writ_columns_are_recognised_next_to_invoice_dates_and_numbers(make_client):
    from server.register_import import suggest
    mapping = suggest(WRIT_HEADERS)
    assert mapping['number'] == 2 and mapping['issued_on'] == 3 and mapping['amount'] == 5
    assert [mapping[key] for key in ('writ_number', 'writ_on', 'case_number', 'in_force_on', 'award_amount')] == [6, 7, 8, 9, 10]


def test_invoices_of_one_writ_start_as_one_case_at_the_writ_stage(make_client):
    client = make_client('writs@example.ru')
    writ = ['ФС 012345678', datetime(2026, 8, 20), 'А40-123/2026', datetime(2026, 8, 10)]
    content = writ_register(
        ['ООО Берёзка', '7701234567', 'СЧ-1', datetime(2026, 3, 1), datetime(2026, 3, 15), 100000, *writ, 250000],
        ['ООО Берёзка', '7701234567', 'СЧ-2', datetime(2026, 4, 1), datetime(2026, 4, 15), 120000, *writ, 250000],
        ['ООО Ромашка', '7702345678', 'Р-9', datetime(2026, 5, 1), datetime(2026, 5, 15), 50000, None, None, None, None, None],
    )
    preview = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx'}).json()
    assert preview['writ_count'] == 2 and not preview['errors']
    result = client.post('/api/invoices/import', json={'content': content, 'format': 'xlsx', 'mapping': preview['mapping']}).json()
    assert result == {'imported': 3, 'skipped': 0, 'writs': 1, 'writ_errors': []}
    debtors = {item['name']: item for item in client.get('/api/recovery/debtors').json()['items']}
    card = client.get(f"/api/recovery/debtors/{debtors['ООО Берёзка']['id']}").json()
    # One writ, one case: both invoices, the writ's total written on each row is the award.
    assert card['status'] == 'writ_received' and len(card['cases']) == 1 and len(card['invoice_ids']) == 2
    assert card['award']['total'] == 25_000_000 and card['writ_number'] == 'ФС 012345678'
    assert client.get(f"/api/recovery/debtors/{debtors['ООО Ромашка']['id']}").json()['status'] == 'new'


def test_writ_row_without_its_dates_is_refused(make_client):
    client = make_client('writs-bad@example.ru')
    content = writ_register(['ООО Берёзка', '7701234567', 'СЧ-1', datetime(2026, 3, 1), datetime(2026, 3, 15), 100000, 'ФС 1', None, 'А40-1/2026', None, None])
    preview = client.post('/api/invoices/import/preview', json={'content': content, 'format': 'xlsx'}).json()
    assert preview['errors'] and 'Для исполнительного листа заполните' in preview['errors'][0]['message']
