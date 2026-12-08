"""Several contacts per debtor; one email is for letters; a bounce takes the address off and asks a person."""
from server.database import database
from tests.test_api import register
from tests.test_recovery import client, ready  # noqa: F401
from tests.test_workflow_mailbox import Mailbox, configured


def url(key, tail=''):
    return f'/api/recovery/debtors/{key}/contacts{tail}'


def invoice_emails(client, key):
    with database(client.app.state.config) as c:
        return {row['email'] for row in c.execute('SELECT email FROM invoices WHERE counterparty_id=?', (key,))}


def test_contacts_with_roles_and_one_address_for_letters(client):
    key, item = ready(client)
    listed = client.get(url(key)).json()
    assert listed['mailing_email'] == item['email']
    assert listed['items'] == [dict(id=None, kind='email', value=item['email'], role='Из реестра', name='', actual=True, bounced_at=None, note='', for_letters=True)]

    director = client.post(url(key) + '?for_letters=true', json=dict(kind='email', value='Director@Example.ru', role='Директор', name='Иван Петров'))
    assert director.status_code == 201, director.text
    assert director.json()['mailing_email'] == 'director@example.ru' and invoice_emails(client, key) == {'director@example.ru'}
    # The address from the register stays listed, just not for letters.
    kept = {row['value']: row for row in director.json()['items']}[item['email']]
    assert kept['id'] and kept['actual'] and not kept['for_letters'] and kept['role'] == 'Из реестра'
    phone = client.post(url(key), json=dict(kind='phone', value='8 (912) 345-67-89', role='Бухгалтерия'))
    assert [row['value'] for row in phone.json()['items'] if row['kind'] == 'phone'] == ['+79123456789']
    assert client.post(url(key), json=dict(kind='phone', value='+7 912 345 67 89')).status_code == 409
    assert client.post(url(key), json=dict(kind='email', value='not-an-email')).status_code == 422

    rows = {row['value']: row for row in client.get(url(key)).json()['items']}
    contact = rows['director@example.ru']
    assert client.delete(url(key, '/' + contact['id'])).status_code == 409, 'the address for letters is not deleted silently'
    # Marked «не актуален»: letters stop, the case asks for an address.
    off = client.put(url(key, '/' + contact['id']), json=dict(kind='email', value=contact['value'], role='Директор', actual=False))
    assert off.json()['mailing_email'] == '' and invoice_emails(client, key) == {''}
    assert client.post(url(key, '/' + contact['id'] + '/for-letters')).status_code == 409

    client.post('/api/auth/logout')
    register(client, 'other@example.ru')
    assert client.get(url(key)).status_code == 404
    assert client.post(url(key), json=dict(kind='phone', value='+79123456789')).status_code == 404


def report(recipient, message_id):
    return f'''From: MAILER-DAEMON@mx.example.ru
To: finance@example.ru
Subject: Undelivered Mail Returned to Sender
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="B"

--B
Content-Type: text/plain

The mail could not be delivered.
--B
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.example.ru

Final-Recipient: rfc822; {recipient}
Action: failed
Status: 5.1.1

--B
Content-Type: text/rfc822-headers

Message-ID: {message_id}
Subject: reminder

--B--
'''.replace('\n', '\r\n').encode()


def test_bounce_of_our_letter_takes_the_address_off_and_opens_a_task(client, monkeypatch):
    from server import workflow_mailbox
    inv, case, tenant, message_id = configured(client, monkeypatch)
    box = Mailbox({b'1': report(inv['email'], '<forged@example.ru>'), b'2': report('someone@else.ru', message_id), b'3': report(inv['email'], message_id)})
    monkeypatch.setattr(workflow_mailbox, 'open_mailbox', lambda: box)
    result = workflow_mailbox.poll_once(client.app.state.config)
    assert result['processed'] == 1 and result['issues'] == 2 and box.seen == [b'3']
    with database(client.app.state.config) as c:
        reasons = [row['reason'] for row in c.execute('SELECT reason FROM workflow_mailbox_receipts ORDER BY mail_uid')]
        contact = c.execute("SELECT * FROM recovery_contacts WHERE value=?", (inv['email'],)).fetchone()
        task = c.execute("SELECT * FROM workflow_exceptions WHERE kind='contact_bounced'").fetchone()
        email = c.execute('SELECT email FROM invoices WHERE id=?', (inv['id'],)).fetchone()['email']
    assert reasons == ['bounce_not_correlated', 'bounce_not_correlated', 'bounce']
    assert contact['actual'] == 0 and contact['bounced_at'] and email == ''
    assert task and inv['email'] in task['detail'] and task['status'] == 'open'
