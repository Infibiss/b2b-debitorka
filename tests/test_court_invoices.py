"""What goes to court is fixed at hand-over: only overdue invoices, and later ones on the same contract form a new case."""
from datetime import timedelta

from server.business_time import business_today
from tests.test_api import invoice
from tests.test_recovery import client, evidence, ready, to_court  # noqa: F401


def contract(client, debtor, *items):
    response = client.post('/api/workflow/contracts', json=dict(counterparty_id=debtor, number='П-7/2026', invoice_ids=[item['id'] for item in items]))
    assert response.status_code == 201, response.text
    return response.json()['case_id']


def view(client, key, case=None):
    response = client.get(f'/api/recovery/debtors/{key}', params={'case_id': case} if case else {})
    assert response.status_code == 200, response.text
    return response.json()


def body(client, key, text, case=None):
    response = client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, case_id=case, body=text))
    assert response.status_code == 200, response.text
    return response.json()['body']


def test_claim_leaves_out_invoices_not_yet_due(client):
    key, first = ready(client)
    later = invoice(client, number='СЧ-25', amount=10_000_000, due_on=str(business_today() + timedelta(days=10)))
    contract(client, key, first, later)
    text = body(client, key, '{{principal}}|{{invoices}}')
    assert text.startswith('500 000,00|') and 'СЧ-24' in text and 'СЧ-25' not in text


def test_court_case_keeps_its_invoices_and_later_ones_open_a_new_case(client):
    key, first = ready(client)
    later = invoice(client, number='СЧ-25', amount=10_000_000, due_on=str(business_today() + timedelta(days=10)))
    case = contract(client, key, first, later)
    evidence(client, later['id'])
    to_court(client, key)

    cases = {item['case_id']: item for item in view(client, key)['cases']}
    assert set(cases) == {case, case + ':2'}
    court = view(client, key, case)
    assert court['stage'] == 'court' and court['invoice_ids'] == [first['id']] and not court['legacy_review_required']
    assert court['balance'] == 50_000_000 and court['documents'], 'the claim stays with the court case'
    fresh = view(client, key, case + ':2')
    assert fresh['status'] == 'new' and fresh['invoice_ids'] == [later['id']] and not fresh['documents']

    # An invoice added to the contract after hand-over joins the open case, not the one in court.
    extra = invoice(client, number='СЧ-26', amount=5_000_000)
    contract(client, key, extra)
    assert view(client, key, case)['invoice_ids'] == [first['id']]
    assert set(view(client, key, case + ':2')['invoice_ids']) == {later['id'], extra['id']}
    assert body(client, key, '{{principal}}', case) == '500 000,00'
