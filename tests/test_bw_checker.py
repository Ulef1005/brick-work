"""Set Inspector on the 4.0 store (M.8d, issue #110): sessions on `part_check`, tokens by line id, receipts and Undo on `event`.

The fixture copy is a copy of `1000-1` (RICH in tests/app4.py): two required parts (3001 red x4, 3023 white x2), one spare part, and a
figure line (2 x fig-000004) with four own parts. Invented data, no network."""
import json
from pathlib import Path
import sqlite3
import uuid

from bs4 import BeautifulSoup
import pytest

from brickwork.core import checker, errors, undo
from brickwork.store4 import copies
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


def mutate(db, copy_id, action, figure=None, **values):
    """One checker request as the script sends it (a fresh operation id each time)."""
    s = checker.session(db, copy_id, figure)
    return checker.write(db, copy_id, dict(action=action, operation=uuid.uuid4().hex, session=s['id'] if s else None, **values), figure)


def start(db, copy_id, **values):
    mutate(db, copy_id, 'start', **values)
    return checker.view(db, copy_id)


def answer_all(db, copy_id, state):
    for r in state['rows']:
        if r['kind'] != 'spare':
            mutate(db, copy_id, 'answer', token=r['token'], found=r['quantity'])


def test_the_sequence_is_parts_then_figures_and_the_spare_is_asked_last(coll, copy):
    db = coll.db
    state = start(db, copy)
    kinds = {r['token']: r['kind'] for r in state['rows']}
    assert [kinds[t] for t in state['session']['order']] == ['part', 'part', 'figure']
    assert sorted(kinds.values()) == ['figure', 'part', 'part', 'spare']
    assert state['session']['spares'] is None and all(t.startswith(('p:', 'f:')) for t in state['session']['order'])
    # Legacy orders live in the order column; the spares answer is a column.
    row = db.execute('SELECT order_mode, spares, finished, copy_figure_id FROM part_check WHERE copy_id=?', (copy,)).fetchone()
    assert tuple(row) == ('inventory', None, 0, None)
    spare = next(r for r in state['rows'] if r['kind'] == 'spare')
    mutate(db, copy, 'spares', include=True)
    assert checker.session(db, copy)['order'][-1] == spare['token'] and checker.session(db, copy)['spares'] == 'yes'
    with pytest.raises(ValueError, match='already included'):
        mutate(db, copy, 'spares', include=True)


