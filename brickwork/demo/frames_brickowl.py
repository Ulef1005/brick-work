"""The world `frames-brickowl` (#522): the collection of the Sets frames with a Brick Owl API key and an invented Brick Owl account, for the frames
31, 32, 71, 72 and 73 of design/screens-b. Brick Owl is answered here and never called: three wishlists with the frame's names and numbers of lots,
and a collection that holds what this one holds, except the differences frame 72 shows. The pick step of frame 71 is staged through
`core.sync.run.start` under `RUN_ID`; the preview and result screens have their own runs, `RUN_PREVIEW` and `RUN_RESULT`, both against the invented
account of frame 72, and the result is applied here through `core.sync.run.apply` against write-recording transport. Every run keeps a fixed id,
so each page has a fixed path."""
from contextlib import contextmanager
import copy
import datetime as dt
import os
import sqlite3
from urllib.parse import parse_qs, urlparse

from . import clock, frames, real

RUN_ID = '5220' * 8
RUN_PREVIEW = '5221' * 8
RUN_RESULT = '5222' * 8
KEY = {'BW_BRICKOWL_API_KEY': 'invented-brickowl-key'}
WISHLISTS = (('8101', 'Wanted', 8), ('8102', 'Christmas', 3), ('8103', 'Old ideas', 5))
COLLECTION = {'7213-1': 1, '6542-1': 1, '7938-1': 1, '10254-1': 1, '10210-1': 1, '31120-1': 1, '8043-1': 1, '21028-1': 1}
WANTED = {'6542-1': dict(qty=1, condition='Used', completeness='Complete')}
# The account of frames 72 and 73. Its eight collection lots give the frame's "8 / 2,000" collection reads: seven sets match Brick Work, 31109-1 is new
# there, 7213-1 has one used complete copy against two here, and lot 4417829 cannot be placed. The one wish (6542-1, Wanted) is already here, so it is
# not a difference; 8043-1 is only in Brick Work's wishlist.
PREVIEW_COLLECTION = {
    '31109-1': dict(qty=1, condition='New', completeness='Sealed', full_con='New, Sealed'),
    '7213-1': dict(qty=1, condition='Used', completeness='Complete', full_con='Used, Complete'),
    '8043-1': dict(qty=1),
    '7938-1': dict(qty=1),
    '10254-1': dict(qty=1),
    '10210-1': dict(qty=1),
    '31120-1': dict(qty=1),
    '21028-1': dict(qty=1),
    '4417829': dict(qty=1, lot_id='4417829', boid='4417829', name='Minibuild', ids=[dict(id='4417829', type='set_number')]),
}
PREVIEW_WANTED = WANTED
WRITES = []
_ACCOUNT = 'pick'
_BOIDS = {}
_STATE = {'collection': {}, 'wanted': {}}


def _account_data():
    return (_STATE['collection'], _STATE['wanted']) if _ACCOUNT == 'preview' else (COLLECTION, {})


def _lots(collection, wishlist_id=None):
    """Brick Owl lot rows for a collection (or wishlist) mapping. A value is a quantity or a dict of the row's extra fields."""
    for n, (number, value) in enumerate(collection.items(), 1):
        fields = value if isinstance(value, dict) else {'qty': value}
        lot_id = str(fields.get('lot_id', n))
        row = dict(lot_id=lot_id, boid=str(fields.get('boid', '9' + lot_id)), type='Set', qty=str(fields.get('qty', 1)),
                   ids=fields.get('ids', [dict(id=fields.get('number', number), type='set_number')]))
        if 'name' in fields:
            row['name'] = fields['name']
        for key in ('condition', 'completeness', 'new_or_used', 'full_con'):
            if key in fields:
                row[key] = fields[key]
        if wishlist_id is not None:
            row['wishlist_id'] = wishlist_id
        yield row


def _find(mapping, lot_id):
    """The key of the entry whose lot id is `lot_id`, or None."""
    for position, (key, value) in enumerate(mapping.items(), 1):
        found = str(value.get('lot_id', position)) if isinstance(value, dict) else str(position)
        if found == str(lot_id):
            return key
    return None


def _apply_write(path, params, new_id):
    """Apply one recorded write to the preview account's collection or wishlist."""
    if path.startswith('wishlist/'):
        target, field = _STATE['wanted'], 'minimum_quantity'
    else:
        target, field = _STATE['collection'], 'quantity'
    if path.endswith('/create_lot'):
        boid = params['boid'][0]
        number = _BOIDS.get(boid)
        if number is None:
            return
        key = number if number not in target else number + '#' + new_id
        target[key] = dict(qty=1, lot_id=new_id, boid=boid, number=number)
    elif path.endswith('/update'):
        key = _find(target, params['lot_id'][0])
        if key is not None:
            value = target[key]
            if isinstance(value, dict):
                value['qty'] = int(params[field][0])
            else:
                target[key] = dict(qty=int(params[field][0]))
    elif path.endswith('/delete_lot'):
        key = _find(target, params['lot_id'][0])
        if key is not None:
            del target[key]


