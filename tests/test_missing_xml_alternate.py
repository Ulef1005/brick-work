"""#1618: the missing parts of an alternate model as a BrickLink wanted list (missing.xml), against loose stock and for a copy."""
from contextlib import closing
import html
import json
import re
import xml.etree.ElementTree as ET

import pytest

from brickwork.core import build_scout, collection, errors, gaps, models3d
from brickwork.core.media import media_root
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_buildable import _stock_other_lines
from tests.test_model_state import FIXTURE_FAMILIES, _set_inventory_lines, _writable, ties_env  # noqa: F401
from tests.web_fixtures import logged_in

BOXES = 3               # the boxes in colour 4 that the fixture's model uses and the set's list holds


class NoNumber(errors.Unidentified):
    def __init__(self):
        Exception.__init__(self, 'no number')


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


@pytest.fixture
def named(monkeypatch):
    """Every item has a BrickLink number, `n<item id>`, and its colour id as colour; an item id added to the set given has none."""
    without = set()

    def key(db, item_id, colour=None):
        if item_id in without:
            raise NoNumber
        return 'M' if colour is None else 'P', f'n{item_id}', colour

    monkeypatch.setattr(gaps.items, 'bricklink_key', key)
    return without


def _add_alternate(env, extra=0):
    """Add an alternate model to the ties set: the main model's instances and `extra` more boxes in colour 4. Gives its id."""
    db = env['db']
    alt = add_model(db, env['set_id'], state='ready', fixture='model3d_ties', position=1, flags=['alternate'], title='B-Model')
    path = media_root(db) / 'data' / 'models' / f"{alt['id']}.bw.json"
    sc = json.loads(path.read_text(encoding='utf-8'))
    box = list(sc['inst'][0])           # the first instance is a box in colour 4
    box[2] = 2
    sc['inst'] = sc['inst'] + [list(box) for _ in range(extra)]
    sc['maxStep'] = 2
    path.write_text(json.dumps(sc), encoding='utf-8')
    db.commit()
    return alt['id']


@pytest.fixture
def alt_env(ties_env):
    """The ties set with its own model and an alternate that uses the same pieces."""
    return {**ties_env, 'alt_id': _add_alternate(ties_env)}


def _box(env):
    return env['box_id'], env['c4']


def _stock(env, boxes, *, figures=None):
    """Loose stock for the whole list, but only `boxes` boxes in colour 4 (and `figures` minifigures when given)."""
    skip = {_box(env)} | ({env['fig_id']} if figures is not None else set())
    _stock_other_lines(env, skip=skip)
    if boxes:
        env['coll'].add_stock('part', env['box_id'], colour=env['c4'], quantity=boxes)
    if figures:
        env['coll'].add_stock('minifigure', env['fig_id'], quantity=figures)
    env['db'].commit()


def _build_copy(env):
    """A copy of the set made from the loose stock; what the stock lacks is missing in it."""
    return build_scout.build_set(env['db'], env['set_id'])['copy_id']


def _two_figures(env, monkeypatch):
    """Put two of the fixture's minifigure on the set's list, which the model then places."""
    parts = env['fig_parts']
    with closing(_writable(env['pair'])) as cat:
        _set_inventory_lines(cat, env['fig_inv_id'], [
            (parts['bwt-fig-torso'], env['c4'], 0, 1),
            (parts['bwt-fig-hips'], env['c2'], 0, 1),
            (parts['bwt-fig-head'], env['c1'], 0, 1),
        ])
        tables = [row[0] for row in cat.execute("SELECT name FROM catalogue.sqlite_master WHERE type='table' AND name LIKE 'inventory_%'")]
        table = next(name for name in tables if 'fig' in name)
        cols = [row[1] for row in cat.execute(f'PRAGMA catalogue.table_xinfo("{table}")') if row[6] == 0 and row[1] != 'id']
        inv_col = next(col for col in cols if 'inventory' in col)
        qty_col = next(col for col in cols if 'quant' in col)
        fig_col = next((col for col in cols if col in ('item_id', 'figure_id', 'minifig_id', 'fig_id')),
                       next(col for col in cols if col not in (inv_col, qty_col)))
        cat.execute(f'DELETE FROM catalogue.{table} WHERE {inv_col}=?', (env['inv_id'],))
        cat.execute(f'INSERT INTO catalogue.{table}({inv_col}, {fig_col}, {qty_col}) VALUES(?, ?, ?)', (env['inv_id'], env['fig_id'], 2))
    build_scout._SCOUTS.clear()
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)


