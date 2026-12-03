"""#522 slice 6: failing regression tests for typed placement and _resolve_typed bugs."""
from contextlib import closing
import json
import sqlite3

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import errors, sync
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll
from tests.test_sync_brickowl_place_522 import LINK, count, db, pair, remote  # noqa: F401


def test_typed_set_number_validates_and_places_lot_on_apply(db, remote):
    """Finding 1 (Bug A): typing a unique born key resolves to place:<id> in validate_choices and places the lot on apply."""
    remote.lots = {'owned': [['1', '7777-7', 1]], 'wanted': []}
    remote.boids['7777-7'] = '977777'
    target_id = Coll(db).local('set', 'Syn typed target', born_key='8888-1')
    sync.link(db, 'brickowl', LINK)
    run = sync_run.start(db, source='brickowl')
    run, plans = sync_run.load(db, run['id'])
    key = plans['pull']['unmatched'][0]['key']
    form = MultiDict({f'choice:{key}': 'typed', f'typed:{key}': '8888-1'})

    chosen = sync_run.validate_choices(db, run, plans, form)
    assert chosen[key] == f'place:{target_id}'

    before = count(db, 'copy', '8888-1')
    sync_run.apply(db, run['id'], form)
    assert count(db, 'copy', '8888-1') == before + 1
    link_row = db.execute(
        "SELECT item_id, provider, provider_kind, provider_key, status, method, origin, evidence_json FROM main.item_link WHERE item_id=?",
        (target_id,),
    ).fetchone()
    assert link_row is not None
    assert dict(link_row) == dict(
        item_id=target_id, provider='brickowl', provider_kind='S', provider_key='977777',
        status='manual', method='user', origin='user', evidence_json=json.dumps({'set_number': '7777-7'}, sort_keys=True),
    )


def test_bad_typed_number_skips_only_that_row_and_reports_refusal(db, remote):
    """Finding 1 (Bug B): a typed number naming no item skips that row, keeps other placements, and reports the refusal."""
    remote.lots = {'owned': [['1', '7777-7', 1], ['2', '6666-1', 1]], 'wanted': []}
    remote.boids.update({'7777-7': '977777', '6666-1': '966661'})
    fig_id = Coll(db).local('minifigure', 'Syn loose figure', born_key='6666-1')
    sync.link(db, 'brickowl', LINK)
    run = sync_run.start(db, source='brickowl')
    run, plans = sync_run.load(db, run['id'])
    keys = {e['remote_no']: e['key'] for e in plans['pull']['unmatched']}
    bad_key, good_key = keys['7777-7'], keys['6666-1']
    form = MultiDict({f'choice:{bad_key}': 'typed', f'typed:{bad_key}': '9999-9', f'choice:{good_key}': f'place:{fig_id}'})

    refused = []
    chosen = sync_run.validate_choices(db, run, plans, form, refused=refused)
    assert chosen[bad_key] == 'skip'
    assert chosen[good_key] == f'place:{fig_id}'
    assert len(refused) == 1
    ref_key, reason = refused[0]
    assert ref_key == bad_key and 'names no item here' in reason


def test_resolve_typed_with_empty_keys_leaves_chosen_unchanged(db):
    """Finding 10 (Bug C): _resolve_typed with keys=[] resolves nothing and leaves chosen unchanged."""
    Coll(db).local('set', 'Syn resolved target', born_key='8888-1')
    chosen = {'k': 'typed'}
    form = {'typed:k': '8888-1'}

    sync_run._resolve_typed(db, form, chosen, keys=[])
    assert chosen == {'k': 'typed'}


# Review round 1 (#522 slice 6): the findings the review made, each with its own test.

def _run(db, remote, owned=(), wanted=(), archive=None):
    remote.lots = {'owned': [list(l) for l in owned], 'wanted': [list(l) for l in wanted]}
    for _, number, _q in [*owned, *wanted]:
        if number:
            remote.boids.setdefault(number, '9' + number.replace('-', ''))
    sync.link(db, 'brickowl', LINK)
    if archive:      # a wishlist archived after the link was made
        db.execute("UPDATE main.wishlist SET archived_at='2026-11-02T00:00:00Z' WHERE id=?", (archive,))
        db.commit()
    run = sync_run.start(db, source='brickowl')
    return sync_run.load(db, run['id'])