def transport(request):
    url = urlparse(request.full_url)
    path = url.path.removeprefix('/v1/')
    method = request.get_method()
    if method != 'GET' and (path.startswith('collection/') or path.startswith('wishlist/')):
        body = request.data
        if isinstance(body, bytes):
            body = body.decode('utf-8', 'replace')
        WRITES.append(dict(method=method, path=path, body=body))
        if _ACCOUNT == 'preview':
            _apply_write(path, parse_qs(body or url.query), str(9000 + len(WRITES)))
        return dict(status='Success', lot_id=str(9000 + len(WRITES)))
    collection, wanted = _account_data()
    if path == 'wishlist/lists':
        return [dict(wishlist_id=i, name=name, lot_count=str(lots)) for i, name, lots in WISHLISTS]
    if path == 'collection/lots':
        return list(_lots(collection))
    if path == 'wishlist/lots':
        wishlist_id = (parse_qs(url.query).get('wishlist_id') or [WISHLISTS[0][0]])[0]
        return list(_lots(wanted, wishlist_id=wishlist_id)) if wishlist_id == WISHLISTS[0][0] else []
    if path == 'catalog/id_lookup':
        number = parse_qs(url.query)['id'][0]
        boid = '9' + number.replace('-', '')
        _BOIDS[boid] = number
        return {'boids': [boid]}
    if path == 'user/details':
        return {'username': 'invented'}
    raise ValueError('the invented Brick Owl has no ' + path)


@contextmanager
def seams():
    """The invented key and Brick Owl, put back afterwards. The adapter keeps no spacing between its calls here: under the gate's frozen clock no
    time passes, so a spaced call would wait for ever."""
    from ..core.sources import base
    from ..core.sync import adapters
    saved_keys = {k: os.environ.get(k) for k in KEY}
    saved = base.transport, adapters.transport
    spacing = vars(adapters.BrickOwlUser).get('minimum_spacing')
    os.environ.update(KEY)
    base.transport = adapters.transport = transport
    adapters.BrickOwlUser.minimum_spacing = 0
    try:
        yield
    finally:
        base.transport, adapters.transport = saved
        if spacing is None:
            del adapters.BrickOwlUser.minimum_spacing
        else:
            adapters.BrickOwlUser.minimum_spacing = spacing
        for key, value in saved_keys.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _fresh_stamp():
    """Now on the real clock: the plans stay inside their 24 hours after the gate thaws the demo clock."""
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _clear_source_records(db):
    """Start a run at its own budget counter. The table is the adapter's; a world without it has nothing to clear."""
    try:
        db.execute('DELETE FROM main.source_record')
    except sqlite3.Error:
        pass


def _store_run(db, sync_run, run_id, account):
    """Stage one run from `account` and keep it, and the plans it read, under `run_id` with a fresh `created_at`."""
    global _ACCOUNT
    from ..core import sync
    from . import dataset
    _ACCOUNT = account
    run = sync_run.start(db, source='brickowl')
    stamp = _fresh_stamp()
    run = dict(run, id=run_id, created_at=stamp)
    for name in ('pull', 'send', 'parts'):
        if run.get(name):
            plan = sync.load_plan(db, run[name])
            plan['created_at'] = stamp
            sync._store_plan(db, plan)
    sync._store_plan(db, run)
    return run


def _apply_result(db, sync_run):
    """Apply the preview's chosen rows through the real run code, leaving the delete-a-lot row and the unmatched lot unticked, and record the form in the run so its page shows the same facts."""
    from ..core import sync
    run, plans = sync_run.load(db, RUN_RESULT)
    ids = [c['item_id'] for c in run.get('candidates', ()) if c.get('item_id')]
    run = sync_run.save_pick(db, RUN_RESULT, ids)
    plans = {name: (sync.load_plan(db, run[name]) if run.get(name) else None) for name in ('pull', 'send', 'parts')}
    form = {}
    for row in sync_run.rows(db, run, plans):
        options = {option['id'] for option in row['options']}
        choice = row.get('default')
        if choice is None and not row.get('deletes_lot') and row['state'] in ('add', 'send_add', 'change', 'differs') and 'send' in options:
            choice = 'send'       # a change or a send offered with no default; a row that deletes a lot there is left unticked
        if choice:
            form['choice:' + row['key']] = choice
    result = sync_run.apply(db, RUN_RESULT, form)
    run = sync_run.load(db, RUN_RESULT)[0]
    run['job_form'] = {'chosen': {key[len('choice:'):]: value for key, value in form.items()}}
    sync._store_plan(db, run)
    return result


