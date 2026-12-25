"""#1463 slice 3: session tokens and answers for the check "By section" (backend only).

The fixture copy is a copy of `1000-1`: required parts 3001 red x4 (line A) and 3023 white x2 (line B), one spare and a figure line. The 3D
model is faked: section "Main model" holds A x2 and B x2, section "Tower" (sub 1) holds A x2."""
import json

import pytest

from brickwork.core import checker, models3d
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)
from tests.test_bw_checker import mutate


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


@pytest.fixture
def lines(coll, copy, monkeypatch):
    db = coll.db
    rows = checker.rows(db, copy, images=False)
    a = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 4)
    b = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 2)
    figure = next(r for r in rows if r['kind'] == 'figure')
    sections = [
        {'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, 'lines': {(a['item_id'], a['color_id']): 2, (b['item_id'], b['color_id']): 2}},
        {'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'}, 'lines': {(a['item_id'], a['color_id']): 2}},
    ]
    item_id = checker._copy_item_id(db, copy)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': item_id} if mid == 1 else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == 1 else None)
    return dict(a=a, b=b, figure=figure)


def start(db, copy, **values):
    mutate(db, copy, 'start', order='section', model=1, **values)
    return checker.session(db, copy)


def line(db, row):
    return dict(db.execute('SELECT missing,checked,damaged FROM copy_part WHERE id=?', (row['id'],)).fetchone())


def test_start_is_refused_without_sections_and_for_a_figure_check(coll, copy, lines, monkeypatch):
    db = coll.db
    with pytest.raises(ValueError, match='Choose a part from this copy'):
        mutate(db, copy, 'start', figure=lines['figure']['id'], order='section', model=1)
    with pytest.raises(ValueError, match='no sections'):
        mutate(db, copy, 'start', order='section', model=2)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: None)
    with pytest.raises(ValueError, match='no sections'):
        mutate(db, copy, 'start', order='section', model=1)
    assert checker.session(db, copy) is None


def test_order_and_tokens(coll, copy, lines):
    db = coll.db
    a, b, f = lines['a']['token'], lines['b']['token'], lines['figure']['token']
    s = start(db, copy)
    assert s['sort'] == 'section' and s['model'] == 1 and s['answers'] == {}
    assert s['order'] == [a + '@main', b + '@main', a + '@1', f]
    assert list(s['sections']) == [a + '@main', b + '@main', a + '@1']
    assert s['sections'][a + '@main'] == dict(q=2, missing=0) and s['sections'][a + '@1'] == dict(q=2, missing=0)
    assert checker.base_token(a + '@1') == a and checker.base_token(f) == f


def test_initial_missing_is_distributed_over_the_line_sections(coll, copy, lines):
    db = coll.db
    db.execute('UPDATE copy_part SET missing=3 WHERE id=?', (lines['a']['id'],))
    a = lines['a']['token']
    s = start(db, copy)
    assert (s['sections'][a + '@main']['missing'], s['sections'][a + '@1']['missing']) == (2, 1)
    assert line(db, lines['a'])['missing'] == 3
    assert s['sections'][lines['b']['token'] + '@main']['missing'] == 0