def _typed(**numbers):
    """The preview form that types a set number on each row, `{row key: number}`."""
    form = {}
    for key, number in numbers.items():
        form.update({f'choice:{key}': 'typed', f'typed:{key}': number})
    return MultiDict(form)


def _keys(plans):
    return {(e['kind'], e['remote_no']): e['key'] for e in plans['pull']['unmatched']}


def test_without_a_refused_list_a_bad_typed_number_raises(db, remote):
    """The API and MCP path has no `refused` list: a bad typed number is an error, never a silent skip."""
    run, plans = _run(db, remote, owned=[['1', '7777-7', 1]])
    key = _keys(plans)[('owned', '7777-7')]
    for form in ({f'choice:{key}': 'typed', f'typed:{key}': '9999-9'}, {f'choice:{key}': 'typed', f'typed:{key}': ''}):
        with pytest.raises(errors.ValidationFailed):
            sync_run.validate_choices(db, run, plans, MultiDict(form))


def test_a_placement_only_pull_is_work_on_the_job_path(db, remote):
    """Finding 2: a pull that only places lots queues a pull step and writes the copy."""
    from brickwork.core.sync import run_job
    run, plans = _run(db, remote, owned=[['1', '7777-7', 2]])
    target = Coll(db).local('set', 'Syn placed set', born_key='8888-1')
    key = _keys(plans)[('owned', '7777-7')]
    run_job.queue(db, run['id'], _typed(**{key: '8888-1'}))
    steps = db.execute('SELECT name, total FROM job_step').fetchall()
    assert [(s['name'], s['total']) for s in steps] == [('pull', 1)]
    run_job.drain(db)
    assert count(db, 'copy', '8888-1') == 2


def test_a_placement_unticks_the_targets_send_row(db, remote):
    """Finding 8a: placing a lot on an item whose send row is ticked would send it back as a second lot; the send row is unticked."""
    coll = Coll(db)
    coll.add_copy('2070-1')
    target = coll.item('sets', '2070-1')
    run, plans = _run(db, remote, owned=[['1', '7777-7', 1]])
    key = _keys(plans)[('owned', '7777-7')]
    form = _typed(**{key: '2070-1'})
    form[f'choice:owned:{target}'] = 'send'
    chosen = sync_run.validate_choices(db, run, plans, form)
    assert chosen[key] == f'place:{target}' and chosen[f'owned:{target}'] == 'keep'


def test_one_brick_owl_item_in_two_lists_on_one_item_is_placed_once(db, remote):
    """Finding 5: an owned lot and a wishlist lot of one Brick Owl item go to the same item; a different item refuses only the second row."""
    a = Coll(db).local('set', 'Syn set A', born_key='8888-1')
    b = Coll(db).local('set', 'Syn set B', born_key='8888-2')
    run, plans = _run(db, remote, owned=[['1', '7777-7', 1]], wanted=[['201', '7777-7', 2]])
    keys = _keys(plans)
    owned_key, wanted_key = keys[('owned', '7777-7')], keys[('wanted', '7777-7')]
    refused = []
    chosen = sync_run.validate_choices(db, run, plans, _typed(**{owned_key: '8888-1', wanted_key: '8888-2'}), refused=refused)
    assert chosen[owned_key] == f'place:{a}' and chosen[wanted_key] == 'skip' and [k for k, _ in refused] == [wanted_key]
    same = sync_run.validate_choices(db, run, plans, _typed(**{owned_key: '8888-1', wanted_key: '8888-1'}), refused=[])
    assert same[owned_key] == same[wanted_key] == f'place:{a}'
    sync_run.apply(db, run['id'], _typed(**{owned_key: '8888-1', wanted_key: '8888-1'}))
    assert count(db, 'copy', '8888-1') == 1
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual' AND item_id=?", (a,)).fetchone()[0] == 1
    assert db.execute('SELECT sum(quantity) FROM main.wish WHERE item_id=? AND archived_at IS NULL', (a,)).fetchone()[0] == 2