def _restamp(db, sync_run):
    """The apply writes the run again; keep its `created_at` fresh and the run readable for the frame."""
    from ..core import sync
    run = sync_run.load(db, RUN_RESULT)[0]
    run['created_at'] = _fresh_stamp()
    sync._store_plan(db, run)


def _seed_calls(db):
    """Frame 73 reads "4: 2 read, 2 sent" because those are the replies recorded since the run began."""
    from ..core.transaction import transaction
    stamp = _fresh_stamp()
    rows = (
        ('collection/lots', 'collection/lots', 'r1'),
        ('wishlist/lots', 'wishlist/lots', 'r2'),
        ('collection/update', 'collection/update?lot_id=1', 's1'),
        ('wishlist/create_lot', 'wishlist/create_lot?boid=2', 's2'),
    )
    with transaction(db):
        for kind, key, digest in rows:
            db.execute('''INSERT INTO source_record(source, fetched_at, status, payload, digest, bytes, job_id, kind, key)
                          VALUES('brickowl', ?, 'success', '{}', ?, 2, NULL, ?, ?)''', (stamp, digest, kind, key))


def _seed_budget(db):
    """Frame 72 and 73: eight collection reads are already counted today, so the preview's budget line and the result's reads line show a counter.
    The counter is seeded under both the demo's frozen day and the real UTC day, because the page may be rendered under either clock."""
    from ..core.sources import base
    from ..core.transaction import transaction
    real = dt.datetime.now(dt.timezone.utc).date().isoformat()
    with transaction(db):
        for day in {base.day_of(), real}:
            db.execute('INSERT OR IGNORE INTO source_budget(source, day) VALUES(?, ?)', ('brickowl', day))
            db.execute('UPDATE source_budget SET used=? WHERE source=? AND day=?', (8, 'brickowl', day))


def _wish_8043(db):
    """Frame 72: 8043-1 is a wish here with a maximum price of 40 euro, and not on Brick Owl's wishlist."""
    from ..core import items
    from ..core.transaction import transaction
    from . import dataset
    with transaction(db):
        item = items.ensure(db, dataset.item_by(db, 'sets', '8043-1'))
        db.execute('''INSERT OR IGNORE INTO wish(id, wishlist_id, kind, item_id, color_id, quantity, condition, max_price, max_price_currency, added_at, updated_at)
                      VALUES('wish-8043-1', 'default', 'set', ?, NULL, 1, 'any', '40.00', 'EUR', ?, ?)''', (item, dataset.STAMP, dataset.STAMP))


def stage(store):
    """Link the first wishlist and stage the world's runs, at the demo's own now: `RUN_ID` for the pick step (frames 31, 32 and 71), `RUN_PREVIEW` for
    frame 72 and `RUN_RESULT` for frame 73. The preview and result runs use the invented account of frame 72; the result is applied through the run
    code, so its page shows the real stages. Each run starts from a cleared budget counter; the preview collection has the eight collection lots the
    result frame reports."""
    global _ACCOUNT
    from ..core import sync
    from . import dataset
    from ..core.admin import database
    from ..core.sync import run as sync_run
    patched = clock.freeze_clock()
    WRITES.clear()
    _BOIDS.clear()
    _STATE['collection'] = copy.deepcopy(PREVIEW_COLLECTION)
    _STATE['wanted'] = copy.deepcopy(PREVIEW_WANTED)
    try:
        with seams(), database(store) as db:
            db.execute("INSERT OR IGNORE INTO wishlist(id, name, sort, created_at) VALUES('christmas', 'Christmas', 9, ?)", (dataset.STAMP,))
            sync.link(db, 'brickowl', {'wishlists': [dict(wish_list='default', wishlist_id=WISHLISTS[0][0]), dict(wish_list='christmas', wishlist_id=WISHLISTS[1][0])]})
            sync.remember_wishlist_names(db, 'brickowl', {wid: name for wid, name, _ in WISHLISTS})
            _wish_8043(db)
            for run_id, account in ((RUN_ID, 'pick'), (RUN_PREVIEW, 'preview'), (RUN_RESULT, 'preview')):
                _clear_source_records(db)
                _store_run(db, sync_run, run_id, account)
            _apply_result(db, sync_run)
            _restamp(db, sync_run)
            _seed_calls(db)
            _seed_budget(db)
            db.commit()   # _restamp leaves a transaction open; without this the restamp and the seeded counter are lost when the store closes
    finally:
        _ACCOUNT = 'preview'
        clock.thaw_clock(patched)


class Layer(frames.Layer):
    """The frames collection plus the catalogue entry of 31109-1 Pirate Ship (frame 72's new set at Brick Owl; no copy is owned)."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        first = self.catalogue[0]
        self.catalogue.append(dict(set='31109-1', name='Pirate Ship', year=2022, theme_id=first['theme_id'], theme_path=first['theme_path'], parts=1264))


def layer(folder=real.FOLDER, pictures=False):
    return Layer(folder, pictures, runner=True)
