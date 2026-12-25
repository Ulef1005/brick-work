"""Tests for the copy share card payload (#1260 slice 1, #1475)."""
from contextlib import closing
import json
import sqlite3

from flask import Flask
import pytest

from brickwork import api2
from brickwork.api2.serializers import clean
from brickwork.app import setup_app
from brickwork.core import build_scout, secrets, share_card
from brickwork.web.views import web_page
from tests.app4 import STAMP, app4, client, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import ROOT, apps  # noqa: F401


@pytest.fixture
def api2_client(coll, monkeypatch):
    monkeypatch.setattr(api2.transport, 'authorize', lambda **_kw: None)
    monkeypatch.setattr(api2.transport, 'audited', lambda: None)
    monkeypatch.setattr(api2.transport, 'database', lambda _health: coll.db)
    monkeypatch.setattr(api2.transport, 'close_database', lambda *_a: None)
    app = Flask(__name__)
    app.register_blueprint(web_page)
    api2.register(app)
    return app.test_client()


def _writable(pair):
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.execute('ATTACH ? AS catalogue', (str(pair.parent / 'catalogue.db'),))
    return db


def _columns(db, schema, table):
    return [row[1] for row in db.execute(f'PRAGMA {schema}.table_xinfo("{table}")').fetchall() if row[6] == 0]


def _clone_catalogue_row(db, table, template_id, overrides):
    cols = _columns(db, 'catalogue', table)
    row = db.execute(f'SELECT {", ".join(cols)} FROM catalogue.{table} WHERE id=?', (template_id,)).fetchone()
    data = dict(zip(cols, row))
    data.update(overrides)
    placeholders = ', '.join('?' for _ in cols)
    db.execute(f'INSERT INTO catalogue.{table}({", ".join(cols)}) VALUES({placeholders})', tuple(data[c] for c in cols))
    return data['id']


def _ensure_part(db, template_id, born_key):
    row = db.execute(
        "SELECT id FROM catalogue.item WHERE kind='part' AND born_provider='rebrickable' AND born_namespace='parts' AND born_key=?",
        (born_key,),
    ).fetchone()
    if row is not None:
        return row[0]
    next_id = (db.execute('SELECT max(id) FROM catalogue.item').fetchone()[0] or 0) + 1
    return _clone_catalogue_row(db, 'item', template_id, {'id': next_id, 'born_key': born_key, 'name': f'Syn {born_key}'})


def _setup_set_parts(coll, pair, set_key, specs):
    set_id = coll.item('sets', set_key)
    inv_id = coll.db.execute(
        'SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL',
        (set_id,),
    ).fetchone()[0]
    template_id = coll.item('parts', '3001')
    c4 = coll.colour('4')
    with closing(_writable(pair)) as cat:
        lines = [(_ensure_part(cat, template_id, key), c4, 0, qty) for key, qty in specs]
        cat.execute('DELETE FROM catalogue.inventory_part WHERE inventory_id=?', (inv_id,))
        cat.executemany(
            'INSERT INTO catalogue.inventory_part(inventory_id, item_id, color_id, is_spare, quantity) VALUES(?, ?, ?, ?, ?)',
            [(inv_id, *line) for line in lines],
        )


def test_missing_parts_sorted_most_missing_first(coll, pair, app4):
    _setup_set_parts(coll, pair, '1000-2', [('3001', 3), ('3023', 2), ('sc-part-3', 2)])
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', missing=1)
    coll.mark(copy_id, '3023', '4', missing=2)
    coll.mark(copy_id, 'sc-part-3', '4', missing=1)

    with app4.test_request_context():
        card = share_card.for_copy(coll.db, copy_id)

    assert card['line'] == '0 of 7 parts · 3 to check · 4 missing'
    assert len(card['lines']) == 3
    assert card['lines'][0]['number'] == '3023'
    assert [entry['missing'] for entry in card['lines']] == [2, 1, 1]
    assert card['more'] == 0
    assert card['app'] == 'Brick Work'
    assert card['number'] == '1000-2'                                   # the set's number, never its label text


def test_more_counts_lines_beyond_twelve(coll, pair, app4):
    _setup_set_parts(coll, pair, '1000-2', [(f'sc-p-{i:02d}', 1) for i in range(15)])
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    for i in range(15):
        coll.mark(copy_id, f'sc-p-{i:02d}', '4', missing=1)

    with app4.test_request_context():
        card = share_card.for_copy(coll.db, copy_id)

    assert len(card['lines']) == 12
    assert card['more'] == 3