def test_loose_stock_on_a_placed_part_counts_as_held_on_the_next_pull(db, remote):
    """Finding 7: a placed part or minifigure holds its loose stock, so the next pull does not offer "Add N here" again."""
    part = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    run, plans = _run(db, remote, owned=[['1', '8888-1', 3]])
    key = _keys(plans)[('owned', '8888-1')]
    sync_run.apply(db, run['id'], _typed(**{key: '8888-1'}))
    assert count(db, 'stock', '8888-1') == 3
    again = sync.plan_pull(db, 'brickowl')
    assert again['rows'] == [] and again['unmatched'] == []


def test_two_lots_placed_on_one_item_add_what_plan_pull_would(db, remote):
    """Finding 8b: the placed quantity is the sum over every lot on the item less what is here, not one lot's count each."""
    part = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    run, plans = _run(db, remote, owned=[['1', '7777-7', 2], ['2', '7777-8', 3]])
    keys = _keys(plans)
    sync_run.apply(db, run['id'], _typed(**{keys[('owned', '7777-7')]: '8888-1', keys[('owned', '7777-8')]: '8888-1'}))
    assert count(db, 'stock', '8888-1') == 5


def test_a_placement_follows_a_merged_item_and_refuses_a_retired_one(db, remote):
    """Finding 10: the lot goes to the item a merged one was merged into; a retired target is refused; the result line names the item's own number."""
    old = Coll(db).local('set', 'Syn old set', born_key='8888-1')
    new = Coll(db).local('set', 'Syn new set', born_key='8888-2')
    gone = Coll(db).local('set', 'Syn retired set', born_key='8888-3')
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (new, old))
    db.execute("UPDATE main.item SET catalogue_retired_at='2026-01-01T00:00:00Z' WHERE id=?", (gone,))
    db.commit()
    run, plans = _run(db, remote, owned=[['1', '7777-7', 1], ['2', '7777-8', 1]])
    keys = _keys(plans)
    a, b = keys[('owned', '7777-7')], keys[('owned', '7777-8')]
    refused = []
    form = MultiDict({f'choice:{a}': 'typed', f'typed:{a}': '8888-2', f'choice:{b}': 'typed', f'typed:{b}': '8888-3'})
    chosen = sync_run.validate_choices(db, run, plans, form, refused=refused)
    assert chosen[a] == f'place:{new}' and chosen[b] == 'skip' and [k for k, _ in refused] == [b] and 'names no item' in refused[0][1]      # a retired item is not found by number (round 3)
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, plans['pull']['id'], placements={b: gone})
    done = sync.apply_pull(db, plans['pull']['id'], placements={a: old})
    assert count(db, 'copy', '8888-1') == 0 and count(db, 'copy', '8888-2') == 1
    assert done['placed'][0]['item_id'] == new and done['placed'][0]['number'] == '8888-2' and done['placed'][0]['name'] == 'Syn new set'


def test_an_unreadable_wishlist_lot_is_a_wanted_entry_with_its_lot_id(db, remote):
    """Finding 4: an unreadable lot carries its lot id; one in a wishlist keeps its kind and is not counted as an owned one."""
    run, plans = _run(db, remote, owned=[['1', None, 1]], wanted=[['201', None, 1]])
    entries = {e['kind']: e for e in plans['pull']['unmatched'] if e.get('unreadable')}
    assert entries['owned']['lot_ids'] == ['1'] and entries['wanted']['lot_ids'] == ['201']
    assert entries['wanted']['key'].startswith('wanted:unreadable:')
    shown = {r['key']: r for r in sync_run.rows(db, run, plans)}
    assert shown[entries['owned']['key']]['lot_ids'] == ['1'] and shown[entries['wanted']['key']]['lot_ids'] == ['201']


