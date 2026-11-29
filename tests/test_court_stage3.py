"""URRobot stage 3: paid duty kept after a cancelled order, decision date kept,
claims without a written contract, copy of the lawsuit before filing, payment during court."""
from datetime import timedelta

from server import recovery
from server.business_time import business_today
from server.database import database
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from tests.test_recovery import ORGANIZATION, DETAILS, act, detail, ready, to_court

TODAY = str(business_today())


def to_filing(client, key, route):
    to_court(client, key)
    act(client, key, 'set_route', route=route)
    act(client, key, 'duty_paid', reference='ПП-1')
    act(client, key, 'send_to_lawyer')
    act(client, key, 'lawyer_approve')
    assert detail(client, key)['status'] == 'ready_to_file'


def values(client, key):
    with database(client.app.state.config) as c:
        tenant = c.execute('SELECT tenant_id FROM users').fetchone()['tenant_id']
        view, _ = recovery.load_view(c, tenant, key)
    return recovery.document_values(view, ORGANIZATION)[0]


def test_lawsuit_needs_copy_sent_before_filing(client):
    key, _ = ready(client, amount=90_000_000)
    to_filing(client, key, 'statement_of_claim')
    card = detail(client, key)
    assert 'copy_sent' in card['actions'] and card['next_step']['action'] == 'copy_sent'
    refused = client.post(f'/api/recovery/debtors/{key}/actions', json=dict(action='file', filed_on=TODAY, reference='А40-1'))
    assert refused.status_code == 409 and 'копию иска' in refused.json()['detail']
    act(client, key, 'copy_sent', sent_on=TODAY, reference='80091234567890')
    assert detail(client, key)['next_step']['action'] == 'file'
    assert values(client, key)['copy_reference'] == '80091234567890'
    act(client, key, 'file', filed_on=TODAY, reference='А40-1')
    assert detail(client, key)['status'] == 'filed'


def test_court_order_does_not_ask_for_a_copy_and_keeps_paid_duty_after_cancellation(client):
    key, _ = ready(client)
    to_filing(client, key, 'court_order')
    card = detail(client, key)
    assert 'copy_sent' not in card['actions']
    paid = card['duty_amount']
    assert paid
    act(client, key, 'file', filed_on=TODAY, reference='Мой арбитр 1')
    act(client, key, 'order_issued', case_number='А40-2/2026', act_on=TODAY)
    act(client, key, 'order_cancelled', act_on=TODAY)
    current = values(client, key)
    assert current['order_duty'] == recovery.money(paid)
    assert detail(client, key)['details']['order_duty_reference'] == 'ПП-1'


def test_decision_date_survives_entry_into_force(client):
    key, _ = ready(client, amount=90_000_000)
    to_filing(client, key, 'statement_of_claim')
    act(client, key, 'copy_sent', sent_on=TODAY, reference='80091234567890')
    act(client, key, 'file', filed_on=TODAY, reference='А40-3')
    act(client, key, 'accepted', case_number='А40-3/2026')
    decision = str(business_today() - timedelta(days=40))
    act(client, key, 'decision_won', act_on=decision)
    act(client, key, 'in_force', act_on=TODAY)
    assert values(client, key)['decision_on'] == recovery.day(decision)


def test_one_off_supply_without_contract_still_produces_documents(client):
    register(client)
    item = invoice(client)
    key = item['counterparty_id']
    assert client.put('/api/recovery/organization', json=ORGANIZATION).status_code == 200
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(contract='')).status_code == 200
    contract = values(client, key)['contract']
    assert contract.startswith('в упрощённой форме: счёт № СЧ-24') and '434' in contract


def test_payment_after_filing_asks_to_withdraw_or_reduce(client):
    key, item = ready(client)
    to_filing(client, key, 'court_order')
    act(client, key, 'file', filed_on=TODAY, reference='Мой арбитр 2')
    paid = client.post(f"/api/invoices/{item['id']}/payments", json={'amount': item['balance'], 'paid_on': TODAY, 'reference': 'bank'})
    assert paid.status_code == 200, paid.text
    card = detail(client, key)
    assert card['status'] == 'paid' and 'отказ от иска' in card['next_step']['reason']


def test_enforcement_uses_the_unpaid_part_of_the_award(client):
    key, item = ready(client)
    to_filing(client, key, 'court_order')
    card = detail(client, key)
    duty, claim = card['duty_amount'], values(client, key)
    act(client, key, 'file', filed_on=TODAY, reference='Мой арбитр 3')
    act(client, key, 'order_issued', case_number='А40-9/2026', act_on=TODAY)
    current = values(client, key)
    award = detail(client, key)['details']['award_total']
    assert award >= item['balance'] + duty
    assert current['enforcement_amount'] == recovery.money(award)
    # The invoices are paid, but interest and duty from the order are still owed.
    paid = client.post(f"/api/invoices/{item['id']}/payments", json={'amount': item['balance'], 'paid_on': TODAY, 'reference': 'bank'})
    assert paid.status_code == 200, paid.text
    card = detail(client, key)
    assert card['status'] == 'order_issued'
    assert values(client, key)['enforcement_amount'] == recovery.money(award - item['balance'])
    assert claim is not None