def test_a_line_in_two_sections_is_checked_after_both(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    start(db, copy)
    first = mutate(db, copy, 'answer', token=a + '@main', found=1)
    assert line(db, lines['a'])['missing'] == 1 and line(db, lines['a'])['checked'] == 0
    assert first['session']['misses'] == [a + '@main']
    mutate(db, copy, 'answer', token=a + '@1', found=0)
    assert line(db, lines['a']) == dict(missing=3, checked=1, damaged=0)
    s = checker.session(db, copy)
    assert s['sections'][a + '@main']['missing'] == 1 and s['sections'][a + '@1']['missing'] == 2
    assert s['misses'] == [a + '@1', a + '@main']


def test_a_change_made_meanwhile_is_kept(coll, copy, lines):
    db = coll.db
    db.execute('UPDATE copy_part SET missing=3 WHERE id=?', (lines['a']['id'],))
    a = lines['a']['token']
    start(db, copy)
    checker.found_one(db, copy, a)                                               # Found 1 on the set page: the line has 2 missing
    mutate(db, copy, 'answer', token=a + '@1', found=2)                          # this section had 1 missing, now 0: delta -1
    assert line(db, lines['a'])['missing'] == 1
    assert checker.session(db, copy)['sections'][a + '@1']['missing'] == 0


def test_found_one_and_count_bounds_use_the_section_quantity(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    start(db, copy)
    mutate(db, copy, 'answer', token=a + '@main', found=0)
    saved = mutate(db, copy, 'found_one', token=a + '@main')
    assert checker.session(db, copy)['sections'][a + '@main']['missing'] == 1 and line(db, lines['a'])['missing'] == 1
    assert saved['rows'][0]['token'] == a
    with pytest.raises(ValueError, match='within the required quantity'):
        mutate(db, copy, 'answer', token=a + '@main', found=3)
    with pytest.raises(ValueError, match='Choose a part'):
        mutate(db, copy, 'answer', token=a + '@9', found=1)
    with pytest.raises(ValueError, match='Choose a part'):
        mutate(db, copy, 'set_damaged', token=a, damaged=0)


def test_finish_as_checked_needs_every_section_token(coll, copy, lines):
    db = coll.db
    s = start(db, copy)
    for t in s['order'][:-1]:
        mutate(db, copy, 'answer', token=t, found=s['sections'][t]['q'])
    with pytest.raises(ValueError, match='Answer the skipped'):
        mutate(db, copy, 'finish', checked=True)
    mutate(db, copy, 'answer', token=s['order'][-1], found=lines['figure']['quantity'])
    assert mutate(db, copy, 'finish', checked=True)['copy']['set_checked'] is True


def test_progress_and_choices_count_section_tokens(coll, copy, lines):
    db = coll.db
    a, b = lines['a']['token'], lines['b']['token']
    start(db, copy)
    mutate(db, copy, 'answer', token=a + '@main', found=1)
    mutate(db, copy, 'skip', token=b + '@main')
    saved = mutate(db, copy, 'answer', token=a + '@1', found=2)
    assert saved['progress'] == dict(found=1, missing=1, skipped=1, remaining=1)
    entry = next(r for r in checker.choices(db) if r['copy']['id'] == copy)
    assert (entry['completed'], entry['total']) == (2, 4)


def test_undo_restores_the_line_and_the_sections(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    start(db, copy)
    before = checker.session(db, copy)
    before_line = line(db, lines['a'])
    mutate(db, copy, 'answer', token=a + '@main', found=0)
    assert line(db, lines['a'])['missing'] == 2
    mutate(db, copy, 'undo')
    after = checker.session(db, copy)
    assert line(db, lines['a']) == before_line
    assert after['sections'] == before['sections'] and after['answers'] == {} and after['model'] == 1


def test_the_receipt_names_base_tokens(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    start(db, copy)
    mutate(db, copy, 'answer', token=a + '@main', found=1)
    event = db.execute("SELECT new_value FROM event WHERE entity_kind='part_check' AND field='save' ORDER BY id DESC LIMIT 1").fetchone()
    assert [p['id'] for p in json.loads(event['new_value'])['parts']] == [lines['a']['id']]
    assert checker._tokens(json.loads(event['new_value'])) == [a]


def test_restart_into_inventory_keeps_line_counts(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    s = start(db, copy)
    mutate(db, copy, 'answer', token=a + '@main', found=1)
    mutate(db, copy, 'restart', order='inventory')
    after = checker.session(db, copy)
    assert after['sort'] == 'inventory' and not after.get('sections') and after['answers'] == {}
    assert after['id'] != s['id'] and all(t.startswith(('p:', 'f:')) and '@' not in t for t in after['order'])
    assert line(db, lines['a'])['missing'] == 1


def test_a_restart_into_the_same_model_keeps_the_section_counts(coll, copy, lines):
    db = coll.db
    a = lines['a']['token']
    start(db, copy)
    mutate(db, copy, 'answer', token=a + '@main', found=1)
    mutate(db, copy, 'restart', order='section', model=1)
    s = checker.session(db, copy)
    assert s['answers'] == {} and s['sections'][a + '@main']['missing'] == 1 and s['sections'][a + '@1']['missing'] == 0


def test_a_text_model_id_is_stored_as_a_number_and_a_huge_one_is_refused(coll, copy, lines):
    db = coll.db
    mutate(db, copy, 'start', order='section', model='1')
    assert checker.session(db, copy)['model'] == 1
    with pytest.raises(ValueError, match='no sections'):
        mutate(db, copy, 'restart', order='section', model=99999999999999999999)


def test_a_line_without_a_section_is_its_own_step_and_finish_needs_it(coll, copy, lines):
    db = coll.db
    s = start(db, copy)
    token = lines['b']['token']
    s['sections'] = {t: v for t, v in s['sections'].items() if checker.base_token(t) != token}   # as a line added after the start
    s['order'] = [t for t in s['order'] if checker.base_token(t) != token]
    checker._put_session(db, copy, None, s)
    view = checker.view(db, copy)['session']
    assert token in view['order']
    for t in view['order']:
        if t != token:
            mutate(db, copy, 'answer', token=t, found=(view['sections'].get(t) or {}).get('q', lines['figure']['quantity']))
    with pytest.raises(ValueError, match='Answer the skipped'):
        mutate(db, copy, 'finish', checked=True)
    mutate(db, copy, 'answer', token=token, found=lines['b']['quantity'])
    assert mutate(db, copy, 'finish', checked=True)['copy']['set_checked'] is True


def test_set_damaged_on_a_section_moves_the_line_by_delta_and_clamps_on_answer(coll, copy, lines, monkeypatch):
    db = coll.db
    a, b = lines['a'], lines['b']
    sections = [
        {'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, 'lines': {(a['item_id'], a['color_id']): 4}},
        {'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'}, 'lines': {(b['item_id'], b['color_id']): 2}},
    ]
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == 1 else None)
    s = start(db, copy)
    token = a['token'] + '@main'
    mutate(db, copy, 'answer', token=token, found=3)
    events_before = db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0]
    saved = mutate(db, copy, 'set_damaged', token=token, damaged=1)
    assert saved['session']['sections'][token]['damaged'] == 1
    assert line(db, a) == dict(missing=1, checked=1, damaged=1)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0] == events_before + 1
    mutate(db, copy, 'undo')
    assert 'damaged' not in checker.session(db, copy)['sections'][token]
    assert line(db, a) == dict(missing=1, checked=1, damaged=0)

    payload = dict(action='set_damaged', token=token, damaged=2, operation='retry-section-damaged', session=s['id'])
    checker.write(db, copy, payload)
    again = checker.write(db, copy, payload)
    assert again['session']['sections'][token]['damaged'] == 2
    assert line(db, a) == dict(missing=1, checked=1, damaged=2)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check' AND json_extract(new_value,'$.operation')='retry-section-damaged'").fetchone()[0] == 1
    for bad in (4, -1, True, 'one'):
        with pytest.raises(ValueError, match='within the parts found'):
            mutate(db, copy, 'set_damaged', token=token, damaged=bad)
    for bad_token in (a['token'], lines['figure']['token']):
        with pytest.raises(ValueError, match='Choose a part from this copy'):
            mutate(db, copy, 'set_damaged', token=bad_token, damaged=1)

    events_before = db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0]
    lowered = mutate(db, copy, 'answer', token=token, found=1)
    assert lowered['session']['sections'][token]['damaged'] == 1
    assert line(db, a) == dict(missing=3, checked=1, damaged=1)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0] == events_before + 1
    mutate(db, copy, 'undo')
    assert checker.session(db, copy)['sections'][token]['damaged'] == 2
    assert line(db, a) == dict(missing=1, checked=1, damaged=2)