# Review round 2 (#522 slice 6)

def _pull_of(db, remote, owned=(), wanted=(), link=None):
    remote.lots = {'owned': [list(l) for l in owned], 'wanted': [list(l) for l in wanted]}
    for _, number, _q in [*owned, *wanted]:
        if number:
            remote.boids.setdefault(number, '9' + number.replace('-', ''))
    sync.link(db, 'brickowl', link or LINK)
    plan = sync.plan_pull(db, 'brickowl')
    return plan, {e['remote_no']: e['key'] for e in plan['unmatched'] if e.get('remote_no')}


def test_a_send_never_writes_an_items_total_to_one_of_its_several_numbers(db, remote):
    """F1: two Brick Owl numbers on one item: the item's total cannot be written to one number's lots, so no send row is offered for it."""
    item = Coll(db).local('set', 'Syn two numbers', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '8888-1', 2], ['2', '7777-7', 3]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: item})
    assert count(db, 'copy', '8888-1') == 5
    remote.lots['owned'][0][2] = 1      # Brick Owl now holds 4 against 5 here: a send would write 5 to one number's lots
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['item_id'] == item)
    assert row['state'] == 'not_sent' and not row['tickable'] and row['action'] is None
    assert row['reason'] == 'Several Brick Owl numbers name this item: not sent'


def test_placing_a_lot_on_a_figure_with_the_same_stock_here_links_only(db, remote):
    """F2: 4 loose here, a lot of 4: link only, never 8; with 3 here the usual row adds the one that is missing."""
    fig = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    Coll(db).add_stock('minifigure', fig, quantity=4)
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 4]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: fig})
    assert count(db, 'stock', '8888-1') == 4
    second = Coll(db).local('minifigure', 'Syn figure two', born_key='8888-2')
    Coll(db).add_stock('minifigure', second, quantity=3)
    remote.lots['owned'] = [['2', '7777-8', 4]]
    remote.boids['7777-8'] = '977778'
    plan = sync.plan_pull(db, 'brickowl')
    key = next(e['key'] for e in plan['unmatched'] if e['remote_no'] == '7777-8')
    sync.apply_pull(db, plan['id'], placements={key: second})
    assert count(db, 'stock', '8888-2') == 4


def test_a_wishlist_lot_is_never_placed_on_a_figure(db, remote):
    """F3: a typed number or an API placement naming a figure or part is refused for a wishlist lot, as the dropdown does not offer it."""
    fig = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    part = Coll(db).local('part', 'Syn part', born_key='8888-2')
    run, plans = _run(db, remote, wanted=[['201', '7777-7', 2]])
    key = _keys(plans)[('wanted', '7777-7')]
    refused = []
    chosen = sync_run.validate_choices(db, run, plans, _typed(**{key: '8888-1'}), refused=refused)
    assert chosen[key] == 'skip' and 'only be placed on a set' in refused[0][1]
    with pytest.raises(errors.ValidationFailed):
        sync_run.validate_choices(db, run, plans, _typed(**{key: '8888-1'}))
    for target in (fig, part):
        with pytest.raises(errors.ValidationFailed):
            sync.apply_pull(db, plans['pull']['id'], placements={key: target})
    assert db.execute('SELECT count(*) FROM main.wish WHERE archived_at IS NULL').fetchone()[0] == 0


def test_two_lots_raising_one_wish_can_be_undone(db, remote):
    """F4: two wishlist lots placed on one set raise one wish twice; the pull's Undo takes it back whole."""
    target = Coll(db).local('set', 'Syn wished set', born_key='8888-1')
    plan, keys = _pull_of(db, remote, wanted=[['201', '7777-7', 1], ['202', '7777-8', 2]])
    result = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target, keys['7777-8']: target})
    assert db.execute('SELECT sum(quantity) FROM main.wish WHERE item_id=? AND archived_at IS NULL', (target,)).fetchone()[0] == 3
    sync.undo(db, result['event_id'])
    assert db.execute('SELECT count(*) FROM main.wish WHERE item_id=? AND archived_at IS NULL', (target,)).fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 0