def _lend(monkeypatch, line_key, amount):
    """Make every copy's list say that `amount` pieces of the line `(item_id, color_id)` are lent, the way `collection.detail` says it."""
    real = collection.detail

    def detail(*args, **kwargs):
        answer = real(*args, **kwargs)
        lines = [dict(line, lent=amount) if (line['item_id'], line.get('color_id')) == line_key and not line.get('spare') else line
                 for line in answer['consists']]
        return dict(answer, consists=lines)

    monkeypatch.setattr(collection, 'detail', detail)


def _url(env, **query):
    text = '&'.join(f'{key}={value}' for key, value in query.items())
    return f"/workbench/build-scout/{env['set_id']}/missing.xml" + (f'?{text}' if text else '')


def _lines(xml):
    """`{(number, colour or None): quantity}` of a wanted list."""
    return {(el.findtext('ITEMID'), el.findtext('COLOR')): int(el.findtext('MINQTY')) for el in ET.fromstring(xml).findall('ITEM')}


def _expected(part_gaps, figure_gaps):
    """What `_lines` gives for these gaps when every item is `named`."""
    return {**{(f'n{item}', str(colour)): gap['missing'] for (item, colour), gap in part_gaps.items()},
            **{(f'n{item}', None): gap['missing'] for item, gap in figure_gaps.items()}}


