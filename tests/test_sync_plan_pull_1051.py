"""P098 #1051: the saved pull plan of `plan_pull` (rows, unmatched, summary, lists, lost) and the outcomes of `_validate_placements`,
pinned against a snapshot taken before `_compare`, `_plan_lists`, `plan_pull` and `_validate_placements` were split into helpers.
Invented data; no network. A case missing from the snapshot is recorded and fails once; delete a case from the file only when its intended output changes."""
import json
import os
import re
from contextlib import closing
from pathlib import Path

import pytest

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sources.base import WaitingForBudget
from brickwork.store4 import origins
from tests.app4 import Coll, make_pair
from tests.test_bw_sync import EXTRA

SNAPSHOT = Path(__file__).with_name('sync_plan_pull_1051.json')
MASKED = {'id', 'created_at', 'remove_ids', 'remove_dates', 'copy_id'}
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
DATE = re.compile(r'\d{4}-\d\d-\d\d')


def masked(value):
    """The saved plan with the ids and times that differ from run to run replaced."""
    if isinstance(value, dict):
        if value and all(UUID.fullmatch(str(k)) for k in value):
            return {f'<uuid {n}>': v for n, v in enumerate(sorted((masked(v) for v in value.values()), key=json.dumps))}
        return {k: ('<masked>' if k in MASKED else masked(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(v) for v in value]
    if isinstance(value, str):
        return DATE.sub('<date>', value)
    return value


class Client:
    """The part of a Rebrickable client a pull reads after the fetch: the Lost Parts list."""

    def __init__(self, read):
        self.read = read

    def lost_parts(self):
        if isinstance(self.read, Exception):
            raise self.read
        return self.read


@pytest.fixture
def db(tmp_path):
    with closing(connect(make_pair(tmp_path, rich=True, extra_dump=EXTRA))) as connection:
        yield connection


def rebrickable_setup(db):
    coll = Coll(db)
    copy_one = coll.add_copy('1000-1')
    copy_two = coll.add_copy('1000-2')
    copy_three = coll.add_copy('2070-1')
    coll.add_copy('1000-4')
    coll.add_copy('1000-4')
    for copy_id, key, name in ((copy_one, '1', 'Old one'), (copy_two, '2', 'Gone list'), (copy_three, '3', 'Third')):
        origins.touch(db, 'copy', copy_id, 'rebrickable', at='2026-11-01T00:00:00+00:00', list_key=key, list_name=name)
    item = {number: coll.item('sets', number) for number in ('1000-1', '1000-2', '1000-4')}
    sync._put(db, 'rebrickable', 'link', {'wishlist': 9, 'owned': [1, 2, 3]})
    sync._put(db, 'rebrickable', 'baseline', dict(
        remote=dict(owned={str(item['1000-2']): 1, str(item['1000-4']): 5}),
        here=dict(owned={str(item['1000-2']): 1, str(item['1000-4']): 1}), kept={}))
    db.commit()


def rebrickable_remote():
    return dict(owned={'1000-1': 2, '1000-2': 0, '1000-4': 3, 'rb-only-9': 1}, wanted={'1000-3': 1},
                per_list={'1': {'1000-1': 2, '1000-4': 3, 'rb-only-9': 1, '1000-2': 0}, '9': {'1000-3': 1}},
                names={'1': 'New one', '9': 'Wish'}, all_list_ids=['1', '3', '9'])


LOST = dict(rows=[dict(set_no='1000-1', part_no='3001', color_id=4, quantity=1, is_spare=False, lost_part_id=5, inv_part_id=7),
                  dict(set_no='1000-4', part_no='3023', color_id=15, quantity=2, is_spare=False, lost_part_id=6, inv_part_id=8),
                  dict(set_no='no-such-set', part_no='3023', color_id=15, quantity=1, is_spare=False, lost_part_id=9, inv_part_id=9)],
            unreadable=0)


def brickowl_setup(db):
    coll = Coll(db)
    coll.add_copy('1000-1')
    db.execute("INSERT INTO main.wishlist(id, name, sort, created_at) VALUES('xmas', 'Christmas', 5, '2026-11-01T00:00:00Z')")
    coll.add_wish(coll.item('sets', '1000-3'))
    coll.add_wish(coll.item('sets', '1000-4'), wishlist='xmas', quantity=2)
    figure = coll.local('minifigure', 'Syn fig', born_key='syn-f1')
    sync._place_link(db, 'p1', dict(remote_no='fig-1', boid='B-F'), figure, '2026-11-01T00:00:00+00:00')
    sync._place_link(db, 'p2', dict(remote_no='9999-1', boid='B-9'), coll.item('sets', '2070-1'), '2026-11-01T00:00:00+00:00')
    db.commit()
    sync._put(db, 'brickowl', 'link', dict(wishlists=[dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8102')]))
    db.commit()


def lot(lot_id, quantity=1):
    return dict(lot_id=lot_id, quantity=quantity)


def brickowl_remote():
    return dict(owned={'1000-1': 2, '2070-1': 1, '9999-1': 1, 'fig-1': 1, 'zz-1': 1},
                wanted={'1000-3': 2, 'fig-1': 1}, lists={'8101': {'1000-3': 2, 'fig-1': 1, 'zz-2': 1}, '8102': {'1000-4': 1, '1000-2': 1}},
                ids={'zz-1': 'B-Z1', 'zz-2': 'B-Z2', 'fig-1': 'B-F'},
                lots=dict(owned={'1000-1': [lot('1')], 'zz-1': [lot('2')], 'fig-1': [lot('3')]}, wanted={},
                          lists={'8101': {'1000-3': [lot('4')], 'fig-1': [lot('5')], 'zz-2': [lot('6')]}, '8102': {'1000-4': [lot('7'), lot('8')], '1000-2': [lot('9')]}}),
                unreadable_ids=['10', 'none:3'], unreadable_wishes=[('8101', '11'), ('8102', 'none:4')], gen=1)


def plan_of(db, source, link, remote, **options):
    plan = sync.plan_pull(db, source, fetched=(options.pop('client', None), link, remote), **options)
    return masked({k: plan.get(k) for k in ('rows', 'unmatched', 'summary', 'lists', 'lost', 'link', 'remote', 'direction', 'source')})


def snapshot_case(db, name):
    if name == 'rebrickable':
        rebrickable_setup(db)
        return plan_of(db, 'rebrickable', sync._setting(db, 'rebrickable', 'link', {}), rebrickable_remote(), client=Client(LOST))
    if name == 'rebrickable_no_lists_no_lost':
        rebrickable_setup(db)
        return plan_of(db, 'rebrickable', sync._setting(db, 'rebrickable', 'link', {}), rebrickable_remote(), client=Client(LOST),
                       lost_parts_switch=False, keep_list_names=False)
    if name == 'rebrickable_lost_failed':
        rebrickable_setup(db)
        return plan_of(db, 'rebrickable', sync._setting(db, 'rebrickable', 'link', {}), rebrickable_remote(), client=Client(WaitingForBudget('wait')))
    brickowl_setup(db)
    presence = ('wanted',) if name == 'brickowl_presence' else ()
    return plan_of(db, 'brickowl', sync._setting(db, 'brickowl', 'link', {}), brickowl_remote(), presence=presence)


CASES = ['rebrickable', 'rebrickable_no_lists_no_lost', 'rebrickable_lost_failed', 'brickowl', 'brickowl_presence']


def check(name, got):
    got = json.loads(json.dumps(got))
    stored = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
    if name not in stored:
        if os.environ.get('BW_RECORD') != '1':
            pytest.fail(f'{name} is missing from {SNAPSHOT.name}; record it on purpose with BW_RECORD=1')
        stored[name] = got
        tmp = SNAPSHOT.with_suffix('.tmp')
        tmp.write_text(json.dumps(stored, indent=1, sort_keys=True) + '\n')
        os.replace(tmp, SNAPSHOT)                  # a killed run never leaves a half-written baseline
        pytest.fail(f'recorded {name} in {SNAPSHOT.name}; run again')
    assert got == stored[name]


@pytest.mark.parametrize('name', CASES)
def test_the_saved_pull_plan_is_unchanged(db, name):
    check(name, snapshot_case(db, name))


def placement_plan(db, coll, **link):
    sync._put(db, 'brickowl', 'link', dict(link))
    here, other = coll.item('sets', '1000-2'), coll.item('sets', '1000-3')
    figure = coll.local('minifigure', 'Syn fig', born_key='syn-f1')
    entry = dict(kind='owned', remote_no='zz-1', remote=1, boid='B-Z1', lot_ids=['2'], state='unmatched',
                 candidates=[dict(item_id=here, kind='set', number='1000-2', name='x'), dict(item_id=figure, kind='minifigure', number='f', name='f')])
    unmatched = [dict(entry, key='owned:?zz-1', candidates=[]), dict(entry, key='owned:?zz-9', boid='B-Z9'),
                 dict(entry, key='owned:unreadable:1', unreadable=True), dict(entry, key='owned:?noboid', boid=None),
                 dict(entry, key='wanted:?zz-w', kind='wanted', remote_no='zz-w', lot_ids=[], candidates=[])]
    return dict(source='brickowl', link=dict(link), unmatched=unmatched), dict(here=here, other=other, figure=figure)


def placements_for(ids):
    here, other, figure = ids['here'], ids['other'], ids['figure']
    return {
        'none': None, 'empty': {}, 'list': [], 'zero': 0, 'text': 'x', 'false': False, 'filled list': ['owned:?zz-1'],
        'bad key': {'nope': here}, 'number key': {1: here}, 'unreadable': {'owned:unreadable:1': here}, 'no boid': {'owned:?noboid': here},
        'bool item': {'owned:?zz-1': True}, 'zero item': {'owned:?zz-1': 0}, 'string item': {'owned:?zz-1': '5'}, 'unknown item': {'owned:?zz-1': 987654321},
        'ok plain': {'owned:?zz-1': here}, 'ok offered': {'owned:?zz-9': here}, 'not offered': {'owned:?zz-9': other},
        'wanted on figure': {'wanted:?zz-w': figure}, 'same item twice': {'owned:?zz-1': here, 'wanted:?zz-w': here},
        'two items': {'owned:?zz-1': here, 'wanted:?zz-w': other}, 'late then ok': {'owned:?zz-9': other, 'owned:?zz-1': here},
    }


@pytest.mark.parametrize('late', [False, True])
@pytest.mark.parametrize('link', [dict(), dict(unmatched='skip')], ids=['ask', 'skip'])
def test_validate_placements_outcomes_are_unchanged(db, late, link):
    coll = Coll(db)
    plan, ids = placement_plan(db, coll, **link)
    seen = {}
    for label, placements in placements_for(ids).items():
        later = [] if late else None
        try:
            out = sync._validate_placements(db, plan, placements, later)
            seen[label] = dict(out=[[k, e['key'], i] for k, e, i in out], late=later)
        except errors.ValidationFailed as failure:
            seen[label] = dict(raised=str(failure), late=later)
    check(f'placements {"late" if late else "raise"} {"skip" if link else "ask"}', json.loads(json.dumps(seen)))
