"""URRobot stage 4: money under the writ, a writ already in hand, enforcement deadlines
from the court act's entry into force, honest writ statuses and recipients in documents."""
import json
from datetime import date, timedelta

from server import recovery
from server import recovery_rules as rules
from server.business_time import business_today
from server.database import database
from tests.test_api import client, invoice, register  # noqa: F401  (fixture)
from tests.test_recovery import ORGANIZATION, DETAILS, act, detail, ready, to_court

TODAY = business_today()


def values(client, key):
    with database(client.app.state.config) as c:
        tenant = c.execute('SELECT tenant_id FROM users').fetchone()['tenant_id']
        view, _ = recovery.load_view(c, tenant, key)
    return recovery.document_values(view, ORGANIZATION)[0]


def with_details(client, key, **changes):
    """Write stored case facts directly, as time passing would."""
    with database(client.app.state.config, write=True) as c:
        tenant = c.execute('SELECT tenant_id FROM users').fetchone()['tenant_id']
        view, _ = recovery.load_view(c, tenant, key)
        details = json.loads(view['_state'].get('details_json') or '{}') | changes
        recovery.upsert_state(c, tenant, key, view['_state']['status'], dict(details_json=json.dumps(details, ensure_ascii=False)), case_id=view['case_id'])


def order_in_enforcement(client):
    key, item = ready(client)
    to_court(client, key)
    act(client, key, 'set_route', route=rules.COURT_ORDER)
    act(client, key, 'duty_paid', reference='ПП-1')
    act(client, key, 'send_to_lawyer')
    act(client, key, 'lawyer_approve')
    act(client, key, 'file', filed_on=str(TODAY), reference='Мой арбитр 1')
    act(client, key, 'order_issued', case_number='А65-1/2026', act_on=str(TODAY))
    act(client, key, 'to_enforcement')
    return key, item


def pay(client, key, amount, reference, status=201, **extra):
    response = client.post(f'/api/recovery/debtors/{key}/writ-payments', json=dict(amount=amount, paid_on=str(TODAY), source='fssp', reference=reference, **extra))
    assert response.status_code == status, response.text
    return response.json()


def test_writ_payment_pays_interest_and_duty_and_closes_the_case(client):
    key, item = order_in_enforcement(client)
    act(client, key, 'send_fssp', reference='ОСП 1')
    award = detail(client, key)['award']
    assert award['total'] > item['balance'] and award['recovered'] == 0 and award['left'] == award['total']
    # Part of it first: only the invoice is paid.
    pay(client, key, 20_000_000, 'ПП 101')
    card = detail(client, key)
    assert card['balance'] == item['balance'] - 20_000_000 and card['award']['recovered'] == 20_000_000 and card['status'] == 'sent_fssp'
    # More than is left of the award is refused: no payment is fabricated.
    pay(client, key, award['total'], 'ПП 102', status=422)
    rest = award['total'] - 20_000_000
    row = pay(client, key, rest, 'ПП 102')
    assert row['invoice_amount'] == item['balance'] - 20_000_000 and row['award_amount'] == award['total'] - item['balance']
    card = detail(client, key)
    assert card['status'] == 'paid' and card['balance'] == 0
    assert card['award'] == dict(total=award['total'], recovered=award['total'], left=0, extra_paid=award['total'] - item['balance'])
    assert sorted(row['reference'] for row in card['writ_payments']) == ['ПП 101', 'ПП 102']
    # The same receipt sent twice is recorded once.
    assert pay(client, key, rest, 'ПП 102', status=201)['id'] == row['id']
    # The invoice ledger holds only the invoice part.
    ledger = client.get(f"/api/finance/invoices/{item['id']}/ledger").json()
    assert sum(p['amount'] for p in ledger['payments']) == item['balance']


def test_writ_payment_needs_an_award(client):
    key, _ = ready(client)
    pay(client, key, 100, 'ПП 1', status=409)