def test_an_answer_the_count_found_one_undo_and_a_retried_request(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    before = checker.snapshot(db, copy, [part['token']])
    saved = mutate(db, copy, 'answer', token=part['token'], found=3)
    assert saved['session']['misses'] == [part['token']] and saved['progress']['missing'] == 1
    row = next(r for r in saved['rows'] if r['token'] == part['token'])
    assert (row['missing'], row['checked'], row['damaged']) == (1, 1, 0)
    payload = dict(action='found_one', token=part['token'], operation='retry-1', session=saved['session']['id'])
    checker.write(db, copy, payload)
    again = checker.write(db, copy, payload)                                    # the same operation id: the first answer, not a second
    assert next(r for r in again['rows'] if r['token'] == part['token'])['missing'] == 0
    assert again['session']['misses'] == []                                     # found in full: the part leaves Missing so far (#383)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check' AND json_extract(new_value,'$.operation')='retry-1'").fetchone()[0] == 1
    mutate(db, copy, 'undo')
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert checker.session(db, copy)['misses'] == [part['token']]               # Undo brings the entry back (#383)
    mutate(db, copy, 'undo')
    assert checker.snapshot(db, copy, [part['token']]) == before
    undone = db.execute("SELECT count(*) FROM event_undo u JOIN event e ON e.id=u.event_id WHERE e.entity_kind='part_check'").fetchone()[0]
    assert undone == 2


def test_a_part_found_in_full_outside_the_check_leaves_missing_so_far_too(coll, copy):
    """Found 1 on the copy page lowers the count without touching the session; the list must not keep a part with 0 missing (#383)."""
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mutate(db, copy, 'answer', token=part['token'], found=3)
    assert checker.view(db, copy)['session']['misses'] == [part['token']]
    checker.found_one(db, copy, part['token'])                                  # the last missing piece, from the set page's card
    assert next(r for r in checker.view(db, copy)['rows'] if r['token'] == part['token'])['missing'] == 0
    assert checker.view(db, copy)['session']['misses'] == []
    assert mutate(db, copy, 'answer', token=part['token'], found=2)['session']['misses'] == [part['token']]   # missing again: back on the list


def test_an_undo_is_retried_without_undoing_a_second_step(coll, copy):
    db = coll.db
    state = start(db, copy)
    first, second = state['session']['order'][:2]
    mutate(db, copy, 'answer', token=first, found=1)
    mutate(db, copy, 'answer', token=second, found=1)
    payload = dict(action='undo', operation='undo-retry', session=checker.session(db, copy)['id'])
    checker.write(db, copy, payload)
    checker.write(db, copy, payload)
    assert checker.session(db, copy)['answers'] == {first: 'answered'}


@pytest.mark.parametrize('source', ['derived', 'manual'])
def test_finish_needs_every_answer_and_leaves_spares_and_manual_completeness(coll, copy, source):
    db = coll.db
    coll.sql('UPDATE copy SET completeness_source=?, completeness=? WHERE id=?', (source, 'sealed' if source == 'manual' else 'incomplete', copy))
    state = start(db, copy)
    with pytest.raises(ValueError, match='Answer the skipped'):
        mutate(db, copy, 'finish', checked=True)
    answer_all(db, copy, state)
    mutate(db, copy, 'spares', include=True)
    spare = next(r for r in state['rows'] if r['kind'] == 'spare')
    mutate(db, copy, 'answer', token=spare['token'], found=0)                      # a missing spare never counts
    done = mutate(db, copy, 'finish', checked=True)
    assert done['copy']['set_checked'] is True
    assert done['copy']['completeness'] == ('complete' if source == 'derived' else 'sealed')
    mutate(db, copy, 'undo')
    assert not checker.session(db, copy)['finished'] and not checker.checked(db, copy)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    mutate(db, copy, 'answer', token=figure['token'], found=0)                      # both figures missing: the set is incomplete
    done = mutate(db, copy, 'finish', checked=True)
    assert done['copy']['completeness'] == ('incomplete' if source == 'derived' else 'sealed')


def test_skip_back_next_select_and_a_failed_receipt_rolls_everything_back(coll, copy):
    db = coll.db
    state = start(db, copy)
    token = state['session']['order'][0]
    assert mutate(db, copy, 'skip', token=token)['session']['answers'][token] == 'skipped'
    assert mutate(db, copy, 'back')['session']['cursor'] == 0
    assert mutate(db, copy, 'next')['session']['cursor'] == 1
    assert mutate(db, copy, 'select', token=token)['session']['cursor'] == 0
    old = checker.snapshot(db, copy, [token])
    db.execute("CREATE TRIGGER reject_checker_event BEFORE INSERT ON event WHEN new.entity_kind='part_check' BEGIN SELECT RAISE(ABORT,'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        mutate(db, copy, 'answer', token=token, found=0)
    assert checker.snapshot(db, copy, [token]) == old
    db.execute('DROP TRIGGER reject_checker_event')


def test_bounds_undo_conflict_and_an_archived_copy(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = state['rows'][0]
    for found in (-1, part['quantity'] + 1, True, 'two'):
        with pytest.raises(ValueError, match='within the required quantity'):
            mutate(db, copy, 'answer', token=part['token'], found=found)
    with pytest.raises(ValueError, match='Choose a part from this copy'):
        mutate(db, copy, 'answer', token='p:9999', found=0)
    mutate(db, copy, 'answer', token=part['token'], found=0)
    coll.sql('UPDATE copy_part SET missing=0 WHERE id=?', (part['id'],))
    with pytest.raises(ValueError, match='elsewhere'):
        mutate(db, copy, 'undo')                                                    # the answer changed since: Undo refuses
    assert db.execute('SELECT count(*) FROM event_undo').fetchone()[0] == 0
    coll.sql("UPDATE copy SET archived_at='2026-10-13T00:00:00.000Z'")
    with pytest.raises(ValueError, match='no longer'):
        checker.view(db, copy)
    assert checker.choices(db) == []


def test_count_bounds_are_the_tables_own(coll, copy):
    """Invariant 10: each count on its own, 0 to the quantity (the table refuses anything else)."""
    db = coll.db
    part = db.execute('SELECT id,quantity FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0', (copy,)).fetchone()
    for column in ('missing', 'damaged'):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f'UPDATE copy_part SET {column}=? WHERE id=?', (part['quantity'] + 1, part['id']))
    db.execute('UPDATE copy_part SET missing=?, damaged=? WHERE id=?', (part['quantity'], part['quantity'], part['id']))   # not summed: each on its own
    db.rollback()


def test_a_stale_session_cannot_undo_a_new_check(coll, copy):
    db = coll.db
    start(db, copy)
    old = checker.session(db, copy)['id']
    mutate(db, copy, 'finish', checked=False)
    current = start(db, copy)['session']['id']
    assert current != old
    with pytest.raises(ValueError, match='check changed'):
        checker.write(db, copy, dict(action='undo', session=old, operation='stale-undo'))
    assert checker.session(db, copy)['id'] == current
    with pytest.raises(ValueError, match='check changed'):
        checker.write(db, copy, dict(action='restart', session='stale', operation='stale-restart'))


@pytest.mark.parametrize('initial', [False, True])
@pytest.mark.parametrize('finish_checked', [False, True])
def test_finish_flag_receipt_and_undo(coll, copy, initial, finish_checked):
    db = coll.db
    state = start(db, copy)
    flag = checker.checked_flag(db)
    assert flag and db.execute('SELECT system FROM flag WHERE id=?', (flag,)).fetchone()[0] == 1
    if initial:
        coll.tag('copy', copy, flag)
    answer_all(db, copy, state)
    before = checker.snapshot(db, copy)
    done = mutate(db, copy, 'finish', checked=finish_checked)
    assert done['copy']['set_checked'] is finish_checked
    event = db.execute('SELECT old_value, new_value FROM event WHERE id=?', (checker.session(db, copy)['undo'][-1],)).fetchone()
    assert (json.loads(event[0])['checked_flag'] is True) is initial and (json.loads(event[1])['checked_flag'] is True) is finish_checked
    mutate(db, copy, 'undo')
    assert checker.snapshot(db, copy) == before and checker.checked(db, copy) is initial
    assert db.execute("SELECT count(*) FROM flag WHERE kind='status' AND name='Set is checked'").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='flag' AND entity_id=?", (flag,)).fetchone()[0] == 1       # created once, audited once


def test_the_flag_is_made_on_the_first_write_not_on_a_read(coll, copy):
    db = coll.db
    checker.view(db, copy)
    assert checker.checked_flag(db) is None and db.execute('SELECT count(*) FROM flag').fetchone()[0] == 0
    db.execute("CREATE TRIGGER reject_creation BEFORE INSERT ON event WHEN new.entity_kind='part_check' BEGIN SELECT RAISE(ABORT,'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        mutate(db, copy, 'start')
    assert checker.checked_flag(db) is None and checker.session(db, copy) is None        # the flag rolled back with the receipt


def test_a_figure_is_checked_by_its_line_and_counts_on_the_figure_not_the_set(coll, copy):
    db = coll.db
    figure = db.execute('SELECT id FROM copy_figure WHERE copy_id=?', (copy,)).fetchone()[0]
    view = checker.figure_view(db, copy, figure)
    assert view['figure']['id'] == figure and len(view['rows']) == 4 and {r['kind'] for r in view['rows']} == {'part'}
    mutate(db, copy, 'start', figure=figure, order='largest')
    state = checker.figure_view(db, copy, figure)
    assert state['session']['sort'] == 'largest' and len(state['session']['order']) == 4
    head = state['rows'][0]
    before = db.execute('SELECT completeness, updated_at FROM copy WHERE id=?', (copy,)).fetchone()
    mutate(db, copy, 'answer', figure=figure, token=head['token'], found=0)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (head['id'],)).fetchone()[0] == head['quantity']
    assert tuple(db.execute('SELECT completeness, updated_at FROM copy WHERE id=?', (copy,)).fetchone()) == tuple(before)    # the set is unchanged
    assert not checker.checked(db, copy) and checker.session(db, copy) is None                                           # the set has its own session
    done = mutate(db, copy, 'finish', figure=figure)
    assert done['session']['finished']
    assert db.execute("SELECT entity_id FROM event WHERE entity_kind='part_check' ORDER BY id DESC LIMIT 1").fetchone()[0] == f'{copy}:fig:{figure}'
    with pytest.raises(ValueError, match='not in this copy'):
        checker.figure_view(db, copy, 999)
    mutate(db, copy, 'undo', figure=figure)
    assert not checker.session(db, copy, figure)['finished']


def test_a_retired_line_leaves_the_check_and_a_returning_line_keeps_its_answer(coll, copy):
    """Design 4.4: an in-place switch retires a line and re-activates the same row; a check keeps its answers by line id."""
    db = coll.db
    state = start(db, copy)
    first = state['session']['order'][0]
    mutate(db, copy, 'answer', token=first, found=1)
    coll.sql('UPDATE copy_part SET retired_at=? WHERE id=?', ('2026-10-27T00:00:00.000Z', int(first[2:])))
    view = checker.view(db, copy)
    assert first not in view['session']['order'] and first not in view['session']['answers'] and view['session']['cursor'] == 0
    assert all(r['token'] != first for r in view['rows'])
    coll.sql('UPDATE copy_part SET retired_at=NULL WHERE id=?', (int(first[2:]),))
    view = checker.view(db, copy)
    assert first in view['session']['order'] and view['session']['answers'][first] == 'answered'


def test_a_switched_copy_keeps_its_session_and_walks_the_new_lines(coll):
    """The real in-place switch (design 4.4): lines keep their ids, so a check in progress keeps its answers; a retired line leaves the walk and
    a line the new list added joins it, so the check can still be finished."""
    db = coll.db
    copy = coll.add_copy('2070-1', version=1)
    state = start(db, copy)
    first, second, third = state['session']['order']
    for token in (first, second):
        mutate(db, copy, 'answer', token=token, found=0)
    copies.switch_part_list(db, copy, {'source': 'rebrickable', 'version': 2}, via='cli')
    db.commit()
    live = {f"p:{r[0]}" for r in db.execute('SELECT id FROM copy_part WHERE copy_id=? AND retired_at IS NULL', (copy,))}
    assert third not in live and {first, second} <= live and len(live) == 4                    # one line retired, two new
    view = checker.view(db, copy)
    assert view['session']['answers'] == {first: 'answered', second: 'answered'}
    assert view['session']['order'][:2] == [first, second] and set(view['session']['order']) == live
    new = [t for t in view['session']['order'] if t not in (first, second)]
    for token in new:
        mutate(db, copy, 'answer', token=token, found=1)
    assert mutate(db, copy, 'finish', checked=False)['session']['finished']
    figure_free = [r for r in checker.rows(db, copy, decorate=False) if r['kind'] != 'spare']
    assert len(figure_free) == 4


def test_a_copy_without_spares_has_no_spare_step(coll):
    db = coll.db
    copy = coll.add_copy('2070-1')
    state = start(db, copy)
    assert 'spare' not in {r['kind'] for r in state['rows']}
    with pytest.raises(ValueError, match='no spare parts'):
        mutate(db, copy, 'spares', include=False)


def test_a_listed_miss_keeps_its_place_in_missing_so_far(coll, copy):
    # #213: Found 1 on an entry of the sidebar moved it to the top of the list; a part already listed keeps its place.
    db = coll.db
    state = start(db, copy)
    first, second = [r for r in state['rows'] if r['kind'] == 'part' and (r['quantity'] or 0) >= 2][:2]
    mutate(db, copy, 'answer', token=first['token'], found=0)
    saved = mutate(db, copy, 'answer', token=second['token'], found=0)
    assert saved['session']['misses'] == [second['token'], first['token']]   # a new miss goes on top
    again = mutate(db, copy, 'found_one', token=first['token'])
    assert next(r for r in again['rows'] if r['token'] == first['token'])['missing'] == first['quantity'] - 1
    assert again['session']['misses'] == [second['token'], first['token']]


def test_normalise_drops_spare_answers_and_misses_until_yes():
    s = dict(order=['p:1', 'p:2'], cursor=2, answers={'p:1': 'answered', 'p:2': 'answered'}, misses=['p:2', 'p:1'], spares=None)
    kinds = {'p:1': 'part', 'p:2': 'spare', 'p:9': 'part'}
    assert checker.normalise(dict(s), kinds) == dict(order=['p:1', 'p:9'], cursor=1, answers={'p:1': 'answered'}, misses=['p:1'], spares=None, sort='inventory')     # p:9 is new
    kept = checker.normalise(dict(s, spares='yes'), kinds)
    assert kept['order'] == ['p:1', 'p:2', 'p:9'] and kept['misses'] == ['p:2', 'p:1']


def test_a_big_copy_saves_and_chooses_in_a_fixed_number_of_queries(coll, copy, monkeypatch):
    db = coll.db
    red = coll.colour('4')
    for n in range(150):
        item = coll.local('part', f'Bulk part {n}', born_key=f'bulk{n}')
        coll.sql('INSERT INTO copy_part(copy_id,item_id,color_id,is_spare,quantity) VALUES(?,?,?,0,1)', (copy, item, red))
    total = db.execute('SELECT count(*) FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0', (copy,)).fetchone()[0]
    assert total == 152
    import brickwork.core.collection as collection
    calls, original = [], collection.decorate
    monkeypatch.setattr(collection, 'decorate', lambda *args, **kw: calls.append(len(args[1])) or original(*args, **kw))
    started = checker.write(db, copy, dict(action='start', operation='large-start'))
    assert started['partial'] and sum(started['progress'].values()) == total + 1 and started['rows'] == []
    assert checker.write(db, copy, dict(action='start', operation='large-start'))['partial']       # a retry
    token = checker.session(db, copy)['order'][0]
    payload = dict(action='answer', token=token, found=0, operation='large-save', session=started['session']['id'])
    for _ in range(2):
        result = checker.write(db, copy, payload)
        assert len(result['rows']) == 1 and 'image' not in result['rows'][0]
    assert max(calls, default=0) <= 1                                                   # only the answered row is ever decorated
    statements = []
    db.set_trace_callback(statements.append)
    checker.choices(db)
    db.set_trace_callback(None)
    assert len(statements) < 20


def test_the_chooser_counts_progress_by_line_and_sorts_in_progress_first(coll, copy):
    db = coll.db
    other = coll.add_copy('1000-1')
    state = start(db, copy)
    required = [r for r in state['rows'] if r['kind'] != 'spare']
    mutate(db, copy, 'answer', token=required[0]['token'], found=required[0]['quantity'])
    mutate(db, copy, 'skip', token=required[1]['token'])
    choices = checker.choices(db)
    assert [c['copy']['id'] for c in choices] == [copy, other]
    active = choices[0]
    assert (active['completed'], active['total'], active['entries'], active['parts']) == (1, 3, 4, 2)
    assert active['copy']['label'] == 'Set 1' and choices[1]['copy']['label'] == 'Set 2' and active['copy']['set_no'] == '1000-1'
    coll.sql("UPDATE copy_figure SET retired_at='2026-10-27T00:00:00.000Z' WHERE copy_id=?", (copy,))      # a retired line is no line
    assert [(c['completed'], c['total']) for c in checker.choices(db) if c['copy']['id'] == copy] == [(1, 2)]


def test_undo_is_registered_for_a_check_event_and_a_second_undo_does_nothing(coll, copy):
    db = coll.db
    state = start(db, copy)
    mutate(db, copy, 'answer', token=state['session']['order'][0], found=0)
    event = checker.session(db, copy)['undo'][-1]
    assert ('part_check', 'save') in undo.REGISTRY
    assert undo.undo_event(db, event)['already_undone'] is False
    assert undo.undo_event(db, event)['already_undone'] is True


# ---------- the screens ----------

def page(client, route):
    response = client.get(route)
    assert response.status_code == 200, response.text[-400:]
    return BeautifulSoup(response.text, 'html.parser')


def json_state(soup):
    return json.loads(soup.select_one('script[data-check-state]').text)


def test_the_chooser_and_the_copy_landing(coll, copy, client):
    token = csrf(client)
    soup = page(client, '/workbench/check-parts')
    root = soup.select_one('#bw-check-choices')
    assert root.h1.text == '0 checks in progress, 1 set not checked'
    row = root.select_one('[data-list-row]')
    assert row['href'] == f'/workbench/check-parts/{copy}' and row['data-number'] == '1000-1' and row['data-state'] == 'unchecked'
    assert row.select_one('.check-choice-meta>.mono').text == '2 parts'
    assert 'Start a check' in client.get(f'/workbench/check-parts/{copy}').text
    started = client.post(f'/workbench/check-parts/{copy}', data={'csrf_token': token, 'action': 'start', 'order': 'largest'})
    assert started.status_code == 302 and started.location.endswith(f'/{copy}?run=1')
    landing = page(client, f'/workbench/check-parts/{copy}')
    box = landing.select_one('#bw-checker')
    assert box['data-landing'] == 'true' and box.select_one('[data-start] [data-resume]')['href'].endswith('?run=1')
    assert box.select_one('[data-check-body]').has_attr('hidden') and 'Minifigures follow the required parts.' in box.text
    assert [i['value'] for i in box.select('input[name=order]')] == ['inventory', 'colour', 'largest', 'group']
    assert box.select_one('input[name=order][checked]')['value'] == 'largest'
    assert box.select_one('.check-saved').text.startswith('Saved ') and '0 of 3 entries done' in box.select_one('.check-saved').text
    assert box.find('a', string='Back to the set')['href'].endswith(f'?copy={copy}')
    assert box['data-endpoint'] == f'/workbench/check-parts/{copy}'
    progress = page(client, '/workbench/check-parts')
    assert progress.select_one('#bw-check-choices h1').text == '1 check in progress, 0 sets not checked'
    assert progress.select_one('[data-copy-section="progress"] [role=img]')['aria-label'] == '0 of 3 checked'
    running = page(client, f'/workbench/check-parts/{copy}?run=1')
    assert running.select_one('#bw-checker')['data-landing'] == 'false' and not running.select_one('[data-start]')
    assert running.select_one('[data-copy-status]').has_attr('hidden')
    assert json_state(running)['session']['sort'] == 'largest'
    assert json_state(running)['copy']['condition'] == 'used'


def test_the_script_posts_answers_and_gets_the_changed_rows_back(coll, copy, client):
    token = csrf(client)
    url = f'/workbench/check-parts/{copy}'
    client.post(url, data={'csrf_token': token, 'action': 'start'})
    state = json_state(page(client, url + '?run=1'))
    row = state['rows'][0]
    payload = dict(action='answer', operation='api-answer', session=state['session']['id'], token=row['token'], found=0)
    assert client.post(url, json={**payload, 'csrf_token': token}, headers={'Origin': 'https://other.invalid'}).status_code == 403
    assert client.post(url, json={**payload, 'csrf_token': 'wrong'}).status_code == 400
    assert coll.db.execute('SELECT count(*) FROM event WHERE entity_kind=?', ('part_check',)).fetchone()[0] == 1          # only the start so far
    done = client.post(url, json={**payload, 'csrf_token': token})
    assert done.status_code == 200 and done.headers['Cache-Control'] == 'no-store'
    assert done.json['state']['session']['misses'] == [row['token']] and [r['token'] for r in done.json['state']['rows']] == [row['token']]
    undone = client.post(url, json=dict(action='undo', operation='api-undo', session=state['session']['id'], csrf_token=token))
    assert undone.status_code == 200 and undone.json['state']['rows'][0]['missing'] == 0
    failed = client.post(url, json=dict(action='answer', operation='api-bad', session='stale', token=row['token'], found=0, csrf_token=token))
    assert failed.status_code == 409 and 'changed' in failed.json['error']
    assert client.get('/workbench/check-parts/absent').status_code == 404
    assert client.post(url, data={'csrf_token': token, 'action': 'answer'}).status_code == 400            # a plain form may only start or restart


def test_a_person_who_is_not_logged_in_is_sent_to_log_in(coll, copy, app4):
    anonymous = app4.test_client()
    assert anonymous.get('/workbench/check-parts').status_code == 302
    assert anonymous.post(f'/workbench/check-parts/{copy}', json={}).status_code == 302


def test_the_figure_screens_and_their_routes(coll, copy, client):
    token = csrf(client)
    figure = coll.db.execute('SELECT id FROM copy_figure WHERE copy_id=?', (copy,)).fetchone()[0]
    url = f'/workbench/check-parts/{copy}/figure/{figure}'
    html = client.get(url)
    assert html.status_code == 200 and 'Check figure parts' in html.text
    assert client.get(f'/workbench/check-parts/{copy}/figure/999').status_code == 404
    assert client.get(f'/workbench/check-parts/{copy}/figure/x').status_code == 404
    started = client.post(url, data={'csrf_token': token, 'action': 'start'})
    assert started.status_code == 302 and started.location.endswith(url)
    box = page(client, url).select_one('#bw-checker')
    assert box['data-endpoint'] == url and box['data-done-url'] == f'/collection/item/{coll.item("sets", "1000-1")}?copy={copy}&inventory=figures'
    set_page = page(client, f'/workbench/check-parts/{copy}')
    assert set_page.select_one('#bw-checker')['data-figure-url'] == f'/workbench/check-parts/{copy}/figure/0'
    assert [r['id'] for r in json_state(page(client, f'/workbench/check-parts/{copy}'))['rows'] if r['kind'] == 'figure'] == [figure]


def test_saved_time_is_optional_on_the_start_card(coll, copy, client, monkeypatch):
    db = coll.db
    start(db, copy)
    state = checker.view(db, copy)
    for saved_at, expected in ((None, None), ('2020-10-16T14:20:00.000Z', '16 Oct 2020, 14:20 UTC')):
        monkeypatch.setattr(checker, 'view', lambda *args, state=dict(state, saved_at=saved_at): state)
        text = page(client, f'/workbench/check-parts/{copy}').select_one('.check-saved').text
        assert (f'Saved {expected}' in text) if expected else ('Saved' not in text)


def test_the_start_form_shows_by_section_only_with_section_model(coll, copy, client, monkeypatch):
    state = checker.view(coll.db, copy)
    monkeypatch.setattr(checker, 'view', lambda *args, **kw: dict(state, section_model=None))
    without = page(client, f'/workbench/check-parts/{copy}')
    assert [i['value'] for i in without.select('input[name=order]')] == ['inventory', 'colour', 'largest', 'group']
    assert without.select_one('input[name=model]') is None
    monkeypatch.setattr(checker, 'view', lambda *args, **kw: dict(state, section_model={'id': 42}))
    with_model = page(client, f'/workbench/check-parts/{copy}')
    assert [i['value'] for i in with_model.select('input[name=order]')] == ['inventory', 'colour', 'largest', 'group', 'section']
    assert with_model.select_one('input[name=model]')['value'] == '42'


def test_there_is_a_message_when_no_copies_are_left(coll, copy, client):
    coll.sql("UPDATE copy SET archived_at='2026-10-16T00:00:00.000Z'")
    soup = page(client, '/workbench/check-parts')
    assert 'No copies to check yet.' in soup.select_one('main').text and not soup.select('[data-list-row]')


def test_the_checked_status_decides_the_chooser_section(coll, copy, client):
    db = coll.db
    state = start(db, copy)
    answer_all(db, copy, state)
    mutate(db, copy, 'finish', checked=True)
    soup = page(client, '/workbench/check-parts')
    row = soup.select_one('[data-list-row]')
    assert row['data-checked'] == 'true' and row['data-state'] == 'checked' and row.has_attr('hidden')
    assert soup.select_one('[data-filter] option[selected]')['value'] == 'unchecked'
    assert soup.select_one('[data-check-sort] option')['value'] == 'largest'
    assert soup.select_one('[data-check-all-fallback]') is not None


def mark_missing(db, copy_id, token, missing):
    checker.mark(db, copy_id, [(token, dict(missing=missing))])


def test_a_missing_only_run_walks_the_missing_parts_and_keeps_every_other_answer(coll, copy):
    db = coll.db
    state = start(db, copy)
    answer_all(db, copy, state)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    other = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 2)
    mark_missing(db, copy, part['token'], 3)
    with pytest.raises(ValueError, match='Choose what to check'):
        mutate(db, copy, 'restart', scope='nothing')
    mutate(db, copy, 'restart', scope='missing')
    s = checker.session(db, copy)
    assert s['order'] == [part['token']] and s['scope'] == 'missing' and s['spares'] == 'no' and s['misses'] == []
    assert s['answers'][other['token']] == 'answered' and part['token'] not in s['answers']        # the others keep theirs
    assert checker.view(db, copy)['session']['order'] == [part['token']]                          # nothing joins a chosen walk
    saved = mutate(db, copy, 'answer', token=part['token'], found=2)
    assert saved['progress'] == dict(found=0, missing=1, skipped=0, remaining=0)                  # counts are the walked parts only
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1   # #1682: 3 missing minus 2 found
    done = mutate(db, copy, 'finish', checked=False)
    assert done['session']['finished'] and done['session']['scope'] == 'missing'
    # a plain start after it is a whole-set check again
    assert checker.view(db, copy)['session']['finished']
    again = start(db, copy)
    assert again['session']['scope'] is None and len(again['session']['order']) == 3


def test_a_missing_only_start_with_nothing_missing_is_refused_and_replaces_a_running_check(coll, copy):
    db = coll.db
    state = start(db, copy)
    with pytest.raises(ValueError, match='No part is missing'):
        mutate(db, copy, 'restart', scope='missing')
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    before = checker.session(db, copy)['id']
    assert checker.write(db, copy, dict(action='start', operation=uuid.uuid4().hex))['session']['id'] == before      # a repeat of the same start changes nothing
    saved = checker.write(db, copy, dict(action='start', scope='missing', operation=uuid.uuid4().hex))
    assert saved['session']['id'] != before and saved['session']['scope'] == 'missing'
    mutate(db, copy, 'undo')
    assert checker.session(db, copy)['id'] == before                                              # Undo brings the earlier check back


def test_skipped_parts_are_walked_again_and_found_one_still_reaches_the_misses(coll, copy):
    db = coll.db
    state = start(db, copy)
    parts = [r for r in state['rows'] if r['kind'] == 'part']
    mutate(db, copy, 'answer', token=parts[0]['token'], found=0)
    mutate(db, copy, 'skip', token=parts[1]['token'])
    mutate(db, copy, 'skip', token=next(r['token'] for r in state['rows'] if r['kind'] == 'figure'))
    with pytest.raises(ValueError, match='Choose skipped parts'):
        mutate(db, copy, 'recheck', tokens=[parts[0]['token']])
    saved = mutate(db, copy, 'recheck', tokens=[parts[1]['token']])
    assert saved['session']['order'] == [parts[1]['token']] and saved['session']['scope'] == 'skipped' and saved['session']['cursor'] == 0
    assert saved['session']['answers'][parts[0]['token']] == 'answered'                          # the others keep their answers
    mutate(db, copy, 'found_one', token=parts[0]['token'])                                         # a miss outside the narrowed walk
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (parts[0]['id'],)).fetchone()[0] == parts[0]['quantity'] - 1
    mutate(db, copy, 'answer', token=parts[1]['token'], found=parts[1]['quantity'])
    everything = mutate(db, copy, 'recheck')
    assert everything['session']['order'] == [next(r['token'] for r in state['rows'] if r['kind'] == 'figure')]
    mutate(db, copy, 'undo')
    assert checker.session(db, copy)['order'] == [parts[1]['token']]
    answered = mutate(db, copy, 'answer', token=parts[1]['token'], found=parts[1]['quantity'])
    with pytest.raises(ValueError, match='Nothing is skipped|Choose skipped'):
        mutate(db, copy, 'recheck', tokens=[parts[1]['token']])
    assert answered['session']['answers'][parts[1]['token']] == 'answered'