def test_set_damaged_across_two_sections_and_restart_carry_over(coll, copy, lines):
    db = coll.db
    a = lines['a']
    start(db, copy)
    mutate(db, copy, 'set_damaged', token=a['token'] + '@main', damaged=1)
    mutate(db, copy, 'set_damaged', token=a['token'] + '@1', damaged=2)
    assert line(db, a)['damaged'] == 3
    mutate(db, copy, 'answer', token=a['token'] + '@main', found=0)
    assert line(db, a) == dict(missing=2, checked=0, damaged=2)
    mutate(db, copy, 'restart', order='section', model=1)
    s = checker.session(db, copy)
    assert s['sections'][a['token'] + '@main']['damaged'] == 0
    assert s['sections'][a['token'] + '@1']['damaged'] == 2


def test_a_start_hands_the_lines_damaged_pieces_to_its_sections(coll, copy, lines):
    db = coll.db
    a = lines['a']
    db.execute('UPDATE copy_part SET missing=0, damaged=3 WHERE id=?', (a['id'],))
    s = start(db, copy)
    assert s['sections'][a['token'] + '@main']['damaged'] == 2
    assert s['sections'][a['token'] + '@1']['damaged'] == 1
    mutate(db, copy, 'set_damaged', token=a['token'] + '@1', damaged=0)
    assert line(db, a)['damaged'] == 2                  # the line's damaged piece can be cleared again


