"""P110 #1062: pins the value of set_fields.plan (row order across fields, summary, renames), the counts rule and minifig_fields.rows."""
from contextlib import closing
import json

import pytest

from brickwork.core import sync
from brickwork.core.connect import connect
from brickwork.core.sync import minifig_fields, set_fields
from tests.app4 import Coll
from tests.test_bw_sync import EXTRA


@pytest.fixture
def pair(tmp_path):
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def db_of(pair):
    return closing(connect(pair))


def _copy_ids(db, number):
    return [r[0] for r in db.execute(
        'SELECT c.id FROM copy c JOIN item i ON i.id=c.item_id WHERE i.born_key=? AND c.archived_at IS NULL ORDER BY c.id', (number,))]


def _setup_copy(db, number, specs, note=None, rating=None):
    coll = Coll(db)
    for _ in specs:
        coll.add_copy(number)
    ids = _copy_ids(db, number)
    for cid, (cond, comp, created_at) in zip(ids, specs):
        db.execute('UPDATE copy SET condition=?, completeness=?, created_at=?, note=?, rating=? WHERE id=?', (cond, comp, created_at, note, rating, cid))
    db.commit()
    return ids


def _masked(value, ids):
    text = json.dumps(value, sort_keys=False)
    for name, real in ids.items():
        text = text.replace(real, f'<{name}>').replace(real[:8], f'<{name}>')
    return json.loads(text)


def _r(key, kind, table, target, item, number, name, flag, remote, here, state, **extra):
    base = dict(options=[], default=None, tickable=True) if state == 'add' else dict(options=['keep', 'take'], default='keep', tickable=False)
    return dict(key=key, kind=kind, table=table, target_id=target, item_id=item, number=number, name=name, flag=flag,
                remote=remote, here=here, state=state, **{**base, **extra})


def test_plan_value_orders_rows_across_fields_and_summarises_them(pair):
    with db_of(pair) as db:
        ids = {}
        ids['a1'], ids['a2'] = _setup_copy(db, '1000-1', [('new', 'complete', '2026-01-01T10:00:00+00:00'), ('new', 'complete', '2026-01-02T10:00:00+00:00')], note='old note', rating=2)
        ids['b1'], = _setup_copy(db, '1000-3', [(None, 'complete', '2026-01-01T10:00:00+00:00')])
        ids['c1'], = _setup_copy(db, '2070-1', [('new', 'sealed', '2026-01-01T10:00:00+00:00')])
        ids['w2'] = Coll(db).add_wish(Coll(db).item('sets', '1000-2'), quantity=1)
        for fid, name in (('tag-display', 'Display'), ('tag-shelf', 'Brickset flag 3')):
            db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES(?, ?, 'tag', 0, '2026-11-24T00:00:00Z')", (fid, name))
        db.execute("INSERT INTO setting(key, value) VALUES('brickset_flag_tags', ?)", (json.dumps({'3': 'tag-shelf'}),))
        db.commit()
        Coll(db).local('minifigure', 'Castle Guard', born_key='cas900')
        remote = {
            '1000-1': {'notes': 'new note', 'flags': [2, 5, 2], 'rating': 4, 'counts': {'new': 1, 'used': 1}},
            '1000-2': {'notes': 'wish note', 'flags': [1], 'priority': 7, 'rating': 3, 'counts': {'new': 1, 'used': 0}},
            '1000-3': {'notes': '', 'flags': [], 'rating': 3, 'counts': {'new': 1, 'used': 0}},
            '2070-1': {'notes': 'sealed', 'flags': [], 'counts': {'new': 0, 'used': 1}},
            '9999-1': {'notes': 'unknown', 'flags': [1]},
        }
        labels = {2: 'Display', 3: 'Shelf', 5: ''}
        figures = {'cas900': dict(name='Castle Guard', loose=2, wanted=True), 'zzz404': dict(name='Nowhere', loose=1)}
        p = set_fields.plan(db, remote, labels, minifigs=figures, minifig_partial=False)
        shape = _masked({k: v for k, v in p.items() if k not in ('id', 'created_at')}, ids)
    assert shape == EXPECTED_PLAN


