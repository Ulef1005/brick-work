"""#521 slice B: BrickLink loose stock on the sync page (choose, pick, preview, run, result, undo). Invented data, no network."""

from brickwork.core.sync import bricklink_run
from tests.app4 import app4, client, pair  # noqa: F401
from tests.test_sync_bricklink_page import (  # noqa: F401
    BASE, db_of, import_existing, remote, set_keys, soup, start_run, token,
)
from tests.test_sync_bricklink_stock import _lot


def test_choose_page_stock_direction_default_save_and_validation(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    page = soup(client.get(BASE + '/choose'))
    stock = page.select_one('[data-bl-stock]')
    assert stock is not None
    assert stock.select_one('input[name=stock_dir][value=into]') is not None
    off = stock.select_one('input[name=stock_dir][value=off]')
    assert off is not None and off.has_attr('checked')
    disabled = stock.select('input[name=stock_dir][disabled]')
    assert len(disabled) == 2
    assert 'Both ways' in stock.get_text(' ', strip=True)
    assert 'To BrickLink' in stock.get_text(' ', strip=True)

    csrf = token(client)
    saved = client.post(BASE + '/choose', data={
        'csrf_token': csrf, 'orders_dir': 'into', 'stock_dir': 'into', 'since_on': '', 'since': '',
        'status': 'received_paid', 'region': 'eu', 'start': '0',
    })
    assert saved.status_code == 302 and saved.location.endswith(BASE)
    with db_of(pair) as db:
        assert bricklink_run.choices(db)['stock'] == 'into'

    bad = client.post(BASE + '/choose', data={
        'csrf_token': csrf, 'orders_dir': 'into', 'stock_dir': 'sideways', 'since_on': '', 'since': '',
        'status': 'received_paid', 'region': 'eu',
    })
    assert bad.status_code == 302 and bad.location.endswith(BASE + '/choose')
    assert 'Choose a direction for loose stock' in ' '.join(b.get_text(' ', strip=True) for b in soup(client.get(bad.location)).select('.bk-banner'))


def test_site_page_allows_start_with_stock_but_no_orders(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    with db_of(pair) as db:
        bricklink_run.save_choices(db, dict(orders_dir='off', stock_dir='into', since_on='', since='', status='received_paid', region='eu'))
    button = soup(client.get(BASE)).select_one('form[action$="/start"] button')
    assert button is not None and not button.has_attr('disabled')

    with db_of(pair) as db:
        bricklink_run.save_choices(db, dict(orders_dir='off', stock_dir='off', since_on='', since='', status='received_paid', region='eu'))
    button = soup(client.get(BASE)).select_one('form[action$="/start"] button')
    assert button is not None and button.has_attr('disabled')


def test_stock_only_run_pick_preview_result_and_undo(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    remote.lots = [_lot(1001, quantity=340)]
    csrf = token(client)
    saved = client.post(BASE + '/choose', data={
        'csrf_token': csrf, 'orders_dir': 'off', 'stock_dir': 'into', 'since_on': '', 'since': '',
        'status': 'received_paid', 'region': 'eu', 'start': '0',
    })
    assert saved.status_code == 302 and saved.location.endswith(BASE)
    run_id = start_run(client, csrf)
    assert remote.list_calls == 0

    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    assert not pick.select('input[name=item]')
    lots = pick.select_one('[data-bl-lots]')
    assert lots is not None
    box = lots.select_one('input[name=lot][value="1001"]')
    assert box is not None and box.has_attr('checked')
    assert pick.select_one('[data-sr-count]').get_text(' ', strip=True) == '1 of 1 lot picked'

    picked = client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'lot': '1001'})
    assert picked.status_code == 302 and picked.location.endswith(f'/run/{run_id}/preview')

    preview = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    select = preview.select_one('select[name="lot:1001"]')
    assert select is not None
    selected = select.select_one('option[selected]')
    assert selected is not None and selected['value'] == 'add'
    row = next(r for r in preview.select('[data-sy-row]') if r.select_one('select[name="lot:1001"]'))
    assert row.select_one('.sr-tag').get_text(strip=True) == 'New at BrickLink'
    assert not preview.select('input[name^="order:"]')

    applied = client.post(f'{BASE}/run/{run_id}/run', data={'csrf_token': csrf, 'lot:1001': 'add'})
    assert applied.status_code == 302 and applied.location.endswith(f'/run/{run_id}/result')
    result = soup(client.get(applied.location))
    assert '1 lot of loose stock added: Brick 2 x 4 · Red, 340 pieces.' in result.get_text(' ', strip=True)
    assert 'Finished ' in result.select_one('.sr-headrow p').get_text(' ', strip=True) and '1 of 1 done' in result.select_one('.sr-headrow p').get_text(' ', strip=True)
    remote_box = result.select_one('[data-bl-remote]')
    assert remote_box is not None
    remote_text = remote_box.get_text(' ', strip=True)
    assert 'Nothing was sent. This run only read from BrickLink.' in remote_text
    assert 'Unverified' in remote_text
    call_dt = next(d for d in remote_box.select('dt') if d.get_text(' ', strip=True) == 'Calls this run')
    assert '1 inventory' in call_dt.find_next_sibling('dd').get_text(' ', strip=True)
    undo = result.select_one('form[action$="/undo"]')
    assert undo is not None
    event = undo.select_one('input[name=event]')['value']

    undone = client.post(BASE + '/undo', data={'csrf_token': csrf, 'event': event})
    assert undone.status_code == 302 and undone.location.endswith(BASE)
    with db_of(pair) as db:
        assert db.execute(
            "SELECT count(*) FROM main.stock s JOIN main.synced_from f ON f.stock_id=s.id WHERE f.site='bricklink'"
        ).fetchone()[0] == 0
    site = soup(client.get(BASE))
    assert site.select_one('[data-rb-runs]') and not site.select_one('[data-rb-runs] form[action$="/undo"]')
    assert remote.list_calls == 0


def test_stock_off_pick_has_no_lots_and_result_has_no_remote_notes(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    csrf = token(client)
    run_id = start_run(client, csrf)
    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    assert not pick.select_one('[data-bl-lots]')

    applied = client.post(f'{BASE}/run/{run_id}/run', data={'csrf_token': csrf, 'order:1001': 'pull'})
    assert applied.status_code == 302 and applied.location.endswith(f'/run/{run_id}/result')
    result = soup(client.get(applied.location))
    assert not result.select('[data-bl-remote] .sr-info')
    assert 'Nothing was sent.' in result.get_text(' ', strip=True)


def test_mixed_run_counts_preview_summary_and_undo(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    remote.lots = [_lot(1001, quantity=340)]
    csrf = token(client)
    saved = client.post(BASE + '/choose', data={
        'csrf_token': csrf, 'orders_dir': 'into', 'stock_dir': 'into', 'since_on': '', 'since': '',
        'status': 'received_paid', 'region': 'eu', 'start': '0',
    })
    assert saved.status_code == 302 and saved.location.endswith(BASE)
    import_existing(pair, remote, '1001')
    run_id = start_run(client, csrf)

    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    assert pick.select_one('[data-sr-count]').get_text(' ', strip=True) == '1 of 2 orders and 1 of 1 lot picked'
    picked = client.post(f'{BASE}/run/{run_id}/pick', data={
        'csrf_token': csrf, 'item': ['1002'], 'lot': '1001',
    })
    assert picked.status_code == 302 and picked.location.endswith(f'/run/{run_id}/preview')

    preview = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    assert preview.select_one('input[name="order:1002"]') is not None
    assert preview.select_one('select[name="lot:1001"]') is not None
    assert len(preview.select('[data-sy-row]')) == 2

    with db_of(pair) as db:
        phases_before = [r[0] for r in db.execute('SELECT phase FROM main.order_document ORDER BY id')]
    assert len(phases_before) == 1

    applied = client.post(f'{BASE}/run/{run_id}/run', data={
        'csrf_token': csrf, 'order:1002': 'pull', 'lot:1001': 'add',
    })
    assert applied.status_code == 302 and applied.location.endswith(f'/run/{run_id}/result')
    result = soup(client.get(applied.location))
    assert '1 order pulled into Orders (' in result.get_text(' ', strip=True) and ' · 1 lot of loose stock added: ' in result.get_text(' ', strip=True)
    event = result.select_one('form[action$="/undo"] input[name=event]')['value']

    undone = client.post(BASE + '/undo', data={'csrf_token': csrf, 'event': event})
    assert undone.status_code == 302 and undone.location.endswith(BASE)
    with db_of(pair) as db:
        assert [r[0] for r in db.execute('SELECT phase FROM main.order_document ORDER BY id')] == phases_before + ['undone']
        assert db.execute(
            "SELECT count(*) FROM main.stock s JOIN main.synced_from f ON f.stock_id=s.id WHERE f.site='bricklink'"
        ).fetchone()[0] == 0


def test_differs_lot_is_not_pre_ticked_on_pick(client, remote, pair, monkeypatch):
    from brickwork.core.sync import bricklink_stock
    set_keys(monkeypatch)
    remote.lots = [_lot(1001, quantity=340)]
    with db_of(pair) as db:
        plan = bricklink_stock.plan(db, remote)
        bricklink_stock.apply(db, dict(id='a' * 32, lots=plan['lots'], picked_lots=None), {'lot:1001': 'add'})
    remote.lots = [_lot(1001, quantity=300)]
    csrf = token(client)
    saved = client.post(BASE + '/choose', data={
        'csrf_token': csrf, 'orders_dir': 'off', 'stock_dir': 'into', 'since_on': '', 'since': '',
        'status': 'received_paid', 'region': 'eu', 'start': '0',
    })
    assert saved.status_code == 302 and saved.location.endswith(BASE)
    run_id = start_run(client, csrf)

    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    box = pick.select_one('input[name=lot][value="1001"]')
    assert box is not None and not box.has_attr('checked')