def test_set_damaged_on_a_line_added_after_the_start_is_its_own_step(coll, copy, lines):
    db = coll.db
    s = start(db, copy)
    token = lines['b']['token']
    s['sections'] = {t: v for t, v in s['sections'].items() if checker.base_token(t) != token}
    s['order'] = [t for t in s['order'] if checker.base_token(t) != token]
    checker._put_session(db, copy, None, s)
    mutate(db, copy, 'set_damaged', token=token, damaged=1)
    assert line(db, lines['b'])['damaged'] == 1
    with pytest.raises(ValueError, match='Choose a part from this copy'):
        mutate(db, copy, 'set_damaged', token=lines['a']['token'], damaged=1)   # a split line is answered per section


def test_choices_counts_a_part_line_added_after_a_section_session_started(coll, copy, lines):
    db = coll.db
    s = start(db, copy)
    base = dict(db.execute('SELECT * FROM main.copy_part WHERE id=?', (lines['b']['id'],)).fetchone())
    real_cols = {r[1] for r in db.execute('PRAGMA main.table_info(copy_part)')} - {'id'}
    row = {k: base[k] for k in real_cols}
    other = db.execute('''SELECT c.id FROM main.color c
                          WHERE NOT EXISTS (SELECT 1 FROM main.copy_part p WHERE p.copy_id=? AND p.item_id=? AND p.color_id=c.id)
                          ORDER BY c.id=? DESC, c.id LIMIT 1''', (copy, lines['a']['item_id'], lines['b']['color_id'])).fetchone()
    if other:
        row.update(item_id=lines['a']['item_id'], color_id=other[0])
    else:
        pair_row = db.execute('''SELECT p.item_id, c.id FROM (SELECT DISTINCT item_id FROM main.copy_part) p, main.color c
                                 WHERE NOT EXISTS (SELECT 1 FROM main.copy_part x WHERE x.copy_id=? AND x.item_id=p.item_id AND x.color_id=c.id)
                                 LIMIT 1''', (copy,)).fetchone()
        row.update(item_id=pair_row[0], color_id=pair_row[1])
    row.update(is_spare=0, copy_figure_id=None, retired_at=None, quantity=1, missing=0, damaged=0, checked=0)
    cols = list(row)
    new_id = db.execute(f"INSERT INTO main.copy_part({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [row[k] for k in cols]).lastrowid
    for t in s['order']:
        mutate(db, copy, 'answer', token=t, found=s['sections'][t]['q'] if t in s['sections'] else lines['figure']['quantity'])
    entry = next(r for r in checker.choices(db) if r['copy']['id'] == copy)
    assert entry['total'] == len(s['order']) + 1 and entry['completed'] < entry['total']
    with pytest.raises(ValueError, match='Answer the skipped'):
        mutate(db, copy, 'finish', checked=True)
    mutate(db, copy, 'answer', token=f'p:{new_id}', found=1)
    entry = next(r for r in checker.choices(db) if r['copy']['id'] == copy)
    assert entry['completed'] == entry['total'] == len(s['order']) + 1
