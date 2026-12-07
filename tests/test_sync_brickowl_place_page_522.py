from pathlib import Path
"""#522 slice 6, step B5: the Brick Owl preview of a lot Brick Work cannot place. The plan entries are made by hand so each page has one
unmatched lot; the run, the fake remote and the pages are the ones the other Brick Owl page tests use. Invented data, no network."""
from uuid import uuid4

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import sync
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client  # noqa: F401
from tests.test_sync_brickowl_page import BASE, db_of, form_of, pair, preview_apply, soup, text, token  # noqa: F401
from tests.test_sync_brickowl_page import choose, start  # noqa: F401
from tests.test_sync_brickowl_page_522 import remote  # noqa: F401


def add_unmatched(client, pair, run_id, *, key='401', boid='401', number='7777-7', kind='wishlist', candidates=(), reason='No matching item here', unreadable=False, lot_ids=None, remote=1):
    """Put one unmatched Brick Owl lot in the run's pull plan: the shape `sync_run.rows` reads (candidates, boid, reason)."""
    entry = dict(key=key, kind=kind, remote_no=number, remote=remote, reason=reason,
                 candidates=list(candidates), unreadable=unreadable)
    if boid is not None:
        entry.update(boid=boid, lot_ids=[boid])
    if lot_ids is not None:
        entry['lot_ids'] = lot_ids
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


def add_parts_unmatched(client, pair, run_id, *, key='part:401-1', kind='part', boid='401-1', lot_ids=None, item_id=None, color_id=None, reason='colour not known here', options=None):
    """Put one unmatched Brick Owl loose lot in the run's parts plan."""
    entry = dict(
        key=key, kind=kind, boid=boid,
        lot_ids=list(lot_ids) if lot_ids is not None else ([str(boid)] if boid is not None else []),
        item_id=item_id, color_id=color_id, number=None, name=None, remote=1, here=0,
        reason=reason, state='unmatched',
        options=list(options) if options is not None else [dict(id='skip', label='Skip', note='')],
        default='skip',
    )
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        if plans['parts'] is None:
            parts = sync._save_plan(db, dict(
                id=uuid4().hex, created_at=sync.now().isoformat(), direction='parts', source='brickowl',
                lists=[], rows=[], unmatched=[], unreadable=[], wishlist_lots=0, reads=0, stopped=False,
                colours_stop=None, summary=dict(add=0, differs=0, only_here=0, unmatched=0),
            ))
            run['parts'] = parts['id']
            sync._store_plan(db, run)
            plans['parts'] = parts
        plans['parts']['unmatched'] = list(plans['parts'].get('unmatched') or ()) + [entry]
        sync._store_plan(db, plans['parts'])
    return entry


def loose_preview_run(client, pair, csrf, **entry):
    """Start a run, save its pick, then add one unmatched loose lot under test."""
    run_id = start(client, csrf)
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    add_parts_unmatched(client, pair, run_id, **entry)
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
    row = next(r for r in page.select('[data-sy-row]') if r.select_one('select[name^="choice:"]'))
    assert 'Cannot place' in text(row)
    select = row.select_one('select[name^="choice:"]')
    assert select is not None and select.select_one('option[selected]')['value'] == 'skip'
    assert select.has_attr('data-sy-place')      # #522: bw-sync.js counts a placement (a choice other than skip) as a change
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
    row = next(r for r in page.select('[data-sy-row]') if 'Lot 401' in text(r))
    assert not row.select_one('select[name^="choice:"]') and not row.select_one('input[name^="typed:"]')
    assert 'Set number here' not in text(page) and 'Place as' not in text(row)
    assert 'unless you choose where it goes' not in text(page)      # R3: the lede promises no choice under Always skip

    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 lot Brick Work cannot place was skipped' in words, words


