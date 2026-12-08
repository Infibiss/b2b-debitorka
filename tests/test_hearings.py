"""The next court hearing: set on a case in court, shown among deadlines, reminded once a day by mail."""
from datetime import timedelta

from server.business_time import business_today
from server.recovery_hearings import run_hearing_reminders
from tests.test_recovery import client, detail, ready, to_court  # noqa: F401


def hearing(client, key, **data):
    return client.post(f'/api/recovery/debtors/{key}/hearing', json=data)


def test_hearing_is_a_deadline_and_is_reminded_once(client):
    key, _ = ready(client)
    assert hearing(client, key, on=str(business_today() + timedelta(days=1))).status_code == 409  # still before court
    to_court(client, key)
    assert hearing(client, key, on=str(business_today() - timedelta(days=1))).status_code == 422
    assert hearing(client, key, on=str(business_today()), time='25:00').status_code == 422
    tomorrow = business_today() + timedelta(days=1)
    saved = hearing(client, key, on=str(tomorrow), time='10:30', place='зал 5')
    assert saved.status_code == 200, saved.text
    item = next(row for row in detail(client, key)['deadlines'] if row['key'] == 'hearing')
    assert item['label'] == 'Судебное заседание в 10:30' and item['on'] == str(tomorrow) and item['days_left'] == 1
    assert any(row['key'] == 'hearing' for row in client.get('/api/recovery/dashboard').json()['deadlines'])

    mails = []
    config = client.app.state.config
    assert run_hearing_reminders(config, send=lambda *mail: mails.append(mail)) == 1
    assert run_hearing_reminders(config, send=lambda *mail: mails.append(mail)) == 0, 'one reminder a day'
    email, subject, body = mails[0]
    assert 'заседание завтра' in subject and 'ООО Север' in subject
    assert tomorrow.strftime('%d.%m.%Y') + ' в 10:30, зал 5' in body

    assert hearing(client, key).status_code == 200
    assert not any(row['key'] == 'hearing' for row in detail(client, key)['deadlines'])