def test_a_placement_into_an_archived_list_refuses_only_that_row(db, remote):
    """F5: an archived list takes no placement; the web path refuses that row and applies the others, the API path raises."""
    target = Coll(db).local('set', 'Syn wished set', born_key='8888-1')
    other = Coll(db).local('set', 'Syn owned set', born_key='8888-2')
    run, plans = _run(db, remote, owned=[['1', '7777-8', 1]], wanted=[['201', '7777-7', 1]], archive='default')
    keys = _keys(plans)
    wanted_key, owned_key = keys[('wanted', '7777-7')], keys[('owned', '7777-8')]
    refused = []
    chosen = sync_run.validate_choices(db, run, plans, _typed(**{wanted_key: '8888-1', owned_key: '8888-2'}), refused=refused)
    assert chosen[wanted_key] == 'skip' and chosen[owned_key] == f'place:{other}'
    assert [k for k, _ in refused] == [wanted_key] and 'archived' in refused[0][1]
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, plans['pull']['id'], placements={wanted_key: target})


def test_a_part_cannot_be_a_placement_target_and_every_set_like_kind_is_offered(db, remote):
    """F6 and F7: loose stock of a part needs a colour a lot does not give, so a part is refused; a gear or a book is offered like a set."""
    part = Coll(db).local('part', 'Syn part', born_key='8888-1')
    gear = Coll(db).local('gear', 'Syn gear', born_key='8888-2')
    book = Coll(db).local('book', 'Syn book', born_key='8888-2')
    run, plans = _run(db, remote, owned=[['1', '8888-1', 2], ['2', '8888-2', 1]])
    keys = _keys(plans)
    part_key, both_key = keys[('owned', '8888-1')], keys[('owned', '8888-2')]
    refused = []
    chosen = sync_run.validate_choices(db, run, plans, _typed(**{part_key: '8888-1'}), refused=refused)
    assert chosen[part_key] == 'skip' and 'colour' in refused[0][1]
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, plans['pull']['id'], placements={part_key: part})
    shown = {r['key']: r for r in sync_run.rows(db, run, plans)}
    assert {f'place:{gear}', f'place:{book}'} <= {o['id'] for o in shown[both_key]['options']}
    assert not any(o['id'] == f'place:{part}' for o in shown[part_key]['options'])
    sync.apply_pull(db, plans['pull']['id'], placements={both_key: gear})
    assert count(db, 'stock', '8888-2') == 1


def test_api_placements_stay_among_the_offered_items_when_there_are_some(db, remote):
    """A lot with items to be placed on is placed on one of them through the API too; the typed box (any live item) is for a lot with none."""
    gear = Coll(db).local('gear', 'Syn gear', born_key='8888-2')
    Coll(db).local('book', 'Syn book', born_key='8888-2')
    elsewhere = Coll(db).local('set', 'Syn elsewhere', born_key='8888-3')
    plan, keys = _pull_of(db, remote, owned=[['1', '8888-2', 1], ['2', '7777-9', 1]])
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, plan['id'], placements={keys['8888-2']: elsewhere})
    sync.apply_pull(db, plan['id'], placements={keys['8888-2']: gear, keys['7777-9']: elsewhere})
    assert count(db, 'stock', '8888-2') == 1 and count(db, 'copy', '8888-3') == 1


def test_a_retried_apply_names_the_lots_it_placed(db, remote):
    """F10: the second reply for an applied plan carries the placed report again, so a retried job lists the lot as placed, never as skipped."""
    target = Coll(db).local('set', 'Syn target', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1]])
    first = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target})
    again = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target})
    assert again['already_applied'] and again['placed'] == first['placed'] and first['placed']