def test_a_typed_number_places_one_item_and_a_bad_number_says_why(client, remote, pair, monkeypatch):
    csrf = token(client)
    with db_of(pair) as db:
        part_id = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    part = dict(item_id=part_id, number='8888-1', name='Syn figure', kind='minifigure')
    # The typed number is resolved on submit by the same born-key query the plan's candidates use.
    monkeypatch.setattr(sync, '_candidates', lambda db, numbers: {
        n: ([] if n == '0000-0' else [part, dict(part, item_id=part_id + 1, name='Other part')] if n == '9999-9' else [part] if n == '8888-1' else [])
        for n in numbers
    })
    # Two bad rows and one empty box in ONE post: each refused row says why on its own, the run still goes ahead.
    run_id = preview_run(client, pair, csrf, key='402', boid='402', number='7777-7', kind='owned', candidates=[part])
    add_unmatched(client, pair, run_id, key='403', boid='403', number='7777-8', kind='owned', candidates=[part])
    add_unmatched(client, pair, run_id, key='404', boid='404', number='7777-9', kind='owned', candidates=[part])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    assert page.select_one('input[name="typed:402"]') is not None
    response = client.post(f'{BASE}/run/{run_id}/run', follow_redirects=True, data=run_data(
        page, csrf, **{'choice:402': 'typed', 'typed:402': '0000-0', 'choice:403': 'typed', 'typed:403': '9999-9', 'choice:404': 'typed', 'typed:404': ''}))
    words = text(soup(response))
    assert 'Lot 402 not placed: Set number 0000-0 names no item here' in words, words
    assert 'Lot 403 not placed: Set number 9999-9 names several items here' in words, words
    assert 'Lot 404 not placed: Type a set number' in words, words
    with db_of(pair) as db:
        run, _plans = sync_run.load(db, run_id)
    assert run['job_form']['chosen'] == {'402': 'skip', '403': 'skip', '404': 'skip'} | {k: v for k, v in run['job_form']['chosen'].items() if k not in ('402', '403', '404')}

    run_id = preview_run(client, pair, csrf, key='405', boid='405', number='7777-7', kind='owned', candidates=[part])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    response = client.post(f'{BASE}/run/{run_id}/run', data=run_data(page, csrf, **{'choice:405': 'typed', 'typed:405': '8888-1'}))
    assert response.status_code == 302
    with db_of(pair) as db:
        run, _plans = sync_run.load(db, run_id)
    assert run['job_form']['chosen']['405'] == f'place:{part_id}'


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
    assert text(shown).count('Not sent: another item here has the same Brick Owl number.') == 1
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


def test_a_placed_lot_is_not_also_listed_as_skipped_on_the_result_page(client, remote, pair):
    csrf = token(client)
    with db_of(pair) as db:
        target = Coll(db).local('set', 'Syn placed set', born_key='8888-1')
    run_id = preview_run(client, pair, csrf, key='501', boid='501', number='7777-7', kind='owned',
                         candidates=[dict(item_id=target, number='8888-1', name='Syn placed set', kind='set')])
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    name = next(r for r in page.select('[data-sy-row]') if r.select_one('select[name^="choice:"]')).select_one('select[name^="choice:"]')['name']
    response = client.post(f'{BASE}/run/{run_id}/run', data=run_data(page, csrf, **{name: f'place:{target}'}))
    assert response.status_code == 302
    with db_of(pair) as db:
        from brickwork.core.sync import run_job
        run_job.drain(db)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert 'placed as 8888-1 · Syn placed set' in words, words
    assert 'Nothing was skipped.' in words and 'skipped:' not in words, words


def test_an_unreadable_lot_is_named_by_its_lot_id(client, remote, pair):
    csrf = token(client)
    run_id = preview_run(client, pair, csrf, key='owned:unreadable:77', boid=None, number=None, kind='owned', unreadable=True, lot_ids=['77'],
                         reason='no set number or quantity')
    words = text(soup(client.get(f'{BASE}/run/{run_id}/preview')))
    assert 'Lot 77' in words and 'Lot None' not in words, words
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = {}
        sync._store_plan(db, run)
    result = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert 'lot 77' in result and 'lot None' not in result, result


def test_the_script_counts_a_placement_as_one_change():
    js = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-sync.js').read_text()
    assert "[data-sy-place]" in js and "pick.value !== 'skip'" in js


def test_the_lede_offers_the_choice_when_unmatched_lots_are_asked_about(client, remote, pair):
    csrf = token(client)
    run_id = preview_run(client, pair, csrf, candidates=[dict(item_id=55, number='8888-1', name='Syn candidate', kind='set')])
    assert 'unless you choose where it goes' in text(soup(client.get(f'{BASE}/run/{run_id}/preview')))


def test_a_skipped_minibuild_loose_lot_is_listed_on_the_result_page(client, remote, pair):
    csrf = token(client)
    run_id = loose_preview_run(
        client, pair, csrf,
        key='build:701', kind='build', boid='701', lot_ids=['701'],
        reason='Brick Owl minibuilds have no place here',
    )
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 loose lot was left on Skip: lot 701.' in words, words
    assert 'Nothing was skipped.' not in words, words


