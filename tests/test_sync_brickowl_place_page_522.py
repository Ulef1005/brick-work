"""#522 slice 6, step B5: the Brick Owl preview of a lot Brick Work cannot place. The plan entries are made by hand so each page has one
unmatched lot; the run, the fake remote and the pages are the ones the other Brick Owl page tests use. Invented data, no network."""
from werkzeug.datastructures import MultiDict

from brickwork.core import sync
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client  # noqa: F401
from tests.test_sync_brickowl_page import BASE, db_of, form_of, pair, preview_apply, soup, text, token  # noqa: F401
from tests.test_sync_brickowl_page import choose, start  # noqa: F401
from tests.test_sync_brickowl_page_522 import remote  # noqa: F401


def add_unmatched(client, pair, run_id, *, key='401', boid='401', number='7777-7', kind='wishlist', candidates=(), reason='No matching item here', unreadable=False):
    """Put one unmatched Brick Owl lot in the run's pull plan: the shape `sync_run.rows` reads (candidates, boid, reason)."""
    entry = dict(key=key, kind=kind, remote_no=number, remote='1', reason=reason,
                 candidates=list(candidates), unreadable=unreadable)
    if boid is not None:
        entry.update(boid=boid, lot_ids=[boid])
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        plans['pull']['unmatched'] = list(plans['pull'].get('unmatched') or ()) + [entry]
        sync._store_plan(db, plans['pull'])
    return entry


def preview_run(client, pair, csrf, **entry):
    """Start a run, save its pick, then add the one unmatched lot under test."""
    run_id = start(client, csrf)
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    add_unmatched(client, pair, run_id, **entry)
    return run_id


def run_data(page, csrf, **changes):
    data = form_of(page, '/run')
    data['csrf_token'] = csrf
    data.update(changes)
    return data


def test_the_place_choice_defaults_to_skip_and_only_a_candidate_places_the_lot(client, remote, pair):
    csrf = token(client)
    run_id = preview_run(client, pair, csrf, key='401', boid='401', number='7777-7',
                         candidates=[dict(item_id=55, number='8888-1', name='Syn candidate', kind='set')])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    row = next(r for r in page.select('[data-sy-row]') if '7777-7' in text(r))
    assert 'Cannot place' in text(row)
    select = row.select_one('select[name^="choice:"]')
    assert select is not None and select.select_one('option[selected]')['value'] == 'skip'
    assert [text(o) for o in select.select('option')] == ['Skip', 'Place as 8888-1 · Syn candidate']
    assert not row.select_one('input[checked]')       # unticked: Skip is not a placement
    assert not row.select_one('input[name^="typed:"]')

    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
    key = select['name'].removeprefix('choice:')
    data = run_data(page, csrf)
    assert data[select['name']] == 'skip'
    skip_form = sync_run._extract_form(run, plans, data, {key: data[select['name']]})
    assert sync_run.pull_placements(plans, skip_form) is None
    data[select['name']] = 'place:55'
    placed_form = sync_run._extract_form(run, plans, data, {key: 'place:55'})
    assert sync_run.pull_placements(plans, placed_form) == {key: 55}


def test_always_skip_shows_no_place_control_and_the_lot_is_skipped(client, remote, pair):
    csrf = token(client)
    run_id = start(client, csrf, unmatched='skip')
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    add_unmatched(client, pair, run_id, candidates=[dict(item_id=55, number='8888-1', name='Syn candidate', kind='set')])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    row = next(r for r in page.select('[data-sy-row]') if '7777-7' in text(r))
    assert not row.select_one('select[name^="choice:"]') and not row.select_one('input[name^="typed:"]')
    assert 'Set number here' not in text(page) and 'Place as' not in text(row)

    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 lot Brick Work cannot place was skipped' in words, words