def test_damaged_parts_in_lines_and_count_text(coll, app4):
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', damaged=2)

    with app4.test_request_context():
        card = share_card.for_copy(coll.db, copy_id)

    assert ' · 2 damaged' in card['line']
    assert len(card['lines']) == 1
    assert card['lines'][0]['damaged'] == 2
    assert card['lines'][0]['missing'] == 0


def test_complete_and_never_checked_copies(coll, app4):
    complete_id = coll.add_copy('1000-2', condition='used', completeness='complete')
    unchecked_id = coll.add_copy('1000-2', condition='used')

    with app4.test_request_context():
        complete = share_card.for_copy(coll.db, complete_id)
        unchecked = share_card.for_copy(coll.db, unchecked_id)

    assert complete['line'] == '3 of 3 parts · complete'
    assert complete['lines'] == []
    assert complete['more'] == 0
    assert unchecked['line'] == '3 parts'
    assert unchecked['lines'] == []


def test_privacy_omits_personal_fields_and_keeps_set_name_only_as_title(coll, app4, tmp_path):
    set_id = coll.item('sets', '1000-2')
    coll.project(set_id)
    add_model(coll.db, set_id, state='ready', tmp_path=tmp_path)
    coll.db.commit()

    storage_id = coll.storage('Secret Attic Shelf', type='Shelf')
    place_id = coll.place('Secret Market Stall', kind='Shop')
    tag_id = coll.flag('Secret Tag', 'tag')
    coll.setting('collection_name', 'Secret Collection Name')

    copy_id = coll.add_copy(
        '1000-2',
        condition='used',
        completeness='incomplete',
        storage=storage_id,
        place=place_id,
        price='987.65',
        currency='CHF',
        date='2024-07-19',
        note='Private flea market secret',
        current_value='456.78',
        current_value_currency='CHF',
    )
    coll.tag('copy', copy_id, tag_id)
    coll.mark(copy_id, '3001', '4', missing=1)

    with app4.test_request_context():
        card = share_card.for_copy(coll.db, copy_id)

    dumped = json.dumps(card)
    for secret in (
        'Private flea market secret',
        'Secret Attic Shelf',
        'Secret Market Stall',
        '987.65',
        'CHF',
        '2024-07-19',
        '456.78',
        'Secret Collection Name',
        'Secret Tag',
        copy_id,
    ):
        assert secret not in dumped

    assert card['title'] == 'Syn Castle Gate'
    without_title = {k: v for k, v in card.items() if k != 'title'}
    assert 'Syn Castle Gate' not in json.dumps(without_title)


def test_credit_for_no_model_and_ready_model(coll, app4, tmp_path):
    copy_no_model = coll.add_copy('1000-2', condition='used', completeness='complete')
    set_with_model = coll.item('sets', '1000-1')
    coll.project(set_with_model)
    add_model(
        coll.db,
        set_with_model,
        state='ready',
        tmp_path=tmp_path,
        author='Stefan Frenz',
        licence='CC BY 2.0',
        triangles=1200,
    )
    coll.db.commit()
    copy_with_model = coll.add_copy('1000-1', condition='used', completeness='complete')

    with app4.test_request_context():
        assert share_card.for_copy(coll.db, copy_no_model)['credit'] is None
        credit = share_card.for_copy(coll.db, copy_with_model)['credit']

    assert credit == {
        'author': 'Stefan Frenz',
        'licence': 'CC BY 2.0',
        'source': 'LDraw Official Model Repository',
        'parts': 'LDraw.org',
    }


def test_the_api_answer_equals_the_function(coll, api2_client):
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', missing=1)

    resp = api2_client.get(f'/api/v2/copies/{copy_id}/share-card')
    assert resp.status_code == 200
    with api2_client.application.test_request_context():
        expected = share_card.for_copy(coll.db, copy_id)
    assert resp.get_json() == {'data': expected}


def test_an_unknown_copy_has_no_card_and_the_api_says_not_found(coll, api2_client):
    assert api2_client.get('/api/v2/copies/no-such-copy/share-card').status_code == 404


def test_the_web_route_answers_the_card_without_authorization_header(coll, client, app4):
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', missing=1)

    resp = client.get(f'/models/copies/{copy_id}/share-card')
    assert 'Authorization' not in resp.request.headers
    assert resp.status_code == 200
    assert resp.headers.get('Cache-Control') == 'no-store'
    with app4.test_request_context():
        expected = share_card.for_copy(coll.db, copy_id)
    assert resp.get_json() == {'data': expected}