def test_a_skipped_part_in_an_unknown_colour_is_listed_on_the_result_page(client, remote, pair):
    csrf = token(client)
    run_id = loose_preview_run(
        client, pair, csrf,
        key='part:3001-999', kind='part', boid='3001-999', lot_ids=['702'],
        item_id=None, color_id=None, reason='colour not known here',
    )
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 loose lot was left on Skip: lot 702.' in words, words
    assert 'Nothing was skipped.' not in words, words


def test_a_skipped_minifigure_and_multiple_loose_lots_are_listed_on_the_result_page(client, remote, pair):
    csrf = token(client)
    run_id = loose_preview_run(
        client, pair, csrf,
        key='minifigure:801', kind='minifigure', boid='801', lot_ids=['703'],
        item_id=None, reason='no matching figure here',
    )
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 loose lot was left on Skip: lot 703.' in words, words
    assert 'Nothing was skipped.' not in words, words

    run_id = loose_preview_run(
        client, pair, csrf,
        key='minifigure:802', kind='minifigure', boid='802', lot_ids=['704'],
        item_id=None, reason='no matching figure here',
    )
    add_parts_unmatched(
        client, pair, run_id,
        key='part:3002-999', kind='part', boid='3002-999', lot_ids=['705'],
        item_id=None, reason='colour not known here',
    )
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '2 loose lots were left on Skip: lot 704 · lot 705.' in words, words
    assert 'Nothing was skipped.' not in words, words


def test_a_placed_loose_lot_is_not_listed_as_skipped_on_the_result_page(client, remote, pair):
    csrf = token(client)
    with db_of(pair) as db:
        target = Coll(db).local('set', 'Syn placed set', born_key='8888-1')
        part_id = Coll(db).local('part', 'Syn placed part', born_key='3003')
    run_id = preview_run(client, pair, csrf, key='501', boid='501', number='7777-7', kind='owned',
                         candidates=[dict(item_id=target, number='8888-1', name='Syn placed set', kind='set')])
    add_parts_unmatched(
        client, pair, run_id,
        key='part:3003-1', kind='part', boid='3003-1', lot_ids=['706'],
        item_id=None, reason='no matching part here',
    )
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    name = next(r for r in page.select('[data-sy-row]') if r.select_one('select[name^="choice:"]')).select_one('select[name^="choice:"]')['name']
    response = client.post(f'{BASE}/run/{run_id}/run', data=run_data(page, csrf, **{name: f'place:{target}'}))
    assert response.status_code == 302
    with db_of(pair) as db:
        from brickwork.core.sync import run_job
        run_job.drain(db)
        run, _plans = sync_run.load(db, run_id)
        run.setdefault('job_form', {}).setdefault('chosen', {})['piece:part:3003-1'] = f'place:{part_id}'
        sync._store_plan(db, run)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert 'placed as 8888-1 · Syn placed set' in words, words
    assert 'left on Skip' not in words and 'lot 706' not in words, words
    assert 'Nothing was skipped.' in words, words


def test_a_skipped_lot_without_an_id_is_named_so(client, remote, pair):
    csrf = token(client)
    run_id = loose_preview_run(client, pair, csrf, key='lot:unreadable:none:0', kind='lot', boid=None, lot_ids=[], reason='Could not be read')
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert '1 loose lot was left on Skip: a lot without an id.' in words, words


@pytest.mark.parametrize('before_the_update', [False, True])
def test_the_result_names_the_always_skipped_lots(client, remote, pair, before_the_update):
    csrf = token(client)
    run_id = loose_preview_run(client, pair, csrf, key='part:701-1', boid='701-1', lot_ids=['701'])
    with db_of(pair) as db:
        _, plans = sync_run.load(db, run_id)
        entry = plans['parts']['unmatched'].pop()
        plans['parts']['skipped_always'] = [entry, dict(entry, key='part:702-1', lot_ids=['702'])]
        if before_the_update:
            del plans['parts']['skipped_always']
        sync._store_plan(db, plans['parts'])
    assert 'lot 701' not in text(soup(client.get(f'{BASE}/run/{run_id}/preview'))).lower()
    preview_apply(client, remote, pair, run_id, csrf)
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert ('2 loose lots were left on Skip: lot 701 · lot 702.' in words) is not before_the_update, words
    assert ('Nothing was skipped.' in words) is before_the_update, words