def test_a_refused_placement_names_the_lot_the_user_sees(db, remote):
    """The API's refusals say `lot <id>`, never the internal row key."""
    Coll(db).local('gear', 'Syn gear', born_key='8888-2')
    Coll(db).local('book', 'Syn book', born_key='8888-2')
    elsewhere = Coll(db).local('set', 'Syn elsewhere', born_key='8888-3')
    plan, keys = _pull_of(db, remote, owned=[['1', '8888-2', 1]])
    key = keys['8888-2']
    with pytest.raises(errors.ValidationFailed) as got:
        sync.apply_pull(db, plan['id'], placements={key: elsewhere})
    assert 'Place lot ' in str(got.value) and key not in str(got.value)
    assert sync._lot_label(dict(lot_ids=[], remote_no=None)) == 'Brick Owl lot'
    assert sync._lot_label(dict(lot_ids=[], remote_no='8888-2')) == 'lot 8888-2'


# Review round 3 (#522 slice 6)

from brickwork.store4 import merge

def _wish_total(db, item):
    return db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE item_id=? AND archived_at IS NULL', (item,)).fetchone()[0]


def test_an_owned_placement_on_a_figure_does_not_carry_to_a_wishlist_lot_of_the_number(db, remote):
    """R3 F1: the placed link is for the owned lot; a wishlist lot of the same number stays unmatched and never makes a figure wish."""
    fig = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1]], wanted=[['201', '7777-7', 2]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: fig} if False else {next(e['key'] for e in plan['unmatched'] if e['kind'] == 'owned'): fig})
    again = sync.plan_pull(db, 'brickowl')
    assert [e['kind'] for e in again['unmatched']] == ['wanted']
    assert not [r for r in again['rows'] if r['kind'] == 'wanted']
    sync.apply_pull(db, again['id'])
    assert _wish_total(db, fig) == 0


def test_a_placement_by_hand_wins_over_a_later_automatic_match(db, remote):
    """R3 F2: a catalogue update that names the number later does not move the lot off the item it was placed on."""
    target = Coll(db).local('set', 'Syn placed set', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 2]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target})
    Coll(db).local('set', 'Syn new twin', born_key='7777-7')
    again = sync.plan_pull(db, 'brickowl')
    assert not again['unmatched'] and not [r for r in again['rows'] if r['state'] == 'add' and r['item_id'] != target]
    assert sync.translate(db, ['7777-7'])['7777-7'] is not None
    assert sync._translate(db, 'brickowl', ['7777-7'])['7777-7'] == target


def test_a_merge_since_the_preview_does_not_refuse_an_offered_candidate(db, remote):
    """R3 F3: the offered set is merged into another after the preview; the placement still goes to the merge target."""
    a = Coll(db).local('gear', 'Syn gear', born_key='8888-2')
    Coll(db).local('book', 'Syn book', born_key='8888-2')
    survivor = Coll(db).local('gear', 'Syn survivor', born_key='8888-9')
    plan, keys = _pull_of(db, remote, owned=[['1', '8888-2', 1]])
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (survivor, a))
    db.commit()
    sync.apply_pull(db, plan['id'], placements={keys['8888-2']: a})
    assert count(db, 'stock', '8888-9') == 1


def test_a_retired_item_is_not_a_candidate(db, remote):
    """R3 F4: a main item with catalogue_retired_at is neither offered nor found by a typed number."""
    gone = Coll(db).local('set', 'Syn retired', born_key='8888-1')
    assert [c['item_id'] for c in sync._candidates(db, ['8888-1'])['8888-1']] == [gone]
    db.execute("UPDATE main.item SET catalogue_retired_at='2026-01-01T00:00:00Z' WHERE id=?", (gone,))
    db.commit()
    assert sync._candidates(db, ['8888-1'])['8888-1'] == []


def test_a_placed_item_that_was_merged_is_followed(db, remote):
    """R3 F5: the stored placement names the item it was merged into."""
    old = Coll(db).local('set', 'Syn old', born_key='8888-1')
    new = Coll(db).local('set', 'Syn new', born_key='8888-2')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: old})
    db.execute("UPDATE main.job SET state='done' WHERE item_id=?", (old,))      # a queued fetch would hold the merge
    db.commit()
    merge.merge(db, old, new)      # the real merge moves the link row too: the placement still reads as the survivor
    db.commit()
    assert sync._translate(db, 'brickowl', ['7777-7'])['7777-7'] == new