def _get(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    assert response.mimetype == 'application/xml'
    return response.get_data()


def _shown(env, copy_id):
    """The `other_models` entry of the alternate for the copy."""
    return next(e for e in models3d.other_models(env['db'], env['set_id'], copy_id=copy_id) if e['model_id'] == env['alt_id'])


# ---------- the quantities ----------

def test_loose_stock_and_copy_files_hold_what_the_model_misses(alt_env, app4, named, monkeypatch):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    box, figure = (f"n{alt_env['box_id']}", str(alt_env['c4'])), (f"n{alt_env['fig_id']}", None)
    _two_figures(alt_env, monkeypatch)
    _stock(alt_env, 1, figures=1)
    client = logged_in(app4)

    state = models3d.buildable(db, alt_id)
    assert (state['missing_parts'], state['missing_figures']) == (BOXES - 1, 1)
    loose = _lines(_get(client, state['export_url']))
    assert loose == {box: state['missing_parts'], figure: state['missing_figures']}
    assert loose == _expected(*models3d.stock_gaps(db, alt_id))

    copy_id = _build_copy(alt_env)              # takes the loose box and the loose figure
    entry = _shown(alt_env, copy_id)
    assert (entry['missing'], entry['missing_figures']) == (BOXES - 1, 1)
    of_copy = _lines(_get(client, _url(alt_env, model=alt_id, copy=copy_id)))
    assert of_copy == {box: entry['missing'], figure: entry['missing_figures']}
    assert of_copy == _expected(*models3d.alternate_copy_gaps(db, alt_id, copy_id))
    assert _lines(_get(client, _url(alt_env, model=alt_id))) != of_copy         # the loose stock is used up, the copy is not


@pytest.mark.parametrize('uses, missing', [(5, 0), (6, 0), (7, 1), (12, 4)])
def test_the_pieces_that_are_there_are_used_first(ties_env, app4, named, uses, missing):
    """The list has 10, 4 are missing. A model that uses more than the list misses no more than the list does."""
    db, box = ties_env['db'], _box(ties_env)
    lines = [(item, colour, spare, 10 if (item, colour) == box and not spare else quantity) for item, colour, spare, quantity in ties_env['base_lines']]
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(cat, ties_env['inv_id'], lines)
    build_scout._SCOUTS.clear()
    alt_id = _add_alternate(ties_env, extra=uses - BOXES)
    _stock(ties_env, 6)
    copy_id = _build_copy(ties_env)

    expected = {box: {'missing': missing, 'damaged': 0, 'quantity': min(uses, 10)}} if missing else {}
    assert models3d.alternate_copy_gaps(db, alt_id, copy_id) == (expected, {})
    response = logged_in(app4).get(_url(ties_env, model=alt_id, copy=copy_id))
    if missing:
        assert response.status_code == 200
        assert _lines(response.get_data()) == {(f'n{box[0]}', str(box[1])): missing}
    else:
        assert response.status_code == 404


def test_damaged_pieces_are_there(alt_env):
    db, box = alt_env['db'], _box(alt_env)
    _stock(alt_env, BOXES)
    copy_id = _build_copy(alt_env)
    alt_env['coll'].sql('UPDATE copy_part SET damaged=1 WHERE copy_id=? AND item_id=? AND color_id=? AND is_spare=0 AND copy_figure_id IS NULL', (copy_id, *box))
    assert models3d.alternate_copy_gaps(db, alt_env['alt_id'], copy_id) == ({}, {})


def test_lent_parts_count_as_missing(alt_env, app4, named, monkeypatch):
    db, alt_id, box = alt_env['db'], alt_env['alt_id'], _box(alt_env)
    _stock(alt_env, BOXES)
    copy_id = _build_copy(alt_env)
    assert models3d.alternate_copy_gaps(db, alt_id, copy_id) == ({}, {})        # nothing is recorded as missing

    _lend(monkeypatch, box, 2)
    assert models3d.alternate_copy_gaps(db, alt_id, copy_id) == ({box: {'missing': 2, 'damaged': 0, 'quantity': BOXES}}, {})
    assert _shown(alt_env, copy_id)['missing'] == 2
    body = _get(logged_in(app4), _url(alt_env, model=alt_id, copy=copy_id))
    assert _lines(body) == {(f'n{box[0]}', str(box[1])): 2}


def test_unmatched_pieces_are_not_in_the_file(alt_env, app4, named):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    state = models3d.buildable(db, alt_id)                          # no loose stock: every matched piece is missing
    assert state['not_matched'] > 0
    lines = _lines(_get(logged_in(app4), state['export_url']))
    assert sum(lines.values()) == state['missing_parts'] + state['missing_figures']
    assert state['missing_parts'] == state['parts_total'] - state['not_matched']


def test_lines_without_a_bricklink_number_are_skipped_as_for_a_set(alt_env, app4, named):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    named.add(alt_env['box_id'])
    client = logged_in(app4)
    for url in (_url(alt_env), _url(alt_env, model=alt_id)):
        numbers = {number for number, _ in _lines(_get(client, url))}
        assert numbers and f"n{alt_env['box_id']}" not in numbers
    export = build_scout.gaps_export(db, *models3d.stock_gaps(db, alt_id))
    assert {line['item_id'] for line in export['skipped']} == {alt_env['box_id']}
    assert {line['why'] for line in export['skipped']} == {'no BrickLink number'}


def test_the_stock_switches_of_the_address_are_passed_on(alt_env, app4, named, monkeypatch):
    calls = []
    real = models3d.stock_gaps

    def spy(db, model_id, **switches):
        calls.append(switches)
        return real(db, model_id, **switches)

    monkeypatch.setattr(models3d, 'stock_gaps', spy)
    _get(logged_in(app4), _url(alt_env, model=alt_env['alt_id'], donors=1, disassembled=1))
    assert calls == [dict(donors=True, disassembled=True)]


# ---------- the set's own file ----------

def test_the_sets_own_file_is_the_same_byte_for_byte(alt_env, app4, named):
    _stock(alt_env, 1)
    expected = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        f"<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>n{alt_env['box_id']}</ITEMID><COLOR>{alt_env['c4']}</COLOR>"
        f'<MINQTY>{BOXES - 1}</MINQTY><CONDITION>N</CONDITION></ITEM></INVENTORY>'
    ).encode()
    client = logged_in(app4)
    assert build_scout.missing_export(alt_env['db'], alt_env['set_id'])['xml'] == expected
    assert _get(client, _url(alt_env)) == expected
    assert _get(client, _url(alt_env, model=alt_env['model_id'])) == expected


