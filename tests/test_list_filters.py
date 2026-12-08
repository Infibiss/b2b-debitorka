"""Home charts lead to the filtered debtor list; the list knows how long the limitation period has left."""
from tests.test_recovery import client, detail, invoice, ready  # noqa: F401

TILES = [dict(id='stages', title='Этапы', chart='bars', measure='debt', group='stage'),
         dict(id='statuses', title='Статусы', chart='bars', measure='count', group='status'),
         dict(id='aging', title='Сроки', chart='columns', measure='debt', group='aging'),
         dict(id='people', title='Ответственные', chart='bars', measure='count', group='assignee'),
         dict(id='companies', title='Компании', chart='bars', measure='count', group='organization')]


def tile_rows(client):
    board = client.post('/api/recovery/dashboards', json=dict(name='Проверка', tiles=TILES))
    assert board.status_code == 201, board.text
    items = client.get(f"/api/recovery/dashboards/{board.json()['id']}/data").json()['items']
    return {row['id']: row['rows'] for row in items}


def test_chart_rows_link_to_the_matching_filtered_list(client):
    key, _ = ready(client)
    rows = tile_rows(client)
    stages = {row['label']: row['link'] for row in rows['stages']}
    assert stages['Досудебная работа'] == 'debtors:pretrial' and stages['Суд'] == 'debtors:court'
    status = rows['statuses'][0]
    assert status['link'] == f"debtors:pretrial|status={detail(client, key)['status']}"
    aging = {row['label']: row['link'] for row in rows['aging']}
    assert aging['Срок не наступил'] == 'debtors:all|days=:0'
    assert aging['31–60 дней'] == 'debtors:all|days=31:60' and aging['Больше 180 дней'] == 'debtors:all|days=181:'
    assert rows['people'][0]['link'] == 'debtors:all|assignee=none'
    # Another organization is not a filter of this list, so the row has no link.
    assert all(row['link'] is None for row in rows['companies'])


def test_list_reports_days_left_in_the_limitation_period(client):
    ready(client)
    item = client.get('/api/recovery/debtors').json()['items'][0]
    oldest = item['oldest_due_on']
    assert oldest and isinstance(item['limitation_days_left'], int)
    # Three years from the oldest unpaid due date, counted from today.
    assert 365 * 3 - 60 <= item['limitation_days_left'] <= 365 * 3 + 1