def test_bailiff_payment_from_the_statement_and_its_reversal(client):
    key, item = order_in_enforcement(client)
    act(client, key, 'send_fssp', reference='ОСП 1')
    award = detail(client, key)['award']['total']
    bank = client.post('/api/finance/bank-payments', json=dict(external_id='st-1', amount=award - 50_000, paid_on=str(TODAY), payer_inn='7705401340',
                                                               payer_name='УФК по г. Москве (ОСП)', reference='п/п 77', evidence='Выписка за день', confirmed=True))
    assert bank.status_code == 201, bank.text
    bank_id = bank.json()['id']
    # The ordinary allocation refuses another payer's INN; the writ receipt accepts the bailiffs' deposit account.
    refused = client.post(f'/api/finance/bank-payments/{bank_id}/allocate', json=dict(invoice_id=item['id'], amount=1000, idempotency_key='x'))
    assert refused.status_code == 409
    opened = client.get('/api/recovery/bank-payments/open').json()['items']
    assert [row['id'] for row in opened] == [bank_id]
    row = pay(client, key, award - 100_000, 'ОСП п/п 77', bank_payment_id=bank_id)
    assert row['paid_on'] == str(TODAY) and row['bank_payment_id'] == bank_id
    statement = client.get('/api/finance/bank-payments').json()['items'][0]
    assert statement['allocated_amount'] == award - 100_000 and statement['available_amount'] == 50_000
    assert detail(client, key)['award']['left'] == 100_000
    # The statement row cannot be spent twice.
    pay(client, key, 60_000, 'ОСП п/п 77-2', status=422, bank_payment_id=bank_id)
    # A receipt entered by mistake is undone by the manager: invoices, award and the statement link.
    reversed_ = client.post(f"/api/recovery/writ-payments/{row['id']}/reverse", json=dict(reason='Ошиблись делом'))
    assert reversed_.status_code == 200, reversed_.text
    card = detail(client, key)
    assert card['status'] == 'sent_fssp' and card['balance'] == item['balance'] and card['award']['recovered'] == 0
    assert client.get('/api/finance/bank-payments').json()['items'][0]['allocated_amount'] == 0
    assert client.post(f"/api/recovery/writ-payments/{row['id']}/reverse", json=dict(reason='ещё раз')).status_code == 409


def test_saving_debtor_details_keeps_the_award(client):
    key, _ = order_in_enforcement(client)
    award = detail(client, key)['award']['total']
    response = client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(bank_name='ПАО Банк', bank_bik='044525225', fssp_office='Вахитовское РОСП'))
    assert response.status_code == 200, response.text
    card = detail(client, key)
    assert card['award']['total'] == award and card['details']['award_total'] == award
    assert card['details']['bank_bik'] == '044525225'
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(bank_bik='12')).status_code == 422


def test_writ_in_hand_starts_enforcement_without_claim_or_duty(client):
    key, item = ready(client)
    in_force = TODAY - timedelta(days=400)
    writ_on = TODAY - timedelta(days=300)
    act(client, key, 'writ_in_hand', reference='ФС № 012345678', writ_on=str(writ_on), case_number='А65-77/2025', act_on=str(in_force),
        award_amount=item['balance'] + 300_000, court_name='Арбитражный суд Республики Татарстан')
    card = detail(client, key)
    assert card['status'] == 'writ_received' and card['stage'] == 'enforcement'
    assert card['writ_number'] == 'ФС № 012345678' and card['case_number'] == 'А65-77/2025'
    assert card['award']['total'] == item['balance'] + 300_000
    assert not any(row['action'] in ('prepare_claim', 'duty_paid') for row in card['log'])
    # The writ term runs from the entry into force, not from the writ date.
    writ = next(row for row in card['deadlines'] if row['key'] == 'writ')
    assert writ['on'] == str(rules.add_years(in_force, 3))
    assert not any(row['key'] == 'limitation' for row in card['deadlines'])  # the writ term replaces limitation
    assert values(client, key)['enforcement_amount'] == recovery.money(item['balance'] + 300_000)