def test_a_typed_number_places_one_item_and_a_bad_number_says_why(client, remote, pair, monkeypatch):
    csrf = token(client)
    key = '402'
    part = dict(item_id=55, number='8888-1', name='Syn part', kind='part')
    run_id = preview_run(client, pair, csrf, key=key, boid='402', number='7777-7', kind='owned', candidates=[part])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    assert page.select_one(f'input[name="typed:{key}"]') is not None

    # The typed number is resolved on submit by the same born-key query the plan's candidates use.
    monkeypatch.setattr(sync, '_candidates', lambda db, numbers: {
        n: ([] if n == '0000-0' else [part, dict(part, item_id=56, name='Other part')] if n == '9999-9' else [part] if n == '8888-1' else [])
        for n in numbers
    })
    for number, reason in (('0000-0', 'Set number 0000-0 names no item here'),
                           ('9999-9', 'Set number 9999-9 names several items here')):
        response = client.post(f'{BASE}/run/{run_id}/run', data=run_data(page, csrf, **{f'choice:{key}': 'typed', f'typed:{key}': number}), follow_redirects=True)
        assert reason in text(soup(response)), reason

    response = client.post(f'{BASE}/run/{run_id}/run', data=run_data(page, csrf, **{f'choice:{key}': 'typed', f'typed:{key}': '8888-1'}))
    assert response.status_code == 302
    with db_of(pair) as db:
        run, _plans = sync_run.load(db, run_id)
    assert run['job_form']['chosen'][key] == 'place:55'


def test_a_refused_send_shows_its_reason_but_is_not_a_skipped_lot(client, remote, pair):
    remote.lots = {'owned': [], 'wanted': []}
    with db_of(pair) as db:
        coll = Coll(db)
        first = coll.local('gear', 'Syn first', born_key='5555-1')
        coll.add_stock('gear', first)
        db.commit()
        remote.boids['5555-1'] = '955551'
        sync.apply_send(db, sync.plan_send(db, 'brickowl')['id'])      # the later change there cannot be sent
        coll.sql('UPDATE main.stock SET quantity=2 WHERE item_id=?', (first,))
        coll.local('book', 'Syn second', born_key='5555-1')
        db.commit()
        remote.lots['owned'] = []
    csrf = token(client)
    run_id = start(client, csrf, owned_dir='to', wishlist_dir='off')
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        row = next(r for r in sync_run.rows(db, run, plans) if r['item_id'] == first)
    assert row['state'] == 'not_sent' and row['reason']

    shown = next(r for r in soup(client.get(f'{BASE}/run/{run_id}/preview')).select('[data-sy-row]') if '5555-1' in text(r))
    assert 'Not sent' in text(shown) and row['reason'] in text(shown)
    assert not shown.select_one('select[name^="choice:"]') and not shown.select_one('input[name^="typed:"]')

    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert 'lot Brick Work cannot place was skipped' not in words and 'lots Brick Work cannot place were skipped' not in words, words


def test_the_frozen_preview_form_carries_a_placement_into_pull_placements():
    key, item = '401', 55
    form = MultiDict({'csrf_token': 'synthetic', f'choice:{key}': f'place:{item}'})
    chosen = {k.removeprefix('choice:'): v for k, v in form.items() if k.startswith('choice:')}
    run = {'directions': {'lost': 'off'}, 'picked': None}
    plans = {'pull': {'source': 'brickowl', 'unmatched': [{'key': key}], 'lost': None, 'lists': {}}, 'parts': None, 'send': None}
    frozen = sync_run._extract_form(run, plans, form, chosen)
    assert isinstance(frozen, dict) and frozen['chosen'][key] == f'place:{item}'
    assert sync_run.pull_placements(plans, frozen) == {key: item}
    assert sync_run.pull_placements(plans, dict(frozen, chosen={'skip': True})) is None


def test_an_unreadable_lot_shows_its_lot_id_and_reason_with_skip_only(client, remote, pair):
    csrf = token(client)
    # An unreadable lot keeps its lot id and its reason, but no candidate placements or typed field.
    run_id = preview_run(client, pair, csrf, key='909', boid='909', number='909',
                         reason='no set number or quantity', unreadable=True)
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    row = next(r for r in page.select('[data-sy-row]') if 'no set number or quantity' in text(r))
    assert '909' in text(row) and 'no set number or quantity' in text(row) and 'Skip' in text(row)
    assert not row.select_one('select[name^="choice:"]') and not row.select_one('input[name^="typed:"]')
    assert 'Place as' not in text(row) and 'Set number here' not in text(row)