def test_a_missing_only_run_stays_one_through_a_skipped_walk_and_counts_its_members(coll, copy):
    db = coll.db
    state = start(db, copy)
    answer_all(db, copy, state)
    parts = [r for r in state['rows'] if r['kind'] == 'part']
    for r in parts:
        mark_missing(db, copy, r['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=parts[0]['token'], found=0)
    mutate(db, copy, 'skip', token=parts[1]['token'])
    saved = mutate(db, copy, 'recheck')
    assert saved['session']['scope'] == 'missing' and saved['session']['order'] == [parts[1]['token']]
    assert saved['progress'] == dict(found=0, missing=1, skipped=1, remaining=0)                  # both walked parts still count
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (parts[0]['id'],)).fetchone()[0] == 1   # #1682: found 0 leaves missing at 1
    assert checker.view(db, copy)['session']['members'] == [parts[0]['token'], parts[1]['token']]


def test_review_of_a_part_outside_a_narrowed_walk_joins_the_walk(coll, copy):
    db = coll.db
    state = start(db, copy)
    parts = [r for r in state['rows'] if r['kind'] == 'part']
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    mutate(db, copy, 'answer', token=parts[0]['token'], found=parts[0]['quantity'])
    mutate(db, copy, 'skip', token=parts[1]['token'])
    mutate(db, copy, 'skip', token=figure['token'])
    mutate(db, copy, 'recheck', tokens=[parts[1]['token']])
    saved = mutate(db, copy, 'select', token=figure['token'])
    assert saved['session']['order'] == [parts[1]['token'], figure['token']] and saved['session']['cursor'] == 1
    spare = next(r for r in state['rows'] if r['kind'] == 'spare')
    with pytest.raises(ValueError, match='Choose a part'):
        mutate(db, copy, 'select', token=spare['token'])                                          # spares stay out until asked for


def test_a_plain_start_resumes_a_skipped_walk_and_only_a_named_scope_replaces_it(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part')
    mutate(db, copy, 'skip', token=part['token'])
    mutate(db, copy, 'recheck')
    running = checker.session(db, copy)
    assert running['scope'] == 'skipped'
    resumed = checker.write(db, copy, dict(action='start', operation=uuid.uuid4().hex))
    assert resumed['session']['id'] == running['id'] and resumed['session']['scope'] == 'skipped'          # a reload does not lose it
    replaced = checker.write(db, copy, dict(action='start', scope='all', operation=uuid.uuid4().hex))
    assert replaced['session']['id'] != running['id'] and replaced['session']['scope'] is None


def test_found_one_outside_a_check_lowers_the_missing_count_with_an_undo(coll, copy, client):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 2)
    token = csrf(client)
    url = '/collection/save/found-one'
    done = client.post(url, json=dict(copy_id=copy, token=part['token'], csrf_token=token))
    assert done.status_code == 200 and done.json['message'] == 'Found 1'
    assert db.execute('SELECT missing,checked FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    client.post('/collection/save/undo', json=dict(event_id=done.json['event_id'], csrf_token=token))
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 2
    mark_missing(db, copy, part['token'], 0)
    refused = client.post(url, json=dict(copy_id=copy, token=part['token'], csrf_token=token))
    assert refused.status_code == 400 and 'not missing' in refused.json['message']
    assert client.post(url, json=dict(copy_id=copy, token='x:1', csrf_token=token)).status_code == 400


def test_a_retried_found_one_does_not_lower_the_count_twice(coll, copy, client):
    """#1209: the caller names the missing count it saw; the same call sent again finds another count and changes nothing."""
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 3)
    token = csrf(client)
    url = '/collection/save/found-one'
    body = dict(copy_id=copy, token=part['token'], missing=3, csrf_token=token)
    assert client.post(url, json=body).status_code == 200
    retried = client.post(url, json=body)
    assert retried.status_code == 400 and 'reload' in retried.json['message']
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 2
    with pytest.raises(errors.ValidationFailed):
        checker.found_one(db, copy, part['token'], 3)
    for bad in (True, '2', 2.0, -1):                                           # #1209: the count must be a real non-negative int
        with pytest.raises(errors.ValidationFailed, match='reload'):
            checker.found_one(db, copy, part['token'], bad)
    checker.found_one(db, copy, part['token'], 2)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    mark_missing(db, copy, part['token'], 2)
    checker.found_one(db, copy, part['token'])                                  # no count: as before
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1


def test_the_set_page_offers_found_one_and_check_missing_only_for_a_copy_with_missing_parts(coll, copy, client):
    db = coll.db
    state = start(db, copy)
    item = db.execute('SELECT item_id FROM copy WHERE id=?', (copy,)).fetchone()[0]
    url = f'/collection/item/{item}?copy={copy}'
    html = client.get(url).get_data(as_text=True)
    assert 'Check missing only' not in html and 'data-bc-found-one' not in html
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 2)
    html = client.get(url).get_data(as_text=True)
    assert html.count('data-bc-found-one') == 1 and 'Check missing only' in html and 'name="scope" value="missing"' in html
    token = csrf(client)
    started = client.post(f'/workbench/check-parts/{copy}', data={'csrf_token': token, 'action': 'start', 'scope': 'missing'})
    assert started.status_code == 302 and checker.session(db, copy)['scope'] == 'missing'