def test_two_stock_adds_on_one_item_undo_whole(db, remote):
    """R3 F6: two lots placed on one gear add stock twice (one row or two); Undo takes it back."""
    gear = Coll(db).local('gear', 'Syn gear', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1], ['2', '7777-8', 2]])
    result = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: gear, keys['7777-8']: gear})
    assert count(db, 'stock', '8888-1') == 3
    sync.undo(db, result['event_id'])
    assert count(db, 'stock', '8888-1') == 0


def test_a_late_refusal_skips_that_lot_and_the_pull_goes_on(db, remote):
    """R3 F7: Always skip switched on after the queue skips the placement and says so; the other rows still apply."""
    target = Coll(db).local('set', 'Syn target', born_key='8888-1')
    Coll(db).local('set', 'Syn matched', born_key='8888-5')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1], ['2', '8888-5', 1]])
    sync.link(db, 'brickowl', {'unmatched': 'skip'})
    late = []
    result = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target}, late=late)
    assert [m['key'] for m in late] == [keys['7777-7']] and 'switched off' in late[0]['reason']
    assert count(db, 'copy', '8888-1') == 0 and count(db, 'copy', '8888-5') == 1 and not result.get('placed')


def test_two_placed_wishlist_lots_carry_no_price(db, remote):
    """R3 F9: two lots of one list on one item are several lots: the wish takes no price or condition from the first."""
    target = Coll(db).local('set', 'Syn wished set', born_key='8888-1')
    plan, keys = _pull_of(db, remote, wanted=[['201', '7777-7', 1], ['202', '7777-8', 1]])
    result = sync.apply_pull(db, plan['id'], placements={keys['7777-7']: target, keys['7777-8']: target})
    row = db.execute('SELECT max_price FROM main.wish WHERE item_id=? AND archived_at IS NULL', (target,)).fetchone()
    assert _wish_total(db, target) == 2 and row[0] is None


def test_a_refused_send_counts_as_not_sent_not_unmatched(db, remote):
    """Departure: a send refused here is counted under not_sent in the summary."""
    item = Coll(db).local('set', 'Syn two numbers', born_key='8888-1')
    plan, keys = _pull_of(db, remote, owned=[['1', '8888-1', 2], ['2', '7777-7', 3]])
    sync.apply_pull(db, plan['id'], placements={keys['7777-7']: item})
    remote.lots['owned'][0][2] = 1
    send = sync.plan_send(db, 'brickowl')
    assert send['summary']['owned'].get('not_sent') == 1 and not send['summary']['owned'].get('unmatched')


def test_one_brick_owl_item_has_one_placement(db, remote):
    """R4 F1: a lot placed on a figure, then its wishlist lot on a set: refused, and the first placement stays."""
    fig = Coll(db).local('minifigure', 'Syn figure', born_key='8888-1')
    other = Coll(db).local('set', 'Syn other set', born_key='8888-2')
    plan, keys = _pull_of(db, remote, owned=[['1', '7777-7', 1]], wanted=[['201', '7777-7', 1]])
    sync.apply_pull(db, plan['id'], placements={next(e['key'] for e in plan['unmatched'] if e['kind'] == 'owned'): fig})
    again = sync.plan_pull(db, 'brickowl')
    wish = next(e['key'] for e in again['unmatched'] if e['kind'] == 'wanted')
    assert 'already placed on 8888-1' in sync.placement_problem(db, next(e for e in again['unmatched'] if e['key'] == wish), other)
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, again['id'], placements={wish: other})
    assert sync._translate(db, 'brickowl', ['7777-7'])['7777-7'] == fig