def test_writ_in_hand_refuses_future_dates_and_closed_cases(client):
    key, item = ready(client)
    future = str(TODAY + timedelta(days=5))
    act(client, key, 'writ_in_hand', 422, reference='ФС 1', writ_on=future, case_number='А1', act_on=str(TODAY), award_amount=100)
    act(client, key, 'writ_in_hand', 422, reference='ФС 1', writ_on=str(TODAY), case_number='А1', act_on=str(TODAY))


def test_bank_holds_the_original_until_recalled(client):
    key, _ = order_in_enforcement(client)
    act(client, key, 'send_bank', reference='Банк 1')
    card = detail(client, key)
    assert 'send_fssp' not in card['actions'] and 'recall_bank' in card['actions']
    # While the writ is presented, its term is interrupted.
    assert not any(row['key'] == 'writ' for row in card['deadlines'])
    act(client, key, 'send_fssp', 409, reference='ОСП')
    returned = TODAY - timedelta(days=3)
    act(client, key, 'recall_bank', act_on=str(returned))
    card = detail(client, key)
    assert card['status'] == 'writ_recalled' and card['next_step']['action'] == 'send_fssp'
    writ = next(row for row in card['deadlines'] if row['key'] == 'writ')
    assert writ['on'] == str(rules.add_years(returned, 3))
    act(client, key, 'send_fssp', reference='Вахитовское РОСП')
    act(client, key, 'ip_opened', reference='12345/26/16001-ИП', act_on=str(TODAY))
    card = detail(client, key)
    assert card['status'] == 'ip_opened' and card['details']['ip_number'] == '12345/26/16001-ИП'
    act(client, key, 'ip_ended', act_on=str(TODAY), note='п. 4 ч. 1 ст. 46: нет имущества')
    card = detail(client, key)
    assert card['status'] == 'ip_ended' and {'send_bank', 'send_fssp'} <= set(card['actions'])
    repeat = next(row for row in card['deadlines'] if row['key'] == 'repeat_fssp')
    assert repeat['on'] == str(rules.add_months(TODAY, 6))


def test_bank_can_return_the_writ(client):
    key, _ = order_in_enforcement(client)
    act(client, key, 'send_bank', reference='Банк 1')
    act(client, key, 'bank_returned', act_on=str(TODAY), note='Счёт закрыт')
    card = detail(client, key)
    assert card['status'] == 'bank_returned' and card['details']['writ_return_reason'] == 'Счёт закрыт'
    assert any(step['state'] == 'attention' for step in card['steps'])


def test_reminders_offer_a_ready_document(client):
    key, _ = order_in_enforcement(client)
    act(client, key, 'send_fssp', reference='ОСП 1')
    assert detail(client, key)['next_step']['action'] == 'ip_opened'
    with_details(client, key, presented_on=str(TODAY - timedelta(days=11)))
    step = detail(client, key)['next_step']
    assert step['document'] == 'fssp_status' and 'запрос о ходе' in step['reason']
    act(client, key, 'ip_opened', reference='1/26/1-ИП', act_on=str(TODAY))
    with_details(client, key, presented_on=str(TODAY - timedelta(days=61)))
    step = detail(client, key)['next_step']
    assert step['document'] == 'fssp_arrest'
    # Money under the writ restarts the two-month count.
    pay(client, key, 10_000, 'ПП 1')
    assert detail(client, key)['next_step'].get('document') is None
    # The dashboard shows the follow-up dates.
    with_details(client, key, last_writ_payment_on=str(TODAY - timedelta(days=50)))
    deadlines = client.get('/api/recovery/dashboard').json()['deadlines']
    assert any(row['key'] == 'no_money' for row in deadlines)