def test_checker_runtime():
    import shutil
    import subprocess
    from tests import rendered
    rendered.need_node()
    subprocess.run([shutil.which('node'), str(Path(__file__).with_name('toni_bw_checker_runtime.cjs'))], check=True, capture_output=True, text=True)


# ---------- the style sheet's contracts (files only) ----------

def test_chooser_compact_styles():
    css = (ROOT / 'static/web/toni/bw-checker.css').read_text()
    assert '#bw-check-choices .check-copy .check-picture { width:56px;height:56px;' in css
    assert '#bw-check-choices .check-copy>div:nth-child(2) { min-width:0; }' in css
    assert 'border-top:.5px solid var(--tw-divider);border-radius:0;min-height:89px' in css
    assert '[data-status="complete"]' in css and '[data-status="incomplete"]' in css and '[data-status="sealed"]' in css
    shared = (ROOT / 'static/web/toni/bw-collection.css').read_text()
    assert ':is(#bw-collection,#bw-planning,#bw-check-choices) .bc-toolbar { display:grid;grid-template-columns:minmax(0,1fr) 44px 44px;' in shared


def test_chooser_phone_status_stacks_below_full_identity():
    import re
    css = (ROOT / 'static/web/toni/bw-checker.css').read_text()
    phone = css.split('@media(width < 480px) {', 1)[1].rsplit('}', 1)[0]
    assert '#bw-check-choices .check-copy { flex-wrap:wrap; }' in phone
    assert '#bw-check-choices .check-copy>div:nth-child(2) { flex:1 1 calc(100% - 68px);text-wrap:balance; }' in phone
    assert '#bw-check-choices .check-copy>.check-choice-meta { flex-basis:calc(100% - 68px);margin-left:68px;text-align:left;justify-items:start; }' in phone
    for rule in re.findall(r'[^{}]*>span\.mono\s*\{([^{}]*)\}', css):
        assert not re.search(r'white-space\s*:\s*nowrap|overflow\s*:\s*hidden|text-overflow\s*:\s*ellipsis', rule)
    assert not re.search(r'\border\s*:|display\s*:\s*contents', phone)


