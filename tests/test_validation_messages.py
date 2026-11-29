"""Form errors reach the client in Russian, with the field's name, not pydantic's English."""
from server.validation_messages import russian
from tests.test_api import client, register  # noqa: F401  (fixture)


def test_common_pydantic_errors_read_in_russian():
    assert russian({'type': 'missing', 'loc': ('body', 'email'), 'msg': 'Field required'}) == 'Почта: Заполните поле'
    assert russian({'type': 'string_too_long', 'loc': ('body', 'reason'), 'ctx': {'max_length': 2000}}) == 'Причина: Не длиннее 2000 символов'
    assert russian({'type': 'too_short', 'loc': ('body', 'invoice_ids'), 'ctx': {'min_length': 1}}) == 'Счета: Выберите хотя бы один вариант'
    assert russian({'type': 'value_error', 'loc': ('body', 'inn'), 'msg': 'Value error, ИНН должен содержать 10 или 12 цифр',
                    'ctx': {'error': ValueError('ИНН должен содержать 10 или 12 цифр')}}) == 'ИНН: ИНН должен содержать 10 или 12 цифр'
    assert russian({'type': 'greater_than', 'loc': ('body', 'amount'), 'ctx': {'gt': 0}}) == 'Сумма: Должно быть больше 0'
    assert russian({'type': 'date_from_datetime_parsing', 'loc': ('body', 'paid_on')}) == 'Дата оплаты: Нужна дата в формате ДД.ММ.ГГГГ'
    assert russian({'type': 'something_new', 'loc': ('body', 'unknown_field')}) == 'Проверьте значение'


def test_api_answers_validation_errors_in_russian(client):
    response = client.post('/api/auth/register', json={'name': 'Анна', 'company': 'ООО Поставка', 'email': 'не почта', 'password': 'Correct-horse-24!'})
    assert response.status_code == 422
    messages = [item['msg'] for item in response.json()['detail']]
    assert messages and all(not any('a' <= ch.lower() <= 'z' for ch in text.split(':')[-1]) for text in messages), messages
    assert response.json()['detail'][0]['loc'][-1] == 'email'
