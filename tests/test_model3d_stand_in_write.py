"""Tests for taking and giving back stand-ins from the Missing parts tab (#1560 slice 2)."""
from contextlib import closing
import re

from brickwork.core import checker, models3d, stand_ins, workbench
from brickwork.core.connect import connect
from tests.app4 import app4, client, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in


def _brick_line(coll, world, *, missing=None):
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def _setup_model(pair, tmp_path, world, monkeypatch):
    with closing(connect(pair)) as db, db:
        add_model(db, world.keep, state='ready', tmp_path=tmp_path)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(world.brick, world.red)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])


def _csrf(client, world, *, line_id=None):
    url = f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}'
    if line_id is not None:
        url += f'&stand_in={line_id}'
    body = client.get(url).get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', body)
    if match:
        return match.group(1)
    with client.session_transaction() as session:
        return session['bw_add_csrf']


def test_take_moves_stock_into_stand_in(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    white_name = coll.db.execute('SELECT name FROM main.color WHERE id=?', (world.white,)).fetchone()[0]
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)

    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 1},
    )
    assert resp.status_code == 302
    assert 'tab=missing' in resp.headers['Location']

    body = client.get(resp.headers['Location']).get_data(as_text=True)
    assert f'1 {white_name} taken as a stand-in' in body
    assert 'Stand-ins · 1' in body
    assert 'Give back 1' in body

    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 1
        assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 2
        subs = db.execute(
            'SELECT item_id, color_id, quantity FROM main.copy_part_substitute WHERE copy_part_id=?',
            (line_id,),
        ).fetchall()
        assert [tuple(r) for r in subs] == [(world.brick, world.white, 1)]


def test_stale_take_gives_frame_message_and_changes_nothing(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)

    coll.sql('UPDATE main.stock SET quantity=0 WHERE id=?', (white_stock,))
    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 1},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert 'That part is no longer in loose stock. Nothing was moved.' in resp.get_data(as_text=True)
    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0

    coll.sql('UPDATE main.stock SET quantity=2 WHERE id=?', (white_stock,))
    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 5},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert 'That part is no longer in loose stock. Nothing was moved.' in resp.get_data(as_text=True)
    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_give_back_restores_stock_and_removes_stand_in(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    white_name = coll.db.execute('SELECT name FROM main.color WHERE id=?', (world.white,)).fetchone()[0]
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)

    client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 1},
        follow_redirects=True,
    )
    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/give-back',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'item': world.brick, 'color': world.white, 'amount': 1},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert f'1 {white_name} is back in loose stock, without a storage place' in resp.get_data(as_text=True)
    with closing(connect(pair)) as db:
        loose = db.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
            "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL",
            (world.brick, world.white),
        ).fetchone()[0]
        assert loose == 2
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_undo_reverses_a_take(coll, world):
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    event_id = workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    workbench.undo(coll.db, event_id)
    assert coll.db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
    assert line_id not in stand_ins.for_copy(coll.db, world.copy_a)


def test_post_without_csrf_is_refused(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 1},
    )
    assert resp.status_code == 400
    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_post_when_logged_out_is_refused(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    resp = app4.test_client().post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': 'any', 'copy': world.copy_a, 'part': line_id, 'stock': white_stock, 'amount': 1},
    )
    assert resp.status_code in (302, 401, 403)
    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_copy_part_of_another_copy_is_refused(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)
    resp = client.post(
        f'/collection/item/{world.keep}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_b, 'part': line_id, 'stock': white_stock, 'amount': 1},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert 'That part is no longer in loose stock. Nothing was moved.' in resp.get_data(as_text=True)
    with closing(connect(pair)) as db:
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_offer_lists_alternatives_when_opened(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)

    plain = client.get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}').get_data(as_text=True)
    assert 'Use a stand-in' in plain
    assert 'Alternatives in loose stock' not in plain

    opened = client.get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}').get_data(as_text=True)
    assert 'Alternatives in loose stock' in opened
    assert 'Take 1' in opened
    assert '2 in loose stock' in opened


def test_offer_note_when_every_gap_has_a_stand_in(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=1)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.commit()
    client = logged_in(app4)

    body = client.get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}').get_data(as_text=True)
    assert 'Give one back to try another. The copy stays incomplete until the exact parts are there.' in body
    assert 'Take 1' not in body


def test_a_copy_of_another_set_is_refused(app4, pair, coll, world, tmp_path, monkeypatch):
    """The copy must be a copy of the set the address names (review of #1560)."""
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)
    other_item = world.keep + 1000
    resp = client.post(
        f'/collection/item/{other_item}/3d/stand-in/take',
        data={'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': stock, 'amount': 1},
    )
    assert resp.status_code == 404
    with closing(connect(pair)) as db:
        assert db.execute('SELECT count(*) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == 0


def test_zero_and_oversize_numbers_are_refused_not_a_500(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)
    base = {'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': stock, 'amount': 1}
    for change in ({'amount': 0}, {'amount': 10 ** 25}, {'part': 10 ** 25}):
        resp = client.post(f'/collection/item/{world.keep}/3d/stand-in/take', data={**base, **change})
        assert resp.status_code == 400
    back = {'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'item': world.brick, 'color': world.white, 'amount': 1}
    for change in ({'color': 10 ** 25}, {'item': 10 ** 25}, {'amount': 0}):
        resp = client.post(f'/collection/item/{world.keep}/3d/stand-in/give-back', data={**back, **change})
        assert resp.status_code == 400


def test_a_stand_in_no_longer_needed_has_a_give_back_control(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(coll.db, world.copy_a, line_id, stock, 1)
    coll.db.execute('UPDATE main.copy_part SET missing=0 WHERE id=?', (line_id,))                   # a surplus left as it was before #1649 (save_missing gives it back)
    coll.db.commit()
    body = logged_in(app4).get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}').get_data(as_text=True)
    assert 'Stand-ins no longer needed' in body
    assert 'Give back 1' in body


def test_huge_digit_strings_are_refused_not_a_500(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    client = logged_in(app4)
    token = _csrf(client, world, line_id=line_id)
    base = {'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'stock': stock, 'amount': 1}
    for change in ({'amount': '9' * 5000}, {'part': '9' * 5000}):
        resp = client.post(f'/collection/item/{world.keep}/3d/stand-in/take', data={**base, **change})
        assert resp.status_code == 400
    back = {'csrf_token': token, 'copy': world.copy_a, 'part': line_id, 'item': world.brick, 'color': world.white, 'amount': 1}
    resp = client.post(f'/collection/item/{world.keep}/3d/stand-in/give-back', data={**back, 'item': '9' * 5000})
    assert resp.status_code == 400