def test_saved_group_mode(coll, copy, client):
    db = coll.db
    coll.sql("UPDATE item SET category_name='Tiles' WHERE id IN (SELECT item_id FROM copy_part WHERE copy_id=? AND quantity=4)", (copy,))
    coll.sql("UPDATE item SET category_name='Bricks' WHERE id IN (SELECT item_id FROM copy_part WHERE copy_id=? AND quantity=2)", (copy,))
    state = start(db, copy, order='group')
    by_token = {r['token']: r for r in state['rows']}
    assert [by_token[t]['kind'] for t in state['session']['order']] == ['part', 'part', 'figure']
    assert [by_token[t]['category'] for t in state['session']['order'][:2]] == ['Bricks', 'Tiles']
    for r in state['rows']:
        assert isinstance(r['group_order'], int)
    view = checker.view(db, copy)
    assert view['session']['sort'] == 'group'
    assert view['session']['order'] == state['session']['order']
    landing = page(client, f'/workbench/check-parts/{copy}')
    choice = landing.select_one('input[name=order][value=group]')
    assert choice and choice.parent.get_text(strip=True) == 'Category group'
    assert landing.select_one('input[name=order][checked]')['value'] == 'group'
    assert json_state(landing)['session']['sort'] == 'group'
    assert json_state(landing)['session']['order'] == state['session']['order']
    resumed = mutate(db, copy, 'start')
    assert resumed['session']['id'] == state['session']['id']
    assert resumed['session']['order'] == state['session']['order']
    assert resumed['session']['sort'] == 'group'