@pytest.mark.parametrize('specs, remote, outcome', [
    ([('new', 'complete'), ('new', 'complete')], (1, 1), ('row', [0], 'used', 'New 2, used 0', 'New 1, used 1')),
    ([('used', 'complete'), ('used', 'complete')], (1, 1), ('row', [0], 'new', 'New 0, used 2', 'New 1, used 1')),
    ([('new', 'complete'), ('used', 'complete')], (1, 1), ('none',)),
    ([('new', 'sealed'), ('new', 'complete'), ('new', 'complete')], (1, 2), ('row', [1, 2], 'used', 'New 3, used 0', 'New 1, used 2')),
    ([('new', 'sealed'), ('new', 'complete')], (0, 2), ('kept',)),
    ([('new', 'sealed')], (0, 1), ('kept',)),
    ([('new', 'complete'), (None, 'complete')], (1, 1), ('kept',)),
    ([('new', 'complete')], (2, 1), ('kept',)),
    ([('new', 'complete')], (-1, 2), ('none',)),
])
def test_the_counts_rule_gives_a_conflict_row_not_kept_or_nothing(pair, specs, remote, outcome):
    with db_of(pair) as db:
        ids = _setup_copy(db, '1000-1', [(c, k, f'2026-01-0{i + 1}T10:00:00+00:00') for i, (c, k) in enumerate(specs)])
        p = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [], 'counts': {'new': remote[0], 'used': remote[1]}}}, {})
    if outcome[0] == 'none':
        assert p['rows'] == [] and p['not_kept']['counts'] == 0
    elif outcome[0] == 'kept':
        assert p['rows'] == [] and p['not_kept']['counts'] == 1
    else:
        assert p['not_kept']['counts'] == 0 and len(p['rows']) == 1
        row = p['rows'][0]
        assert row['kind'] == 'counts' and row['state'] == 'conflict' and row['tickable'] is False
        assert row['changes'] == [dict(id=ids[i], before=specs[i][0], after=outcome[2]) for i in outcome[1]]
        assert (row['here'], row['remote']) == (outcome[3], outcome[4])


def test_minifig_rows_for_listed_unlisted_partial_and_duplicate_figures(pair, monkeypatch):
    with db_of(pair) as db:
        coll = Coll(db)
        listed = coll.local('minifigure', 'Listed Fig', born_key='cas910')
        coll.add_stock('minifigure', listed, quantity=1, condition=None)
        partial = coll.local('minifigure', 'Partial Fig', born_key='cas911')
        coll.add_stock('minifigure', partial, quantity=4, condition=None)
        twin = coll.local('minifigure', 'Twin Fig', born_key='cas912a')
        coll.add_stock('minifigure', twin, quantity=1, condition=None)
        lost = coll.local('minifigure', 'Lost Fig', born_key='cas913')
        wish_id = coll.add_wish(lost, quantity=1)
        real = sync.translate

        def alias(db, numbers, **kwargs):
            out = real(db, numbers, **kwargs)
            if 'cas912b' in out:
                out['cas912b'] = twin
            return out
        monkeypatch.setattr(sync, 'translate', alias)
        figures = {
            'cas911': dict(name='Partial Fig', loose=1, wanted=True, partial=True),
            'cas910': dict(name='Listed Fig', loose=3, wanted=False),
            'cas912a': dict(name='Twin Fig', loose=None, wanted=False),
            'cas912b': dict(name='Twin B', loose=1, wanted=True),
            'zzz404': dict(name='Nowhere', loose=1),
            lost: dict(unlisted=True, number='cas913', name='', loose=None, wanted=False),
        }
        out, unmatched = minifig_fields.rows(db, figures, 'default')
    assert unmatched == ['zzz404']
    assert [(r['key'], r['kind'], r['number'], r['name'], r['remote'], r['here'], r['state'], r['default'], r['tickable']) for r in out] == [
        (f'minifig:loose:{listed}', 'minifig_loose', 'cas910', 'Listed Fig', 3, 1, 'add', True, True),
        (f'minifig:wish:{partial}', 'minifig_wish', 'cas911', 'Partial Fig', 1, None, 'add', True, True),
        (f'minifig:wish:{twin}', 'minifig_wish', 'cas912a', 'Twin Fig', 1, None, 'add', True, True),
        (f'minifig:remove:{wish_id}', 'minifig_remove', 'cas913', 'Lost Fig', None, 1, 'remove', False, True),
    ]


