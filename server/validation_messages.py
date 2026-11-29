"""Form errors in Russian with the field's name, instead of pydantic's English text.

The API keeps `loc` and `type` for programs; `msg` is what a person reads in the cabinet."""

FIELDS = {
    'email': 'Почта', 'password': 'Пароль', 'name': 'Имя', 'company': 'Компания', 'inn': 'ИНН', 'phone': 'Телефон',
    'amount': 'Сумма', 'balance': 'Сумма', 'reference': 'Номер документа', 'number': 'Номер', 'reason': 'Причина',
    'text': 'Текст', 'body': 'Текст', 'subject': 'Тема', 'title': 'Название', 'notes': 'Комментарий', 'note': 'Комментарий',
    'content': 'Файл', 'content_base64': 'Файл', 'filename': 'Имя файла', 'evidence': 'Документ', 'kind': 'Вид',
    'date': 'Дата', 'paid_on': 'Дата оплаты', 'occurred_on': 'Дата документа', 'issued_on': 'Дата выдачи',
    'valid_until': 'Действует до', 'due_on': 'Срок оплаты', 'sent_on': 'Дата отправки', 'act_on': 'Дата акта',
    'writ_on': 'Дата листа', 'filed_on': 'Дата подачи', 'from_on': 'Дата начала', 'to_on': 'Дата окончания',
    'through_on': 'Дата окончания', 'effective_on': 'Дата', 'as_of': 'Дата', 'received_at': 'Дата получения',
    'invoice_id': 'Счёт', 'invoice_ids': 'Счета', 'selected_rows': 'Строки', 'role': 'Роль', 'status': 'Статус',
    'stage': 'Этап', 'tone': 'Тон', 'source': 'Источник', 'bank_details': 'Реквизиты', 'decision': 'Решение',
    'installments': 'Платежи по графику', 'weekdays': 'Дни недели', 'case_number': 'Номер дела', 'token': 'Ссылка',
    'personal_data_consent': 'Согласие на обработку данных', 'terms_accepted': 'Согласие с условиями',
    'min_amount': 'Минимальная сумма', 'due_date': 'Срок оплаты', 'issue_date': 'Дата счёта', 'counterparty': 'Контрагент',
}


def field_name(loc):
    names = [part for part in loc if isinstance(part, str) and part not in ('body', 'query', 'path')]
    if not names:
        return ''
    return FIELDS.get(names[-1], '')


def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def describe(item):
    kind, ctx, msg = item.get('type', ''), item.get('ctx') or {}, str(item.get('msg', ''))
    if kind == 'value_error':
        text = str(ctx.get('error') or msg)
        if 'email' in text.lower():
            return 'Проверьте адрес почты'
        return text.removeprefix('Value error, ')
    if kind == 'assertion_error':
        return msg.removeprefix('Assertion failed, ')
    if kind == 'missing':
        return 'Заполните поле'
    if kind == 'string_too_short':
        return 'Заполните поле' if ctx.get('min_length') == 1 else f"Не короче {ctx.get('min_length')} {_plural(ctx.get('min_length', 0), 'символа', 'символов', 'символов')}"
    if kind == 'string_too_long':
        return f"Не длиннее {ctx.get('max_length')} {_plural(ctx.get('max_length', 0), 'символа', 'символов', 'символов')}"
    if kind == 'too_short':
        return 'Выберите хотя бы один вариант' if ctx.get('min_length') == 1 else f"Нужно не меньше {ctx.get('min_length')}"
    if kind == 'too_long':
        return f"Не больше {ctx.get('max_length')} за раз"
    if kind == 'greater_than':
        return f"Должно быть больше {ctx.get('gt')}"
    if kind == 'greater_than_equal':
        return f"Должно быть не меньше {ctx.get('ge')}"
    if kind == 'less_than':
        return f"Должно быть меньше {ctx.get('lt')}"
    if kind == 'less_than_equal':
        return f"Должно быть не больше {ctx.get('le')}"
    if kind in ('int_parsing', 'int_type', 'float_parsing', 'float_type', 'decimal_parsing', 'int_from_float'):
        return 'Нужно число'
    if kind.startswith('date') or kind.startswith('datetime'):
        return 'Нужна дата в формате ДД.ММ.ГГГГ'
    if kind == 'string_pattern_mismatch':
        return 'Неверный формат'
    if kind in ('literal_error', 'enum'):
        return 'Выберите значение из списка'
    if kind in ('bool_parsing', 'bool_type'):
        return 'Нужно «да» или «нет»'
    if kind == 'extra_forbidden':
        return 'Лишнее поле'
    if kind == 'json_invalid':
        return 'Запрос не прочитан, обновите страницу'
    return 'Проверьте значение'


def russian(item):
    text = describe(item)
    label = field_name(item.get('loc') or ())
    return f'{label}: {text}' if label else text