def test_group_answers_reload_and_undo_keep_session_order(coll, copy):
    db = coll.db
    state = start(db, copy, order='group')
    order = state['session']['order']
    before = checker.snapshot(db, copy, order)
    for token in order[:2]:
        mutate(db, copy, 'answer', token=token, found=0)
    row = db.execute('SELECT * FROM part_check WHERE copy_id=?', (copy,)).fetchone()
    body = json.loads(row['session_json'])
    assert row['order_mode'] == 'inventory'
    assert body['sort'] == 'group' and body['order'] == order
    reloaded = checker.view(db, copy)['session']
    assert reloaded['sort'] == 'group' and reloaded['order'] == order
    assert set(reloaded['answers']) == set(order[:2])
    for _ in order[:2]:
        mutate(db, copy, 'undo')
    assert checker.snapshot(db, copy, order) == before
    assert checker.session(db, copy)['sort'] == 'group'


@pytest.mark.parametrize('mode', ['inventory', 'largest', 'colour'])
def test_legacy_column_only_session_keeps_its_order(coll, copy, mode):
    db = coll.db
    state = start(db, copy, order=mode)
    row = db.execute('SELECT * FROM part_check WHERE copy_id=?', (copy,)).fetchone()
    assert row['order_mode'] == mode
    assert 'sort' not in json.loads(row['session_json'])
    assert checker.session(db, copy)['sort'] == mode
    assert checker.session(db, copy)['order'] == state['session']['order']
    mutate(db, copy, 'answer', token=state['session']['order'][0], found=0)
    mutate(db, copy, 'undo')
    assert checker.session(db, copy)['sort'] == mode
    # Receipts retain the same legacy body bytes as the stored session, through answer and undo.
    for event in db.execute("SELECT old_value,new_value FROM event WHERE entity_kind='part_check' AND field='save' AND entity_id=?", (copy,)):
        for value in event:
            saved = json.loads(value)['session']
            if saved is None:
                continue
            assert saved['order_mode'] == mode
            body = json.loads(saved['session_json'])
            assert 'sort' not in body
            assert saved['session_json'] == json.dumps(
                {key: body[key] for key in ('order', 'cursor', 'answers', 'misses', 'undo')}, separators=(',', ':'))


def test_unknown_saved_sort_falls_back_to_sequence(coll, copy):
    db = coll.db
    state = start(db, copy)
    db.execute("UPDATE part_check SET session_json=json_set(session_json,'$.sort','future-order') WHERE copy_id=?", (copy,))
    db.commit()
    session = checker.view(db, copy)['session']
    assert session['sort'] == 'inventory'
    assert session['order'] == state['session']['order']
    row = dict(db.execute('SELECT * FROM part_check WHERE copy_id=?', (copy,)).fetchone())
    row['order_mode'] = 'unknown-legacy-order'
    assert checker._model(row)['sort'] == 'inventory'


def test_group_session_survives_rowlog_and_admin_export(coll, copy, app4):
    from contextlib import closing
    from brickwork.store4.rowlog import RowLog
    from brickwork.web.admin_ops import tools_export

    db = coll.db
    state = start(db, copy, order='group')
    log = RowLog(db)
    row = log.select('part_check', 'copy_id=?', (copy,))[0]
    assert row['order_mode'] == 'inventory'
    log.delete('part_check', row)
    assert log.verify() is None
    log.restore()
    db.commit()
    assert checker.session(db, copy) == state['session']
    with closing(sqlite3.connect(':memory:')) as exported:
        exported.deserialize(tools_export())
        exported.row_factory = sqlite3.Row
        assert checker.session(exported, copy) == state['session']
        assert exported.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


@pytest.mark.parametrize('mode,expected', [('group', 'group'), ('old-mode', 'inventory')])
def test_normalise_order_mode(mode, expected):
    session = dict(order=['p:1'], cursor=0, answers={}, misses=[], spares=None, sort=mode)
    assert checker.normalise(session, {'p:1': 'part'})['sort'] == expected


@pytest.mark.parametrize('mode', ['group', 'largest'])
def test_persisted_order_matches_view_ranks_on_item_number_ties(coll, copy, mode):
    db = coll.db
    # Keep this walk to the two tied parts, without a separate figure pass.
    coll.sql("UPDATE copy_figure SET retired_at='2026-11-13T00:00:00Z' WHERE copy_id=?", (copy,))
    # Put the lexically later item first in sequence, with all earlier sort keys tied.
    parts = db.execute("SELECT id FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0 ORDER BY id", (copy,)).fetchall()
    for line, number in zip(parts, ('tie-z', 'tie-a')):
        item = coll.local('part', 'Brick 1 x 2', born_key=number)
        coll.sql("UPDATE item SET category_name='Bricks' WHERE id=?", (item,))
        coll.sql('UPDATE copy_part SET item_id=?, quantity=2, color_id=? WHERE id=?',
                 (item, coll.colour('4'), line['id']))
    state = start(db, copy, order=mode)
    required = [r for r in state['rows'] if r['kind'] == 'part']
    expected = [r['token'] for r in sorted(required, key=lambda r: r[mode + '_order'])]
    assert expected == [r['token'] for r in reversed(required)]
    stored = json.loads(db.execute('SELECT session_json FROM part_check WHERE copy_id=?', (copy,)).fetchone()[0])
    assert len(expected) == 2
    assert stored['order'] == expected


def test_saved_spare_subset_omits_full_inventory_ranks(coll, copy):
    db = coll.db
    spare = db.execute('SELECT * FROM copy_part WHERE copy_id=? AND is_spare=1', (copy,)).fetchone()
    coll.sql('INSERT INTO copy_part(copy_id,item_id,color_id,is_spare,quantity) VALUES(?,?,?,1,2)',
             (copy, spare['item_id'], coll.colour('15')))
    state = start(db, copy, order='group')
    mutate(db, copy, 'spares', include=True)
    spares = [r for r in state['rows'] if r['kind'] == 'spare']
    assert len(spares) == 2
    token = spares[-1]['token']
    saved = mutate(db, copy, 'answer', token=token, found=1)
    assert [r['token'] for r in saved['rows']] == [token]
    assert all('group_order' not in r and 'largest_order' not in r for r in saved['rows'])
    merged = {r['token']: dict(r) for r in state['rows']}
    for r in saved['rows']:
        merged[r['token']].update(r)
    for r in spares:
        assert (merged[r['token']]['group_order'], merged[r['token']]['largest_order']) == (r['group_order'], r['largest_order'])