def test_an_archived_or_unknown_copy_is_not_found_on_the_web_route(coll, client):
    archived_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, archived_id))

    assert client.get(f'/models/copies/{archived_id}/share-card').status_code == 404
    assert client.get('/models/copies/no-such-copy/share-card').status_code == 404


def test_share_card_web_route_requires_login_like_buildable(apps):
    anon = apps().test_client()
    share_resp = anon.get('/models/copies/1/share-card')
    build_resp = anon.get('/models/buildable/1')

    assert share_resp.status_code == build_resp.status_code
    if share_resp.status_code == 302:
        assert '/login' in share_resp.headers.get('Location', '')
        assert '/login' in build_resp.headers.get('Location', '')
    else:
        assert share_resp.status_code == 401


def test_buildable_partial_cover_lists_gaps_and_percent(coll, pair, app4):
    _setup_set_parts(coll, pair, '1000-2', [('3001', 3), ('3023', 2), ('sc-part-3', 2)])
    build_scout._SCOUTS.clear()
    red = coll.colour('4')
    coll.add_stock('part', coll.item('parts', '3001'), colour=red, quantity=1)
    coll.add_stock('part', coll.item('parts', 'sc-part-3'), colour=red, quantity=2)
    set_id = coll.item('sets', '1000-2')

    with app4.test_request_context():
        card = share_card.for_buildable(coll.db, set_id)

    assert card['line'] == 'I can build 43 % of this from my loose parts'
    assert sorted(entry['missing'] for entry in card['lines']) == [2, 2]
    assert {entry['number']: entry['missing'] for entry in card['lines']}['3001'] == 2
    assert {entry['number'] for entry in card['lines']} == {'3001', '3023'}
    assert card['more'] == 0
    assert card['number'] == '1000-2'
    assert card['title']
    assert card['app'] == 'Brick Work'
    assert card['credit'] is None


def test_buildable_complete_has_no_gap_lines(coll, pair, app4):
    _setup_set_parts(coll, pair, '1000-2', [('3001', 3), ('3023', 2), ('sc-part-3', 2)])
    build_scout._SCOUTS.clear()
    red = coll.colour('4')
    coll.add_stock('part', coll.item('parts', '3001'), colour=red, quantity=3)
    coll.add_stock('part', coll.item('parts', '3023'), colour=red, quantity=2)
    coll.add_stock('part', coll.item('parts', 'sc-part-3'), colour=red, quantity=2)
    set_id = coll.item('sets', '1000-2')

    with app4.test_request_context():
        card = share_card.for_buildable(coll.db, set_id)

    assert card['line'] == 'I can build all of this from my loose parts'
    assert card['lines'] == []
    assert card['more'] == 0


def test_buildable_returns_none_when_set_has_no_part_list(coll, pair, app4):
    set_id = coll.item('sets', '1000-2')
    with closing(_writable(pair)) as cat:
        cat.execute('UPDATE catalogue.inventory SET is_latest=0 WHERE item_id=?', (set_id,))
    build_scout._SCOUTS.clear()

    with pytest.raises(ValueError):
        build_scout._position(build_scout.scout_for(coll.db), set_id, build_scout.NO_PART_LIST_TO_COMPARE)
    with app4.test_request_context():
        assert share_card.for_buildable(coll.db, set_id) is None


def test_buildable_privacy_omits_stock_details(coll, pair, app4):
    _setup_set_parts(coll, pair, '1000-2', [('3001', 3), ('3023', 2), ('sc-part-3', 2)])
    build_scout._SCOUTS.clear()
    set_id = coll.item('sets', '1000-2')
    red = coll.colour('4')
    storage_id = coll.storage('Secret Attic Shelf', type='Shelf')
    lot_id = coll.lot('Secret Lot Name', storage_id=storage_id, note='Secret Lot Note')
    stock_id = coll.add_stock(
        'part',
        coll.item('parts', '3001'),
        colour=red,
        quantity=1,
        storage=storage_id,
        lot=lot_id,
        price='987.65',
        currency='CHF',
        note='Private note secret',
    )
    loose_id = coll.add_stock('part', coll.item('parts', '3023'), colour=red, quantity=1)

    with app4.test_request_context():
        card = share_card.for_buildable(coll.db, set_id)

    dumped = json.dumps(card)
    for secret in (
        'Secret Attic Shelf',
        'Secret Lot Name',
        'Secret Lot Note',
        'Private note secret',
        '987.65',
        'CHF',
        stock_id,
        loose_id,
    ):
        assert secret not in dumped
    assert set(card) == {'title', 'number', 'line', 'count_line', 'lines', 'more', 'not_matched', 'not_matched_lines', 'credit', 'app'}