def test_bank_without_money_suggests_recall(client):
    key, _ = order_in_enforcement(client)
    act(client, key, 'send_bank', reference='Банк 1')
    with_details(client, key, presented_on=str(TODAY - timedelta(days=61)))
    step = detail(client, key)['next_step']
    assert step['document'] == 'bank_recall'
    created = client.post(f'/api/recovery/debtors/{key}/documents', json=dict(kind='bank_recall'))
    assert created.status_code == 422  # bank name is not filled in yet
    assert client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(bank_name='ПАО Банк')).status_code == 200
    assert client.post(f'/api/recovery/debtors/{key}/documents', json=dict(kind='bank_recall')).status_code == 201


def test_recipients_reach_the_documents(client):
    key, _ = order_in_enforcement(client)
    plain = values(client, key)
    assert plain['fssp.recipient'] == 'В отделение судебных приставов по адресу Должника'
    assert plain['fns.recipient'] == 'В Федеральную налоговую службу' and plain['ip_reference'] == ''
    response = client.patch(f'/api/recovery/debtors/{key}', json=DETAILS | dict(
        bank_name='ПАО Сбербанк', bank_bik='044525225', bank_address='Москва, ул. Вавилова, 19', bank_account='40702810900000000001',
        fssp_office='Вахитовское РОСП г. Казани', fssp_address='Казань, ул. Татарстан, 7', bailiff='Иванова А. А.',
        fns_office='Межрайонную ИФНС России № 18 по Республике Татарстан'))
    assert response.status_code == 200, response.text
    act(client, key, 'send_fssp', reference='ОСП 1')
    act(client, key, 'ip_opened', reference='12345/26/16001-ИП', act_on=str(TODAY))
    filled = values(client, key)
    assert filled['fssp.recipient'] == 'В Вахитовское РОСП г. Казани\nАдрес: Казань, ул. Татарстан, 7'
    assert filled['bank.recipient'] == 'ПАО Сбербанк\nБИК 044525225\nАдрес: Москва, ул. Вавилова, 19'
    assert filled['fns.recipient'].startswith('В Межрайонную ИФНС')
    assert filled['ip_reference'] == f'Исполнительное производство № 12345/26/16001-ИП от {recovery.day(str(TODAY))}, судебный пристав-исполнитель Иванова А. А.'
    for kind in ('fssp_application', 'bank_application', 'fns_request', 'fssp_status', 'bailiff_complaint', 'bank_recall'):
        assert client.post(f'/api/recovery/debtors/{key}/documents', json=dict(kind=kind)).status_code == 201, kind


def test_cancelled_order_drops_its_award(client):
    key, _ = ready(client)
    to_court(client, key)
    act(client, key, 'set_route', route=rules.COURT_ORDER)
    act(client, key, 'duty_paid', reference='ПП-1')
    act(client, key, 'send_to_lawyer')
    act(client, key, 'lawyer_approve')
    act(client, key, 'file', filed_on=str(TODAY), reference='Мой арбитр 1')
    act(client, key, 'order_issued', case_number='А65-1/2026', act_on=str(TODAY))
    assert detail(client, key)['award']
    act(client, key, 'order_cancelled', act_on=str(TODAY))
    assert detail(client, key)['award'] is None


def test_decision_entry_into_force_sets_the_writ_term():
    state = dict(status='writ_received', writ_on='2026-03-01', details_json=json.dumps(dict(in_force_on='2026-01-10')))
    writ = next(row for row in rules.deadlines(state, None, date(2026, 6, 1)) if row['key'] == 'writ')
    assert writ['on'] == '2029-01-10'
    # Without a recorded entry into force the writ date stays the fallback.
    writ = next(row for row in rules.deadlines(dict(state, details_json='{}'), None, date(2026, 6, 1)) if row['key'] == 'writ')
    assert writ['on'] == '2029-03-01'
    assert rules.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