def test_found_one_and_found_all_refuse_the_same_tokens_and_lower_the_missing_counts(coll, copy):
    db = coll.db
    rows = start(db, copy)['rows']
    part = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 4)
    other = next(r for r in rows if r['kind'] == 'part' and r is not part)
    figure = next(r for r in rows if r['kind'] == 'figure')
    mark_missing(db, copy, part['token'], 3)
    mark_missing(db, copy, figure['token'], 1)
    for found in (checker.found_one, checker.found_all):
        for token, error, text in (('x:1', 'ValidationFailed', 'Choose a part from this copy'), ('p:abc', 'ValidationFailed', 'Choose a part from this copy'),
                                   ('p:9999', 'NotFound', 'No such line in this copy'), (other['token'], 'ValidationFailed', 'This part is not missing')):
            with pytest.raises(getattr(errors, error)) as raised:
                found(db, copy, token)
            assert str(raised.value) == text
    count = lambda table, row: db.execute(f'SELECT missing FROM {table} WHERE id=?', (row['id'],)).fetchone()[0]
    assert (count('copy_part', part), count('copy_figure', figure)) == (3, 1)
    checker.found_one(db, copy, part['token'])
    assert count('copy_part', part) == 2
    checker.found_all(db, copy, part['token'])
    assert count('copy_part', part) == 0
    checker.found_one(db, copy, figure['token'])
    assert count('copy_figure', figure) == 0
    mark_missing(db, copy, figure['token'], 1)
    checker.found_all(db, copy, figure['token'])
    assert count('copy_figure', figure) == 0
    events = db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check' AND entity_id=? AND field='save'", (copy,)).fetchone()[0]
    assert events == 1 + 3 + 4                                              # the start, three marks, four found calls; the refusals wrote nothing
    with pytest.raises(errors.ValidationFailed, match='not missing'):
        checker.found_all(db, copy, part['token'])


def test_a_found_token_that_is_not_plain_digits_is_refused_as_a_validation_error(coll, copy):
    """#1208: `p:²` passed isdigit() and then raised a bare ValueError from int(); a 20-digit id overflowed SQLite."""
    for token in ('p:²', 'p:٣', 'p:' + '9' * 20):
        with pytest.raises(errors.ValidationFailed):
            checker.found_one(coll.db, copy, token)


def test_a_found_token_of_five_thousand_digits_is_a_validation_error_1208(coll, copy):
    with pytest.raises(errors.ValidationFailed):
        checker.found_one(coll.db, copy, 'p:' + '9' * 5000)