def test_the_set_api_answer_equals_the_function(coll, pair, api2_client):
    _setup_set_parts(coll, pair, '1000-2', [('3001', 3), ('3023', 2), ('sc-part-3', 2)])
    build_scout._SCOUTS.clear()
    coll.add_stock('part', coll.item('parts', '3001'), colour=coll.colour('4'), quantity=1)

    resp = api2_client.get('/api/v2/sets/by-number/1000-2/share-card')
    assert resp.status_code == 200
    with api2_client.application.test_request_context():
        expected = share_card.for_buildable(coll.db, coll.item('sets', '1000-2'))
    assert resp.get_json() == {'data': expected}


def test_a_set_build_scout_cannot_compare_is_not_found_on_the_api(coll, pair, api2_client):
    set_id = coll.item('sets', '1000-2')
    with closing(_writable(pair)) as cat:
        cat.execute('UPDATE catalogue.inventory SET is_latest=0 WHERE item_id=?', (set_id,))
    build_scout._SCOUTS.clear()
    resp = api2_client.get('/api/v2/sets/by-number/1000-2/share-card')
    assert resp.status_code == 404


def test_the_set_web_route_answers_the_card_without_authorization_header(coll, client, app4):
    build_scout._SCOUTS.clear()
    resp = client.get('/models/sets/1000-2/share-card')
    assert resp.status_code == 200
    assert resp.headers['Cache-Control'] == 'no-store'
    build_scout._SCOUTS.clear()
    with app4.test_request_context():
        expected = share_card.for_buildable(coll.db, coll.item('sets', '1000-2'))
    assert resp.get_json() == {'data': expected}


def test_an_unknown_set_number_is_not_found_on_the_web_route(client):
    assert client.get('/models/sets/no-such-set/share-card').status_code == 404


def test_share_card_set_web_route_requires_login_like_buildable(apps):
    anon = apps().test_client()
    share_resp = anon.get('/models/sets/1000-2/share-card')
    build_resp = anon.get('/models/buildable/1')

    assert share_resp.status_code == build_resp.status_code
    if share_resp.status_code == 302:
        assert '/login' in share_resp.headers.get('Location', '')
    else:
        assert share_resp.status_code == 401


def test_share_card_web_routes_are_open_when_login_is_disabled(coll, app4, monkeypatch):
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', missing=1)

    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', '')
    monkeypatch.setenv('BW_ALLOW_NO_LOGIN', '1')
    open_app = Flask('app4-tests', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(open_app)
    open_app.config.update(TESTING=True, SECRET_KEY='synthetic-session')
    assert open_app.config['LOGIN_DISABLED'] is True
    anon = open_app.test_client()

    copy_resp = anon.get(f'/models/copies/{copy_id}/share-card')
    assert copy_resp.status_code == 200
    assert copy_resp.headers.get('Cache-Control') == 'no-store'
    with app4.test_request_context():
        expected = share_card.for_copy(coll.db, copy_id)
    assert copy_resp.get_json() == {'data': expected}

    build_scout._SCOUTS.clear()
    set_resp = anon.get('/models/sets/1000-2/share-card')
    assert set_resp.status_code == 200
    assert set_resp.headers.get('Cache-Control') == 'no-store'
    build_scout._SCOUTS.clear()
    with app4.test_request_context():
        expected_set = share_card.for_buildable(coll.db, coll.item('sets', '1000-2'))
    assert set_resp.get_json() == {'data': expected_set}


def test_the_web_routes_redact_a_configured_secret(coll, client, app4, monkeypatch):
    secret = 'SecretTitleValue123'
    card = {
        'title': f'Set {secret}',
        'number': '1000-2',
        'line': '3 parts',
        'lines': [],
        'more': 0,
        'credit': None,
        'app': 'Brick Work',
    }
    copy_id = coll.add_copy('1000-2', condition='used', completeness='incomplete')
    coll.mark(copy_id, '3001', '4', missing=1)
    build_scout._SCOUTS.clear()

    monkeypatch.setattr(share_card, 'for_copy', lambda *_a, **_kw: dict(card))
    monkeypatch.setattr(share_card, 'for_buildable', lambda *_a, **_kw: dict(card))
    monkeypatch.setattr(secrets, 'secret_values', lambda: [secret])

    redacted = clean(secret, [secret])
    assert redacted != secret
    expected = clean(card, [secret])

    for path in (f'/models/copies/{copy_id}/share-card', '/models/sets/1000-2/share-card'):
        resp = client.get(path)
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert secret not in body
        assert redacted in body
        assert resp.get_json() == {'data': expected}