def test_the_item_readers_take_the_collections_row_first_and_the_catalogues_else(db, remote, pair):
    """P091: _names, _item_kind, the kind of _candidates, run._facts and placement_target agree on which store's row wins and on the problem texts."""
    coll = Coll(db)
    only_main = coll.local('set', 'Syn main only', born_key='8801-1', year=2001)
    only_cat = coll.item('sets', '1000-2')
    both = coll.project(coll.item('sets', '1000-1'))
    db.execute("UPDATE main.item SET name='Syn main twin', kind='box', theme_name='Syn main theme', year=2000, born_key='1000-1' WHERE id=?", (both,))
    main_retired = coll.local('set', 'Syn main retired', born_key='8802-1', year=2002)
    db.execute("UPDATE main.item SET catalogue_retired_at='2026-01-01T00:00:00Z' WHERE id=?", (main_retired,))
    cat_retired = coll.item('sets', '1000-4')
    db.commit()
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as cat:      # the attached catalogue is read-only here
        cat.execute("UPDATE item SET retired_at='2026-01-01T00:00:00Z' WHERE id=?", (cat_retired,))
        cat.commit()
    merged = coll.local('set', 'Syn merged', born_key='8803-1')
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (only_main, merged))
    db.commit()
    absent = 999999999
    ids = dict(only_main=only_main, only_cat=only_cat, both=both, absent=absent, main_retired=main_retired, cat_retired=cat_retired, merged=merged)
    label = {v: k for k, v in ids.items()}
    numbers = ['8801-1', '1000-2', '1000-1', '8802-1', '1000-4', '8803-1']
    candidates = {label[c['item_id']]: (c['kind'], c['number'], c['name']) for entries in sync._candidates(db, numbers).values() for c in entries}
    got = dict(
        names={label[i]: v for i, v in sync._names(db, list(ids.values())).items()},
        kinds={k: sync._item_kind(db, i) for k, i in ids.items()},
        candidates=candidates,
        facts={label[i]: v for i, v in sync_run._facts(db, list(ids.values())).items()},
        targets={k: (label.get(t, t), problem) for k, i in ids.items() for t, problem in [sync.placement_target(db, i)]},
    )
    assert got == dict(
        names={'both': ('1000-1', 'Syn main twin'), 'only_main': ('8801-1', 'Syn main only'), 'main_retired': ('8802-1', 'Syn main retired'),
               'merged': ('8803-1', 'Syn merged'), 'only_cat': ('1000-2', 'Syn Castle Gate'), 'cat_retired': ('1000-4', 'Syn Castle Wall')},
        kinds={'only_main': 'set', 'only_cat': 'set', 'both': 'box', 'absent': None, 'main_retired': 'set', 'cat_retired': 'set', 'merged': 'set'},
        candidates={'both': ('box', '1000-1', 'Syn main twin'), 'only_cat': ('set', '1000-2', 'Syn Castle Gate'), 'only_main': ('set', '8801-1', 'Syn main only')},
        facts={'both': ('Syn main theme', 2000), 'only_main': (None, 2001), 'main_retired': (None, 2002), 'merged': (None, None),
               'only_cat': ('Castle', 1991), 'cat_retired': ('Castle', 1993)},
        targets={'only_main': ('only_main', None), 'only_cat': ('only_cat', None), 'both': ('both', None), 'absent': ('absent', f'Unknown item {absent}'),
                 'main_retired': ('main_retired', f'Item {main_retired} is retired'), 'cat_retired': ('cat_retired', f'Item {cat_retired} is retired'),
                 'merged': ('only_main', None)},
    )


def test_a_typed_number_without_its_version_means_version_one(db, remote):
    """R4 F6: 8888 finds 8888-1, unless a box with a hyphen says otherwise."""
    item = Coll(db).local('set', 'Syn versioned', born_key='8888-1')
    run, plans = _run(db, remote, owned=[['1', '7777-7', 1]])
    key = _keys(plans)[('owned', '7777-7')]
    chosen = sync_run.validate_choices(db, run, plans, _typed(**{key: '8888'}))
    assert chosen[key] == f'place:{item}'
