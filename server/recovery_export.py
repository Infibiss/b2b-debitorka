"""Debtor list export: one summary of where each case and its money stands.

The same rows go to CSV (for any program) and to XLSX (Excel with amounts as numbers,
dates as dates, a frozen header and a filter)."""
import csv
import io
from datetime import date, datetime

from . import recovery_rules as rules

STAGE_LABELS = {rules.PRETRIAL: 'Досудебный', rules.COURT: 'Суд', rules.ENFORCEMENT: 'Исполнение', rules.CLOSED: 'Закрыт'}

# (header, kind, width). Kinds: text, money (kopeks), int, date, percent.
COLUMNS = (
    ('Должник', 'text', 34), ('ИНН', 'text', 14), ('Этап', 'text', 13), ('Статус', 'text', 24), ('Мой статус', 'text', 18),
    ('Ответственный', 'text', 20), ('Остаток, ₽', 'money', 14), ('Просрочка, дней', 'int', 10), ('Документы, %', 'percent', 11),
    ('Не хватает для суда', 'text', 34), ('Дней на этапе', 'int', 10), ('Претензия отправлена', 'date', 12),
    ('Цена требования, ₽', 'money', 14), ('Пошлина, ₽', 'money', 12), ('Подано в суд', 'date', 12), ('Номер дела', 'text', 16),
    ('Дата судебного акта', 'date', 12), ('Присуждено, ₽', 'money', 14), ('Взыскано по акту, ₽', 'money', 14),
    ('Осталось по акту, ₽', 'money', 14), ('Исполнительный лист', 'text', 18),
)


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def rows(views, names, today):
    """Typed rows in COLUMNS order: kopeks as int, dates as date, empty as None."""
    result = []
    for item in views:
        state = item.get('_state') or {}
        award = item.get('award') or {}
        evidence = item.get('_evidence') or {}
        missing = ', '.join(rules.EVIDENCE_LABELS.get(key, key) for key in evidence.get('missing', ()))
        changed = _day(item.get('stage_changed_at'))
        result.append([
            item['name'], item['inn'] or '', STAGE_LABELS.get(item['stage'], item['stage']), item['status_label'],
            item.get('custom_status') or '', names.get(item.get('assignee_id'), ''), item['balance'], item['days_overdue'],
            item['evidence_score'], missing if item['stage'] == rules.PRETRIAL else '', (today - changed).days if changed else None,
            _day(state.get('claim_sent_on')), state.get('claim_amount'), state.get('duty_amount'), _day(state.get('filed_on')),
            item.get('case_number') or '', _day(state.get('act_on')), award.get('total'), award.get('recovered'), award.get('left'),
            item.get('writ_number') or '',
        ])
    return result


def safe(value):
    """A cell that a spreadsheet would run as a formula is kept as text."""
    value = str(value if value is not None else '')
    return "'" + value if value[:1] in ('=', '+', '-', '@', '\t', '\r') else value


def _csv_cell(value, kind):
    if value is None:
        return ''
    if kind == 'money':
        return f'{value / 100:,.2f}'.replace(',', ' ').replace('.', ',')
    if kind == 'date':
        return value.strftime('%d.%m.%Y')
    if kind in ('int', 'percent'):
        return str(value)
    return safe(value)


def to_csv(data):
    output = io.StringIO()
    writer = csv.writer(output, delimiter=';')
    writer.writerow([name for name, _, _ in COLUMNS])
    for row in data:
        writer.writerow([_csv_cell(value, kind) for value, (_, kind, _) in zip(row, COLUMNS)])
    return ('﻿' + output.getvalue()).encode('utf-8')


def to_xlsx(data, today):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = 'Должники'
    sheet.append([name for name, _, _ in COLUMNS])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='1D5C46')
        cell.alignment = Alignment(wrap_text=True, vertical='top')
    for row in data:
        values = []
        for value, (_, kind, _) in zip(row, COLUMNS):
            if value is None:
                values.append(None)
            elif kind == 'money':
                values.append(value / 100)
            elif kind == 'text':
                values.append(safe(value))
            else:
                values.append(value)
        sheet.append(values)
    for index, (_, kind, width) in enumerate(COLUMNS, start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = width
        style = {'money': '#,##0.00', 'date': 'DD.MM.YYYY', 'int': '0', 'percent': '0'}.get(kind)
        if style:
            for (cell,) in sheet.iter_rows(min_row=2, min_col=index, max_col=index):
                cell.number_format = style
    sheet.freeze_panes = 'B2'
    if data:
        sheet.auto_filter.ref = sheet.dimensions
    book.properties.creator = 'Mandato'
    book.properties.created = datetime.combine(today, datetime.min.time())
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
