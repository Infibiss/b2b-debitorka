"""The claim counts the contract penalty when the card names one, and partial payments from the day they arrived."""
from datetime import timedelta

import pytest

from server import legal
from server.business_time import business_today
from server.finance import money
from server.legal import calculate_debt
from tests.test_recovery import DETAILS, client, ready  # noqa: F401

TEXT = '{{interest_text}}|{{law_articles}}|{{calculation}}|{{claim_total}}'


@pytest.fixture(autouse=True)
def rates_through_today(monkeypatch):
    """The bundled key-rate history ends before today; the last rate is taken as still in force."""
    monkeypatch.setitem(legal.RATE_CACHE, 'verified_through', str(business_today()))


def preview(client, key):
    response = client.post('/api/recovery/templates/preview', json=dict(debtor_id=key, body=TEXT))
    assert response.status_code == 200, response.text
    return response.json()['body'].split('|')


def pay(client, item, amount, days_ago):
    response = client.post(f"/api/invoices/{item['id']}/payments", json=dict(amount=amount, paid_on=str(business_today() - timedelta(days=days_ago)), reference=f'p-{days_ago}'))
    assert response.status_code in (200, 201), response.text


def test_partial_payment_lowers_the_interest_base_only_from_the_next_day(client):
    key, item = ready(client)
    pay(client, item, 20_000_000, days_ago=4)
    paragraph, articles, calculation, total = preview(client, key)
    today, due = business_today(), business_today() - timedelta(days=10)
    expected = calculate_debt(principal=50_000_000, due_on=due, through_on=today, sanction='art395',
                              reductions=[dict(signed_reduction=20_000_000, effective_on=today - timedelta(days=4))])['interest_amount']
    flat = calculate_debt(principal=30_000_000, due_on=due, through_on=today, sanction='art395')['interest_amount']
    assert expected > flat
    assert articles == '309, 310, 395' and 'Проценты по статье 395 ГК РФ' in paragraph and 'частичные оплаты с даты их поступления' in paragraph
    assert money(expected) in paragraph and money(expected) in calculation
    assert f'частичные оплаты: {money(20_000_000)} руб. {(today - timedelta(days=4)).strftime("%d.%m.%Y")}' in calculation
    assert total == money(30_000_000 + expected)


def test_contract_penalty_replaces_interest_and_respects_the_cap(client):
    key, _ = ready(client)
    patch = client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(penalty_percent='0,1', penalty_clause='п. 6.2 договора'))
    assert patch.status_code == 200, patch.text
    paragraph, articles, calculation, total = preview(client, key)
    days = 10  # the due day itself is not overdue; the penalty runs from the next day through today
    penalty = 50_000_000 * days // 1000
    assert articles == '309, 310, 330'
    assert paragraph.startswith('Неустойка по п. 6.2 договора (0,1 % от суммы долга за каждый день просрочки)')
    assert money(penalty) in paragraph and 'неустойка по договору ' + money(penalty) in calculation
    assert 'статье 395' not in paragraph and total == money(50_000_000 + penalty)
    # A cap of 0.5 % of the invoice stops the penalty below what ten days would give.
    client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(penalty_percent='0.1', penalty_clause='п. 6.2 договора', penalty_cap_percent='0,5'))
    paragraph, *_ = preview(client, key)
    assert 'но не более 0,5 % от суммы счёта' in paragraph and money(250_000) in paragraph


def test_penalty_needs_its_clause_and_a_sane_rate(client):
    key, _ = ready(client)
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(penalty_percent='0,1')).status_code == 422
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(penalty_percent='abc', penalty_clause='п. 1')).status_code == 422
    # A zero rate means no penalty: the claim stays on Art. 395 interest.
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(penalty_percent='0')).status_code == 200
    assert preview(client, key)[1] == '309, 310, 395'