def test_the_sets_own_model_lists_the_sets_gaps(alt_env, app4, named):
    client = logged_in(app4)
    own = _get(client, _url(alt_env, model=alt_env['model_id']))
    assert own == _get(client, _url(alt_env))
    assert _lines(own) == _expected(*build_scout.set_gaps(alt_env['db'], alt_env['set_id']))
    assert _lines(own) != _lines(_get(client, _url(alt_env, model=alt_env['alt_id'])))      # the alternate does not use every line


# ---------- the refusals ----------

@pytest.mark.parametrize('value', ['', 'abc', '-1', '1.5', '%D9%A3', '99999', '9' * 30])
def test_an_unknown_or_malformed_model_is_not_found(alt_env, app4, value):
    assert logged_in(app4).get(_url(alt_env, model=value)).status_code == 404


def test_a_model_of_another_set_or_not_ready_is_not_found(alt_env, app4):
    db = alt_env['db']
    other_set = alt_env['coll'].local('set', 'Other Set')
    other = add_model(db, other_set, state='ready', fixture='model3d_ties', flags=['alternate'])
    pending = add_model(db, alt_env['set_id'], state='pending', fixture='model3d_ties', position=2, flags=['alternate'])
    db.commit()
    client = logged_in(app4)
    assert client.get(_url(alt_env, model=alt_env['alt_id'])).status_code == 200
    assert client.get(_url(alt_env, model=other['id'])).status_code == 404
    assert client.get(_url(alt_env, model=pending['id'])).status_code == 404


def test_an_alternate_without_an_answer_is_not_found(alt_env, app4):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    db.execute('UPDATE set_model SET flags=? WHERE id=?', (json.dumps(['alternate', 'missing_parts']), alt_id))
    db.commit()
    assert logged_in(app4).get(_url(alt_env, model=alt_id)).status_code == 404


def test_a_copy_needs_a_model_and_must_be_a_live_copy_of_the_set(alt_env, app4):
    alt_id, run = alt_env['alt_id'], alt_env['coll'].sql
    _stock(alt_env, 1)
    copy_id = _build_copy(alt_env)
    other_set = alt_env['coll'].local('set', 'Other Set')
    client = logged_in(app4)
    good = _url(alt_env, model=alt_id, copy=copy_id)
    assert client.get(good).status_code == 200
    assert client.get(_url(alt_env, copy=copy_id)).status_code == 404
    for value in ('', 'nothing'):
        assert client.get(_url(alt_env, model=alt_id, copy=value)).status_code == 404
        assert client.get(_url(alt_env, model=alt_env['model_id'], copy=value)).status_code == 404

    run('UPDATE copy SET archived_at=? WHERE id=?', ('2026-11-01T00:00:00Z', copy_id))
    assert client.get(good).status_code == 404
    run('UPDATE copy SET archived_at=NULL WHERE id=?', (copy_id,))
    assert client.get(good).status_code == 200
    run('UPDATE copy SET item_id=? WHERE id=?', (other_set, copy_id))
    assert client.get(good).status_code == 404


def test_nothing_missing_is_not_found_and_has_no_link(alt_env, app4):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    before = models3d.buildable(db, alt_id)
    assert before['export_url'] == _url(alt_env, model=alt_id)
    assert models3d.buildable(db, alt_id, donors=True)['export_url'] is None
    assert models3d.buildable(db, alt_id, disassembled=True)['export_url'] is None
    _stock(alt_env, BOXES)
    assert models3d.stock_gaps(db, alt_id) == ({}, {})
    assert models3d.buildable(db, alt_id)['export_url'] is None
    assert logged_in(app4).get(_url(alt_env, model=alt_id)).status_code == 404


# ---------- the full view's Missing parts tab ----------