def test_a_damaged_answer_counts_within_the_parts_found_and_leaves_missing_alone(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mutate(db, copy, 'answer', token=part['token'], found=3)
    checked_before = db.execute('SELECT checked FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0]
    mutate(db, copy, 'set_damaged', token=part['token'], damaged=1)
    row = db.execute('SELECT damaged, missing, checked FROM copy_part WHERE id=?', (part['id'],)).fetchone()
    assert tuple(row) == (1, 1, checked_before)


def test_a_damaged_count_above_the_parts_found_is_refused(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    mutate(db, copy, 'answer', token=part['token'], found=3)
    for damaged in (4, -1, True, 'one'):
        with pytest.raises(ValueError, match='within the parts found'):
            mutate(db, copy, 'set_damaged', token=part['token'], damaged=damaged)
    for token in (figure['token'], 'p:9999'):
        with pytest.raises(ValueError, match='Choose a part from this copy'):
            mutate(db, copy, 'set_damaged', token=token, damaged=1)


def test_undo_of_a_damaged_answer_restores_damaged_in_one_receipt(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    events_before = db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0]
    mutate(db, copy, 'set_damaged', token=part['token'], damaged=1)
    assert db.execute('SELECT damaged FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0] == events_before + 1
    mutate(db, copy, 'undo')
    assert db.execute('SELECT damaged FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0


def test_lowering_found_below_the_damaged_count_clamps_damaged_and_undo_restores_both(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mutate(db, copy, 'answer', token=part['token'], found=4)
    mutate(db, copy, 'set_damaged', token=part['token'], damaged=3)
    events_before = db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0]
    mutate(db, copy, 'answer', token=part['token'], found=2)
    assert tuple(db.execute('SELECT damaged, missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()) == (2, 2)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check'").fetchone()[0] == events_before + 1
    mutate(db, copy, 'undo')
    assert tuple(db.execute('SELECT damaged, missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()) == (3, 0)


def test_a_repeated_damaged_operation_changes_nothing(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    payload = dict(action='set_damaged', token=part['token'], damaged=1, operation='retry-damaged', session=state['session']['id'])
    checker.write(db, copy, payload)
    again = checker.write(db, copy, payload)
    assert next(r for r in again['rows'] if r['token'] == part['token'])['damaged'] == 1
    assert db.execute('SELECT damaged FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_check' AND json_extract(new_value,'$.operation')='retry-damaged'").fetchone()[0] == 1


def test_the_set_page_count_reads_one_damaged(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mutate(db, copy, 'answer', token=part['token'], found=3)
    mutate(db, copy, 'set_damaged', token=part['token'], damaged=1)
    assert db.execute('SELECT sum(damaged) FROM copy_part WHERE copy_id=?', (copy,)).fetchone()[0] == 1
    row = next(r for r in checker.view(db, copy)['rows'] if r['token'] == part['token'])
    assert (row['damaged'], row['missing']) == (1, 1)


def test_a_damaged_answer_refuses_a_spare_line(coll, copy):
    db = coll.db
    state = start(db, copy)
    spare = next(r for r in state['rows'] if r['kind'] == 'spare')
    mutate(db, copy, 'spares', include=True)
    with pytest.raises(ValueError, match='Choose a part'):
        mutate(db, copy, 'set_damaged', token=spare['token'], damaged=0)


def test_non_section_set_damaged_regression_on_line_and_figure_tokens(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    mutate(db, copy, 'answer', token=part['token'], found=3)
    mutate(db, copy, 'set_damaged', token=part['token'], damaged=1)
    row = db.execute('SELECT damaged, missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()
    assert tuple(row) == (1, 1)
    with pytest.raises(ValueError, match='Choose a part from this copy'):
        mutate(db, copy, 'set_damaged', token=figure['token'], damaged=1)


def test_missing_only_plain_asks_for_the_missing_count_and_completes_the_line(coll, copy):
    # #1682: Need is the missing count only; pieces found before stay found.
    db = coll.db
    state = start(db, copy)
    answer_all(db, copy, state)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    other = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 2)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    s = checker.session(db, copy)
    assert s['need'] == {part['token']: 1} and 'before' not in s
    assert checker.view(db, copy)['session']['need'] == {part['token']: 1}
    assert 'before' not in checker.view(db, copy)['session']
    saved = mutate(db, copy, 'answer', token=part['token'], found=1)
    row = next(r for r in saved['rows'] if r['token'] == part['token'])
    assert row['missing'] == 0 and saved['progress'] == dict(found=1, missing=0, skipped=0, remaining=0)
    assert saved['session']['answers'][other['token']] == 'answered'
    assert saved['session']['misses'] == []


def test_missing_only_sectioned_asks_for_the_section_missing_count(coll, copy, monkeypatch):
    # #1682: a section step records its own missing count and found-before count.
    from brickwork.core import models3d
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    other = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 2)
    item_id = db.execute('SELECT item_id FROM copy WHERE id=?', (copy,)).fetchone()[0]
    section_data = [
        {'section': {'sub': 1, 'name': 'Base'}, 'lines': {(part['item_id'], part['color_id']): 2}},
        {'section': {'sub': 2, 'name': 'Top'}, 'lines': {(part['item_id'], part['color_id']): 2}},
    ]
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'id': 42, 'item_id': item_id, 'state': 'ready'} if mid == 42 else None)
    monkeypatch.setattr(models3d, 'main', lambda _db, iid: {'id': 42, 'item_id': item_id, 'state': 'ready'} if iid == item_id else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: section_data if mid == 42 else [])
    mutate(db, copy, 'restart', order='section', model=42)
    mutate(db, copy, 'answer', token=other['token'] + '@n', found=2)
    mark_missing(db, copy, part['token'], 3)
    mutate(db, copy, 'restart', order='section', model=42, scope='missing')
    sec1, sec2 = part['token'] + '@1', part['token'] + '@2'
    s = checker.session(db, copy)
    assert s['need'] == {sec1: 2, sec2: 1} and s['before'] == {sec1: 0, sec2: 1}
    assert s['answers'][other['token'] + '@n'] == 'answered'
    with pytest.raises(ValueError, match='missing quantity'):
        mutate(db, copy, 'answer', token=sec2, found=2)
    saved = mutate(db, copy, 'answer', token=sec2, found=1)
    assert saved['session']['sections'][sec2]['missing'] == 0
    assert saved['session']['sections'][sec1]['missing'] == 2
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 2


def test_scope_all_has_no_need_or_before_and_keeps_whole_line_counts(coll, copy):
    # #1682: whole-set checks do not gain need/before and answer against the full quantity.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    assert 'need' not in state['session'] and 'before' not in state['session']
    body = json.loads(db.execute('SELECT session_json FROM part_check WHERE copy_id=?', (copy,)).fetchone()[0])
    assert 'need' not in body and 'before' not in body
    saved = mutate(db, copy, 'answer', token=part['token'], found=1)
    assert 'need' not in saved['session'] and 'before' not in saved['session']
    assert next(r for r in saved['rows'] if r['token'] == part['token'])['missing'] == part['quantity'] - 1


def test_missing_only_answer_above_need_is_refused(coll, copy):
    # #1682: counts above the missing count (or non-int/negative/bool) are refused.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    for bad in (2, -1, True, 'one'):
        with pytest.raises(ValueError, match='missing quantity'):
            mutate(db, copy, 'answer', token=part['token'], found=bad)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1


def test_missing_only_plain_reads_current_missing_when_it_rises_during_the_run(coll, copy):
    # #1682: F1: a plain-line answer subtracts from the row's current missing, not a frozen start value.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    checker.save_missing(db, copy, [{'id': part['id'], 'missing': 3}])
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 2


def test_missing_only_with_unknown_quantity_starts_and_answers_found_zero(coll, copy, monkeypatch):
    # #1682: F2: a missing-only walk on a line with quantity None must not crash on start or answer.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    real_rows = checker.rows
    monkeypatch.setattr(checker, 'rows', lambda *args, **kw: [dict(r, quantity=None) if r['token'] == part['token'] else r for r in real_rows(*args, **kw)])
    mutate(db, copy, 'restart', scope='missing')
    s = checker.session(db, copy)
    assert s['need'] == {part['token']: 1} and 'before' not in s
    mutate(db, copy, 'answer', token=part['token'], found=0)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1


def test_missing_only_legacy_session_without_need_or_before_uses_whole_line_counts(coll, copy):
    # #1682: F3: a session stored before need/before existed keeps whole-line absolute counts.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    raw = db.execute('SELECT session_json FROM part_check WHERE copy_id=?', (copy,)).fetchone()[0]
    body = json.loads(raw)
    body.pop('need', None)
    body.pop('before', None)
    db.execute('UPDATE part_check SET session_json=? WHERE copy_id=?', (json.dumps(body, separators=(',', ':')), copy))
    db.commit()
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 3


def test_missing_only_plain_found_then_set_count_back_to_zero_restores_missing(coll, copy):
    # #1682: answering found 1 then setting the count back to 0 restores the line's missing count via gap.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {part['token']: 0}
    mutate(db, copy, 'set_count', token=part['token'], found=0)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert checker.session(db, copy)['gap'] == {part['token']: 1}


def test_missing_only_plain_missing_button_on_unanswered_step_changes_nothing(coll, copy):
    # #1682: Missing (found 0) on an unanswered plain step keeps missing and gap at 1.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=part['token'], found=0)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert checker.session(db, copy)['gap'] == {part['token']: 1}


def test_missing_only_plain_answering_same_count_twice_is_idempotent(coll, copy):
    # #1682: answering found 1 twice keeps missing at 0 and gap at 0.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {part['token']: 0}


def test_missing_only_plain_found_one_lowers_missing_and_gap(coll, copy):
    # #1682: found_one on a plain missing-only step lowers both missing and gap by one.
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'found_one', token=part['token'])
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {part['token']: 0}


def test_missing_only_figure_found_one_and_answer_found_zero(coll, copy):
    # #1682: figure steps follow the same gap rule as plain part lines.
    db = coll.db
    state = start(db, copy)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    assert figure['quantity'] == 2
    mark_missing(db, copy, figure['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    s = checker.session(db, copy)
    assert s['need'] == {figure['token']: 1} and s['gap'] == {figure['token']: 1}
    mutate(db, copy, 'found_one', token=figure['token'])
    assert db.execute('SELECT missing FROM copy_figure WHERE id=?', (figure['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {figure['token']: 0}
    mark_missing(db, copy, figure['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=figure['token'], found=0)
    assert db.execute('SELECT missing FROM copy_figure WHERE id=?', (figure['id'],)).fetchone()[0] == 1
    assert checker.session(db, copy)['gap'] == {figure['token']: 1}


def test_missing_only_figure_answer_found_one_clears_missing(coll, copy):
    db = coll.db
    state = start(db, copy)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    assert figure['quantity'] == 2
    mark_missing(db, copy, figure['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=figure['token'], found=1)
    assert db.execute('SELECT missing FROM copy_figure WHERE id=?', (figure['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {figure['token']: 0}


def test_missing_only_figure_with_unknown_quantity_starts_and_answers_found_zero(coll, copy, monkeypatch):
    # #1682: a figure line with quantity None starts and answers via its stored gap without crashing.
    db = coll.db
    state = start(db, copy)
    figure = next(r for r in state['rows'] if r['kind'] == 'figure')
    mark_missing(db, copy, figure['token'], 1)
    real_rows = checker.rows
    monkeypatch.setattr(checker, 'rows', lambda *args, **kw: [dict(r, quantity=None) if r['token'] == figure['token'] else r for r in real_rows(*args, **kw)])
    mutate(db, copy, 'restart', scope='missing')
    s = checker.session(db, copy)
    assert s['need'] == {figure['token']: 1} and s['gap'] == {figure['token']: 1} and 'before' not in s
    mutate(db, copy, 'answer', token=figure['token'], found=0)
    assert db.execute('SELECT missing FROM copy_figure WHERE id=?', (figure['id'],)).fetchone()[0] == 1
    assert checker.session(db, copy)['gap'] == {figure['token']: 1}


def test_mark_row_bounds_when_quantity_is_none():
    # #1682: unknown-quantity rows cap counts at SQLite's max integer with the same validation error.
    from contextlib import closing
    with closing(sqlite3.connect(':memory:')) as mem:
        mem.execute('CREATE TABLE copy_part(id INTEGER PRIMARY KEY, copy_id TEXT, quantity INTEGER, missing INTEGER)')
        mem.execute("INSERT INTO copy_part(id, copy_id, quantity, missing) VALUES(1, 'c1', NULL, 0)")
        row = {'id': 1, 'copy_id': 'c1', 'quantity': None, 'missing': 0}
        with pytest.raises(errors.ValidationFailed, match='Choose a count within the required quantity'):
            checker.mark_row(mem, 'copy_part', {'id': 1, 'copy_id': 'c1'}, row, {'missing': 2 ** 63})
        checker.mark_row(mem, 'copy_part', {'id': 1, 'copy_id': 'c1'}, row, {'missing': 2 ** 63 - 1})
        assert mem.execute('SELECT missing FROM copy_part WHERE id=1').fetchone()[0] == 2 ** 63 - 1


def test_missing_only_select_records_need_and_gap_for_added_line(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    other = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 2)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    assert other['token'] not in checker.session(db, copy)['order']
    mark_missing(db, copy, other['token'], 1)
    selected = mutate(db, copy, 'select', token=other['token'])
    s = selected['session']
    assert s['need'][other['token']] == 1 and s['gap'][other['token']] == 1
    mutate(db, copy, 'answer', token=other['token'], found=1)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (other['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'][other['token']] == 0


def test_missing_only_plain_clamps_missing_to_quantity_and_stores_requested_gap(coll, copy):
    # #1686: the stored gap is the requested one; only the written missing is clamped
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    mark_missing(db, copy, part['token'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert checker.session(db, copy)['gap'] == {part['token']: 0}
    mark_missing(db, copy, part['token'], 4)
    mutate(db, copy, 'set_count', token=part['token'], found=0)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 4
    assert checker.session(db, copy)['gap'] == {part['token']: 1}
    mark_missing(db, copy, part['token'], 0)
    mutate(db, copy, 'found_one', token=part['token'])
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    assert checker.session(db, copy)['gap'] == {part['token']: 0}
