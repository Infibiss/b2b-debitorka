"""URRobot stage 5: the debtor list exports what the screen shows, with readable columns."""
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)


def debtor_ids(client):
    return {item['name']: item['id'] for item in client.get('/api/recovery/debtors').json()['items']}


def test_export_takes_the_shown_debtors_in_order_with_readable_stage_and_assignee(client):
    register(client)
    invoice(client)
    invoice(client, company='ООО Юг', inn='7801234567', email='yug@example.ru', number='СЧ-25')
    invoice(client, company='ООО Запад', inn='7901234567', email='zapad@example.ru', number='СЧ-26')
    ids = debtor_ids(client)
    me = client.get('/api/workflow/team').json()['members'][0]
    assert client.post('/api/recovery/debtors/bulk', json=dict(ids=[ids['ООО Юг']], action='assign', assignee_id=me['id'])).json()['done'] == 1

    shown = client.post('/api/recovery/report.csv', json=dict(ids=[ids['ООО Юг'], ids['ООО Север']], stage='pretrial'))
    assert shown.status_code == 200, shown.text
    lines = shown.text.lstrip('﻿').strip().splitlines()
    assert lines[0].split(';')[:6] == ['Должник', 'ИНН', 'Этап', 'Статус', 'Мой статус', 'Ответственный']
    assert [line.split(';')[0] for line in lines[1:]] == ['ООО Юг', 'ООО Север']
    yug = lines[1].split(';')
    assert yug[2] == 'Досудебный' and yug[5] == me['name']
    assert 'pretrial' not in shown.text and me['id'] not in shown.text

    # Another tab shows none of them; the plain download still gives everyone.
    assert client.post('/api/recovery/report.csv', json=dict(ids=list(ids.values()), stage='court')).text.strip().count('\n') == 0
    assert client.get('/api/recovery/report.csv').text.count('ООО ') == 3


def test_summary_columns_and_xlsx_with_numbers_dates_and_journal(client):
    import io
    from openpyxl import load_workbook
    register(client)
    invoice(client, company='=ООО Формула', inn='7801234567')
    ids = list(debtor_ids(client).values())

    text = client.post('/api/recovery/report.csv', json=dict(ids=ids)).text
    header = text.lstrip('\ufeff').splitlines()[0].split(';')
    assert {'Не хватает для суда', 'Дней на этапе', 'Присуждено, ₽', 'Осталось по акту, ₽'} <= set(header)
    assert "'=ООО Формула" in text  # a formula is never handed to the spreadsheet

    response = client.post('/api/recovery/report.xlsx', json=dict(ids=ids))
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml')
    sheet = load_workbook(io.BytesIO(response.content)).active
    titles = [cell.value for cell in sheet[1]]
    row = {title: cell.value for title, cell in zip(titles, sheet[2])}
    assert row['Должник'] == "'=ООО Формула" and row['Остаток, ₽'] == 1250.5 and isinstance(row['Остаток, ₽'], float)
    assert 'Договор' in row['Не хватает для суда'] and row['Этап'] == 'Досудебный'
    assert sheet.freeze_panes == 'B2'
    assert client.get('/api/recovery/report.xlsx').status_code == 200
    assert client.get('/api/recovery/report.pdf').status_code == 422

    actions = [item['action'] for item in client.get('/api/audit').json()['items']]
    assert actions.count('Выгрузка отчёта') >= 3