WORDS = 'Send missing to a wanted list'


def _tab(env, client, **query):
    text = '&'.join(f'{key}={value}' for key, value in query.items())
    response = client.get(f"/collection/item/{env['set_id']}/3d?model={env['alt_id']}&tab=missing&{text}")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _button_above_the_list(body, href):
    link = re.search(r'<a class="bm-ext-btn" href="([^"]*missing\.xml[^"]*)">(?:(?!</a>).)*' + WORDS + '</a>', body, re.DOTALL)
    assert link is not None
    assert html.unescape(link.group(1)) == href
    assert link.start() < body.index('<h2 class="bm-gap-head">') < body.index('<ul class="bm-gap-list">')


def test_the_button_stands_above_the_list_for_loose_stock(alt_env, app4):
    _stock(alt_env, 1)
    body = _tab(alt_env, logged_in(app4), build='stock')
    _button_above_the_list(body, _url(alt_env, model=alt_env['alt_id']))
    assert body.index(WORDS) < body.index('Still needed')


def test_the_copys_tab_lists_the_models_gaps_under_the_button(alt_env, app4, monkeypatch):
    db, alt_id = alt_env['db'], alt_env['alt_id']
    used = set(models3d.stock_gaps(db, alt_id)[0])          # no loose stock yet: every line the model uses
    unused = next((item, colour) for item, colour, spare, _ in alt_env['base_lines'] if not spare and (item, colour) not in used)
    _stock(alt_env, 1)
    copy_id = _build_copy(alt_env)
    _lend(monkeypatch, unused, 1)                           # the copy misses a piece the model does not use

    part_gaps, figure_gaps = models3d.alternate_copy_gaps(db, alt_id, copy_id)
    body = _tab(alt_env, logged_in(app4), copy=copy_id)
    _button_above_the_list(body, _url(alt_env, model=alt_id, copy=copy_id))
    counts = re.findall(r'<span class="bm-gap-count mono">([^<]*)</span>', body)
    expected = [f"{gap['missing']} of {gap['quantity']} missing" for gap in [*part_gaps.values(), *figure_gaps.values()]]
    assert sorted(counts) == sorted(expected)


def test_no_button_when_nothing_is_missing(alt_env, app4):
    _stock(alt_env, BOXES)
    client = logged_in(app4)
    assert WORDS not in _tab(alt_env, client, build='stock')
    copy_id = _build_copy(alt_env)
    assert WORDS not in _tab(alt_env, client, copy=copy_id)


def test_a_copys_tab_names_the_pieces_not_matched(alt_env, app4):
    """A copy that lacks nothing the model uses still does not read "Nothing missing" alone while pieces were not matched."""
    _stock(alt_env, BOXES)
    unmatched = models3d.not_matched_of(alt_env['db'], alt_env['alt_id'])
    count, lines = unmatched['not_matched'], len(unmatched['not_matched_lines'])
    assert count > 1
    client, copy_id = logged_in(app4), _build_copy(alt_env)
    body = _tab(alt_env, client, copy=copy_id)
    assert f'{count} pieces could not be matched to the set’s part list' in body
    assert f"Not matched · {lines} {'line' if lines == 1 else 'lines'} · {count} pieces" in body
    assert 'Nothing missing' not in body
    own = client.get(f"/collection/item/{alt_env['set_id']}/3d?model={alt_env['model_id']}&tab=missing&copy={copy_id}").get_data(as_text=True)
    assert 'Not matched' not in own and 'could not be matched' not in own


def test_a_copys_tab_for_a_model_with_nothing_matched_names_its_pieces_not_the_sets_gaps(alt_env, app4, monkeypatch):
    _stock(alt_env, 1)
    copy_id = _build_copy(alt_env)                          # the copy misses boxes of the set
    real = models3d.placements
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [None] * len(real(db, model_id)))
    body = _tab(alt_env, logged_in(app4), copy=copy_id)
    assert 'Not matched · ' in body and 'pieces could not be matched' in body
    assert 'Still needed' not in body and WORDS not in body