CASTLE, GATE, TOWER, RABBIT, GUARD = 'Syn Castle Keep', 'Syn Castle Gate', 'Syn Castle Tower', 'Ring Me Rabbit', 1000000000
EXPECTED_PLAN = dict(
    direction='fields', source='brickset',
    rows=[
        _r('note:copy:<a1>', 'note', 'copy', '<a1>', 1, '1000-1', CASTLE, None, 'new note', 'old note', 'conflict'),
        _r('note:copy:<a2>', 'note', 'copy', '<a2>', 1, '1000-1', CASTLE, None, 'new note', 'old note', 'conflict'),
        _r('flag2:copy:<a1>', 'flag', 'copy', '<a1>', 1, '1000-1', CASTLE, 2, 'Display', None, 'add'),
        _r('flag2:copy:<a2>', 'flag', 'copy', '<a2>', 1, '1000-1', CASTLE, 2, 'Display', None, 'add'),
        _r('flag5:copy:<a1>', 'flag', 'copy', '<a1>', 1, '1000-1', CASTLE, 5, 'Brickset flag 5', None, 'add'),
        _r('flag5:copy:<a2>', 'flag', 'copy', '<a2>', 1, '1000-1', CASTLE, 5, 'Brickset flag 5', None, 'add'),
        _r('rating:copy:<a1>', 'rating', 'copy', '<a1>', 1, '1000-1', CASTLE, None, 4, 2, 'conflict'),
        _r('rating:copy:<a2>', 'rating', 'copy', '<a2>', 1, '1000-1', CASTLE, None, 4, 2, 'conflict'),
        _r('counts:1', 'counts', 'copy', 1, 1, '1000-1', CASTLE, None, 'New 1, used 1', 'New 2, used 0', 'conflict',
           changes=[dict(id='<a1>', before='new', after='used')], names=['<a1> (2026-01-01): new to used']),
        _r('note:wish:<w2>', 'note', 'wish', '<w2>', 2, '1000-2', GATE, None, 'wish note', None, 'add'),
        _r('flag1:wish:<w2>', 'flag', 'wish', '<w2>', 2, '1000-2', GATE, 1, 'Brickset flag 1', None, 'add'),
        _r('priority:wish:<w2>', 'priority', 'wish', '<w2>', 2, '1000-2', GATE, None, 7, None, 'add'),
        _r('rating:copy:<b1>', 'rating', 'copy', '<b1>', 3, '1000-3', TOWER, None, 3, None, 'add'),
        _r('note:copy:<c1>', 'note', 'copy', '<c1>', 6, '2070-1', RABBIT, None, 'sealed', None, 'add'),
        _r(f'minifig:loose:{GUARD}', 'minifig_loose', None, None, GUARD, 'cas900', 'Castle Guard', None, 2, 0, 'add', default=True, quantity=2),
        _r(f'minifig:wish:{GUARD}', 'minifig_wish', None, None, GUARD, 'cas900', 'Castle Guard', None, 1, None, 'add', default=True),
    ],
    unmatched=['9999-1'],
    minifig_unmatched=[dict(key='minifig:unmatched:zzz404', kind='minifig', number='zzz404', name='Not matched', remote=None, here=0,
                            remote_no='zzz404', reason='No minifigure here with this number', state='unmatched')],
    not_kept=dict(notes=0, flags=0, ratings=1, priorities=0, counts=2),
    labels={'2': 'Display', '3': 'Shelf'},
    renames=[dict(flag=3, flag_id='tag-shelf', before='Brickset flag 3', after='Shelf')],
    summary=dict(add=11, conflict=5, notes=4, flags=5, ratings=3, priorities=1, counts=1, unmatched=1, renames=1),
    wish_list='default', minifig_partial=False,
)
