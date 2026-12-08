"""Template editor: try unsaved text on a debtor, edit own documents, nothing leaks between organisations."""
from tests.test_recovery import client, ready  # noqa: F401

CUSTOM = dict(title='Письмо', stage='pretrial', heading='ПИСЬМО', address='{{debtor.name}}', body='Уважаемые коллеги из {{debtor.name}}, долг {{principal}} руб.')


def test_preview_fills_the_text_with_the_debtors_data(client):
    key, _ = ready(client)
    response = client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, heading='ПРЕТЕНЗИЯ', address='Кому: {{debtor.name}}', body='ИНН {{debtor.inn}}, долг {{principal}}'))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['heading'] == 'ПРЕТЕНЗИЯ' and '{{' not in result['body'] + result['address']
    assert 'ИНН ' in result['body'] and result['address'].startswith('Кому: ') and result['missing'] == []
    # Nothing was stored: the debtor still has no documents.
    assert client.get(f'/api/recovery/debtors/{key}').json()['documents'] == []


def test_preview_names_what_is_empty_and_rejects_unknown_variables(client):
    key, _ = ready(client)
    # A debtor still in pre-trial work has no court case yet.
    result = client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, body='Дело {{case_number}}, договор {{contract}}')).json()
    assert [row['key'] for row in result['missing']] == ['case_number'] and result['missing'][0]['label'] == 'Номер дела'
    assert client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, body='{{nope}}')).status_code == 422
    assert client.post('/api/recovery/templates/preview', json=dict(debtor_id='missing', body='{{debtor.name}}')).status_code == 404


def test_own_document_is_edited_and_foreign_or_missing_ones_are_not(client):
    from tests.test_api import register
    key, _ = ready(client)
    created = client.post('/api/recovery/custom-templates', json=CUSTOM)
    assert created.status_code == 201, created.text
    template_id = created.json()['id']
    assert client.put(f'/api/recovery/custom-templates/{template_id}', json=CUSTOM | dict(title='Письмо-2')).status_code == 200
    assert client.get('/api/recovery/custom-templates').json()['items'][0]['title'] == 'Письмо-2'
    assert client.put('/api/recovery/custom-templates/missing', json=CUSTOM).status_code == 404
    client.post('/api/auth/logout')
    register(client, 'other@example.ru')
    assert client.put(f'/api/recovery/custom-templates/{template_id}', json=CUSTOM).status_code == 404
    assert client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, body='{{debtor.name}}')).status_code == 404
