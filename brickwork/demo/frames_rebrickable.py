"""The world `frames-rebrickable`: the Rebrickable frames 20 and 21 of design/screens-b (later also 22, 23, 24 and 47), with an invented Rebrickable.
Rebrickable is answered here and never called: four set lists with the frames' names and sizes, the wishlist list, two part lists, three Lost Parts rows
for 7213-1, and the sets the pick step of frame 21 names. The run of frame 21 is staged through `core.sync.run.start` and kept under a fixed id, so the
page has a fixed path, and the Lost Parts receipt is a real pull.

The two catalogue-only sets (31109-1 and 21318-1) carry the frames' number and name, but their year and parts are invented (2020/1260 and 2019/3036);
their theme_id and theme_path are copied from 31120-1 because the demo catalogue has no Ideas theme. They are the only values here not taken from a
frame.

The static demo (export.py) uses the same fake with lists of the real world's sets only (`DemoRemote`) and stages one result and one preview (`stage_demo`)."""
from contextlib import contextmanager
import base64
import copy
import json
import os
from urllib.parse import parse_qs, urlparse

from . import clock, frames

RUN_PICK = '5310' * 8
RUN_PREVIEW = '5320' * 8
RUN_NAMES = '5470' * 8
RUN_RUNNING = '5230' * 8
RUN_RESULT = '5240' * 8
RUN_ID = RUN_PICK
LOST_RECEIPT = 233
LOST_PATH = '/workbench/sync/rebrickable?pulled=' + str(LOST_RECEIPT)
TOKEN = 'rbusertoken0123456789abcdef'
FERNET_KEY = base64.urlsafe_b64encode(b'frames-rebrickable-invented-key!').decode()   # invented, built here so no key-shaped literal sits in the file
ENV = {'BW_REBRICKABLE_API_KEY': 'invented-rebrickable-key', 'BW_SECRET_KEY': FERNET_KEY, 'BW_REBRICKABLE_USER_TOKEN': TOKEN}


def raw(set_no, part, colour, quantity, spare=False, number=1):
    """One result of the Lost Parts reply in the shape `parse_lost_part` assumes."""
    return dict(lost_part_id=number, lost_quantity=quantity,
                inv_part=dict(id=number, inv_part_id=number, part=dict(part_num=part, name='Invented'), color=dict(id=colour, name='Invented'),
                              set_num=set_no, quantity=9, is_spare=spare, element_id=None))


class Remote:
    """The invented Rebrickable of frames 20 and 21, holding what the four fake Rebrickables of the tests hold in one place."""

    NAMES = {
        '7213-1': 'Off-Road Fire Truck & Fireboat', '7938-1': 'Passenger Train', '10254-1': 'Winter Holiday Train',
        '10210-1': 'Imperial Flagship', '31120-1': 'Medieval Castle', '8043-1': 'Motorized Excavator',
        '21028-1': 'New York City', '31109-1': 'Pirate Ship', '21318-1': 'Tree House',
    }
    # `num_sets` is what the page shows (the frames' sizes); the entries are kept small so a set in two lists adds no extra rows
    LISTS = {
        1: ('Main collection', 5, {'7213-1': 1, '31109-1': 1, '7938-1': 1, '10210-1': 1, '8043-1': 1}),
        2: ('Bought 2026', 2, {'21028-1': 1}),
        3: ('Lent to a friend', 1, {}),
        9: ('Wishlist', 1, {'21318-1': 1}),
    }
    PART_LISTS = {31: ('Bulk bin', 1830), 32: ('Sorted Technic', 640)}
    PARTS = {31: [('3001', 4, 24), ('3023', 71, 40)], 32: []}
    LOST = [raw('7213-1', '3001', 4, 2, number=1), raw('7213-1', '3023', 71, 2, number=2),
            raw('7213-1', '3001', 4, 1, spare=True, number=3),
            raw('7938-1', '3001', 4, 1, number=4), raw('7938-1', '3023', 71, 1, number=5)]

    def __init__(self):
        self.lists = {i: dict(sets) for i, (_name, _count, sets) in self.LISTS.items()}
        self.num_sets = {i: count for i, (_name, count, _sets) in self.LISTS.items()}
        self.names = {i: name for i, (name, _c, _s) in self.LISTS.items()}
        self.removed = set()
        self.lost = [dict(row) for row in self.LOST]
        self.calls = []
        self.token_reply = {'user_token': TOKEN}

    def lost_calls(self):
        return [c for c in self.calls if c[1].endswith('/lost_parts/')]

    def __call__(self, request):
        url = urlparse(request.full_url)
        method = request.get_method()
        body = parse_qs(request.data.decode()) if request.data else {}
        self.calls.append((method, url.path, body))
        path = url.path.removeprefix('/api/v3/users/')
        if path == '_token/':
            return dict(self.token_reply)
        token, rest = path.split('/', 1)
        if token != TOKEN:
            from ..core.sources import base
            reply = base.Reply(json.dumps({'detail': 'Invalid token.'}))
            reply.status = 401
            return reply
        parts = rest.strip('/').split('/')
        if parts == ['setlists']:
            return {'count': len(self.lists) - len(self.removed), 'next': None, 'results': [
                {'id': i, 'name': self.names[i], 'num_sets': self.num_sets[i]}
                for i in self.lists if i not in self.removed]}
        if parts == ['lost_parts']:
            assert method == 'GET', ('the frames never send Lost Parts', method, url.path)
            return {'count': len(self.lost), 'next': None, 'previous': None, 'results': copy.deepcopy(self.lost)}
        if parts == ['partlists']:
            return {'count': len(self.PART_LISTS), 'next': None, 'results': [
                {'id': i, 'name': name, 'num_parts': count} for i, (name, count) in self.PART_LISTS.items()]}
        if len(parts) == 3 and parts[0] == 'partlists' and parts[2] == 'parts':
            rows = self.PARTS[int(parts[1])]
            return {'count': len(rows), 'next': None, 'results': [
                {'quantity': q, 'part': {'part_num': p}, 'color': {'id': c}, 'element_id': None} for p, c, q in rows]}
        assert len(parts) in (3, 4) and parts[0] == 'setlists' and parts[1].isdigit() and int(parts[1]) in self.lists, ('unknown Rebrickable path', method, url.path)
        list_id = int(parts[1])
        if len(parts) == 3 and method == 'GET':
            return {'count': len(self.lists[list_id]), 'next': None, 'results': [
                {'list_id': list_id, 'quantity': q, 'include_spares': True,
                 'set': {'set_num': n, 'name': self.NAMES.get(n, 'Invented')}} for n, q in self.lists[list_id].items()]}
        if len(parts) == 3 and method == 'POST':
            self.lists[list_id][body['set_num'][0]] = int(body['quantity'][0])
            return {'quantity': int(body['quantity'][0])}
        number = parts[3]
        assert number in self.lists[list_id], ('a change to a set that is not on the list', method, url.path)
        if method == 'PUT':
            self.lists[list_id][number] = int(body['quantity'][0])
            return {'quantity': int(body['quantity'][0])}
        if method == 'DELETE':
            del self.lists[list_id][number]
            return ''
        raise AssertionError((method, url.path))


FAKE = Remote()


class DemoRemote(Remote):
    """The same fake for the static demo: its lists hold only sets of the `real` world, and each stated count is what the list holds."""

    LISTS = {
        1: ('Main collection', 4, {'7213-1': 1, '7938-1': 1, '10210-1': 1, '8043-1': 1}),
        2: ('Bought 2026', 1, {'21028-1': 1}),
        3: ('Lent to a friend', 0, {}),
        9: ('Wishlist', 2, {'6382-1': 1, '6985-1': 1}),
    }
    PART_LISTS = {31: ('Bulk bin', 64), 32: ('Sorted Technic', 0)}
    # lines of the real part lists; 7213-1 has two copies, so the preview asks which one
    LOST = [raw('7938-1', '3020', 0, 2, number=1), raw('7938-1', '4032a', 14, 1, number=2),
            raw('7213-1', '3004', 4, 2, number=3), raw('7213-1', '30136', 72, 1, number=4)]

    def __init__(self):
        from . import real
        super().__init__()
        # the two wished sets carry the names the real world uses, read here so the frames world never needs the real sets' data
        self.NAMES = dict(Remote.NAMES, **{e['set']: e['name'] for e in real.snapshot()['wished'] if e['set'] in ('6382-1', '6985-1')})


@contextmanager
def seams(remote=None):
    """The invented key, secret and user token and the fake Rebrickable (`remote`, else the shared FAKE), put back afterwards. The Lost Parts send lock stays as the app ships it
    (#525): the pages offer Lost Parts only Into or Off, never a direction the run ignores. The adapter keeps no spacing here:
    under the gate's frozen clock no time passes, so a spaced call would wait for ever."""
    from ..core.sources import base
    from ..core.sync import adapters
    saved_keys = {k: os.environ.get(k) for k in ENV}
    saved = base.transport, adapters.transport
    spacing = vars(adapters.RebrickableUser).get('minimum_spacing')
    os.environ.update(ENV)
    base.transport = adapters.transport = FAKE if remote is None else remote
    adapters.RebrickableUser.minimum_spacing = 0
    try:
        yield
    finally:
        base.transport, adapters.transport = saved
        if spacing is None:
            del adapters.RebrickableUser.minimum_spacing
        else:
            adapters.RebrickableUser.minimum_spacing = spacing
        for key, value in saved_keys.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


FORM = {
    'owned_dir': 'both', 'wishlist_dir': 'both', 'parts_dir': 'into', 'lost_dir': 'into',
    'owned': [1, 2], 'wishlist': 9, 'send_to': 1, 'wish_list': 'default',
    'part_lists': [31], 'lost_rule': 'per_part', 'send_rule': 'per_part', 'keep_list_names': False,
    # The route turns the form's `list_name:set:<id>` into names['set:<id>'].
    'names': {'set:1': 'Main collection', 'set:2': 'Bought 2026', 'set:3': 'Lent to a friend', 'set:9': 'Wishlist',
              'part:31': 'Bulk bin', 'part:32': 'Sorted Technic'},
}


def link(db):
    """Save the choices of frame 20 through the app's own call. The user token is in the environment, which `keys.credentials` reads."""
    from ..core.sync import run as sync_run
    sync_run.save_choices(db, copy.deepcopy(FORM))


class RebrickableLayer(frames.Layer):
    """The demo catalogue plus the two sets that only frame 22's pick list names; they are not in `self.sets`."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base = next(entry for entry in self.catalogue if entry['set'] == '31120-1')
        for number, name, year, parts in (('31109-1', 'Pirate Ship', 2020, 1260), ('21318-1', 'Tree House', 2019, 3036)):
            self.catalogue.append({'set': number, 'name': name, 'year': year, 'parts': parts,
                                   'theme_id': base['theme_id'], 'theme_path': base['theme_path']})


def layer():
    """The world's catalogue: the demo's own plus the two catalogue-only sets."""
    return RebrickableLayer()


PICK_ROWS = ('7213-1', '7938-1', '10254-1', '10210-1', '31120-1', '8043-1', '21028-1')      # frame 21's seven rows, in its order
PICK_TICKED = ('7213-1', '7938-1', '10254-1', '31120-1')


def stage_pick(db, run):
    """Frame 21 draws seven sets, four of them ticked. The sets this world links that the frame does not draw (the two catalogue-only sets and 6542-1
    here) are left out of this run's list, and the rows are in the frame's order."""
    from . import dataset
    by_number = {c['number']: c for c in run['candidates']}
    run['candidates'] = [by_number[number] for number in PICK_ROWS]
    run['picked'] = sorted(by_number[number]['item_id'] for number in PICK_TICKED)
    return run


def stage_preview(db):
    """Stage frame 22's preview: the baseline it compares against and the run it shows."""
    from ..core import sync
    from ..core.sync import run as sync_run
    from . import dataset

    def copies(number):
        return db.execute(
            'select count(*) from main.copy c join main.item i on i.id = c.item_id '
            'where i.born_key = ? and c.archived_at is null', (number,)).fetchone()[0]

    def listed(number):
        return sum(sets.get(number, 0) for sets in FAKE.lists.values())

    owned_remote, owned_here = {}, {}
    for number in ('7938-1', '10210-1', '8043-1', '21028-1'):
        key = str(dataset.item_by(db, 'sets', number))
        owned_remote[key] = listed(number)
        owned_here[key] = copies(number)
    for number, remote, here in (('7213-1', 2, 1), ('31120-1', 1, 1)):
        key = str(dataset.item_by(db, 'sets', number))
        owned_remote[key] = remote
        owned_here[key] = here
    sync._put(db, 'rebrickable', 'baseline', dict(
        at=sync.now().isoformat(),
        remote={'owned': owned_remote, 'wanted': {}},
        here={'owned': owned_here, 'wanted': {}}))
    # Frame 22 (#798): a real previous pull for this source, read from the last_pull state by sync.status, so the head names its day and time and the lede its day.
    from datetime import timedelta
    sync._put(db, 'rebrickable', 'last_pull', dict(at=(sync.now() - timedelta(days=1)).isoformat()))

    run = sync_run.start(db)
    sync._store_plan(db, dict(run, id=RUN_PREVIEW))
    wanted = {dataset.item_by(db, 'sets', number) for number in
              ('7213-1', '7938-1', '10254-1', '31120-1', '31109-1', '21318-1')}
    sync_run.save_pick(db, RUN_PREVIEW, [c['item_id'] for c in run['candidates'] if c['item_id'] in wanted])


def stage_names(db):
    """Give the copies their old list names, then stage frame 47's run against the renamed and removed lists."""
    from ..core import sync
    from ..core.sync import run as sync_run
    from ..store4 import origins

    def copies(number, first=False):
        rows = db.execute(
            'select c.id from main.copy c join main.item i on i.id = c.item_id '
            'where i.born_key = ? and c.archived_at is null order by c.id', (number,)).fetchall()
        return [row[0] for row in (rows[:1] if first else rows)]

    at = sync.now().isoformat()
    for number in ('7938-1', '10210-1', '31120-1', '8043-1'):
        for copy_id in copies(number):
            origins.touch(db, 'copy', copy_id, 'rebrickable', at=at,
                          list_key='1', list_name='Main collection')
    for copy_id in copies('7213-1', first=True):
        origins.touch(db, 'copy', copy_id, 'rebrickable', at=at,
                      list_key='1', list_name='Main collection')
    for number in ('21028-1', '10254-1'):
        for copy_id in copies(number):
            origins.touch(db, 'copy', copy_id, 'rebrickable', at=at,
                          list_key='2', list_name='Bought 2026')
    for copy_id in copies('7938-1'):
        origins.touch(db, 'copy', copy_id, 'rebrickable', at=at,
                      list_key='3', list_name='Lent to a friend')

    try:
        FAKE.names[1] = 'Home collection'
        FAKE.removed = {2}
        # The list lines exist only while the keep_list_names switch is on.
        # Loose stock and Lost Parts are off for this run: the list names are the only work, the card-only cut.
        sync_run.save_choices(db, dict(copy.deepcopy(FORM), owned=[1, 3], keep_list_names=True, parts_dir='off', lost_dir='off', part_lists=[]))
        run = sync_run.start(db)
        # Frame 47 is the card-only cut: the list names are all that differs, so the picked sets are two that are the same on both sides.
        same = [c['item_id'] for c in run['candidates'] if c['number'] in ('10210-1', '8043-1')]
        sync._store_plan(db, dict(run, id=RUN_NAMES))
        sync_run.save_pick(db, RUN_NAMES, same)
    finally:
        FAKE.names[1] = 'Main collection'
        FAKE.removed = set()
        sync_run.save_choices(db, copy.deepcopy(FORM))


def stage_state(db):
    """Stage frame 23's running run and frame 24's finished run by hand."""
    import json
    from datetime import timedelta
    from ..core import sync
    from ..core.sync import run as sync_run, run_job

    now = sync.now()
    stamp = now.isoformat()
    base = sync.load_plan(db, RUN_PREVIEW, 'run')
    event_id = db.execute("INSERT INTO event(at, via, actor, entity_kind, entity_id, field, old_value, new_value, operation_key) VALUES(?, 'app', NULL, 'sync_run', ?, 'applied', NULL, 'staged for frame 24', ?)", (stamp, RUN_RESULT, RUN_RESULT)).lastrowid

    job_id = db.execute(
        "INSERT INTO job(source, kind, item_id, state, payload, via, actor, created_at, updated_at) "
        "VALUES('rebrickable', ?, NULL, 'running', ?, 'app', NULL, ?, ?)",
        (run_job.KIND, json.dumps({'run': RUN_RUNNING}), stamp, stamp),
    ).lastrowid
    sources = json.dumps(['rebrickable'])
    for name, position, state, count, total in (('pull', 0, 'running', 4, 5), ('send', 1, 'queued', 0, 2)):
        db.execute(
            "INSERT INTO job_step(job_id, name, position, sources, source, state, count, total, updated_at) "
            "VALUES(?, ?, ?, ?, 'rebrickable', ?, ?, ?, ?)",
            (job_id, name, position, sources, state, count, total, stamp),
        )
    sync._store_plan(db, dict(
        base,
        id=RUN_RUNNING,
        job=job_id,
        applying=stamp,
        queued=stamp,
        job_progress=dict(now='Bulk bin, 2nd loose lot', started_at=(now - timedelta(seconds=4)).isoformat(), calls=[]),
        stages={'pull': {'status': 'started'}},
    ))

    sync._store_plan(db, dict(
        base,
        id=RUN_RESULT,
        applied=dict(at=now.isoformat(), events=[event_id], counts={}),
        stages={
            'pull': {'status': 'done', 'counts': dict(copies=1, wishes_added=1, stock=2, lost_added=3, lost_replaced=0, lost_sets=1)},
            'send': {
                'status': 'done',
                'rows': 2,
                'counts': {'sent': 1, 'failed': 1},
                'results': [
                    {'key': 'owned:6', 'result': 'sent'},
                    {'key': 'owned:2', 'result': 'failed', 'detail': 'Rebrickable did not answer'},
                ],
            },
        },
    ))


def second_copy(db):
    """The second copy of 7213-1, the one Lost Parts marks."""
    return db.execute("SELECT c.id FROM main.copy c JOIN main.item i ON i.id = c.item_id WHERE i.born_key = '7213-1' AND c.archived_at IS NULL "
                      "ORDER BY c.created_at, c.id").fetchall()[1][0]


def stage_fit(db):
    """Frame 22 shows "Mark the parts on" with Copy 2 selected: of the two copies of 7213-1 only the second holds lines for the parts Lost Parts
    names (3001 red, its spare, 3023 light bluish gray), so only it fits and is preselected."""
    copy_id = second_copy(db)
    for part, colour, spare in (('3001', '4', 0), ('3001', '4', 1), ('3023', '71', 0)):
        item = db.execute("SELECT id FROM main.item WHERE born_provider = 'rebrickable' AND born_key = ?", (part,)).fetchone()[0]
        color = db.execute("SELECT id FROM main.color WHERE born_provider = 'rebrickable' AND born_key = ?", (colour,)).fetchone()[0]
        db.execute("INSERT OR IGNORE INTO main.copy_part(copy_id, item_id, color_id, is_spare, quantity) VALUES(?, ?, ?, ?, 4)", (copy_id, item, color, spare))


def stage_lost_pull(db):
    """Run the app's pull for the Lost Parts step only and return its receipt event id (#815)."""
    from ..core import sync
    copy_id = second_copy(db)
    row = db.execute("SELECT * FROM main.sync_state WHERE source = 'rebrickable'").fetchone()
    saved = dict(row) if row is not None else None
    # The page at rest (b18) names the newest pull in its head, from last_pull, which frame 22 stages a day back, and lists this receipt under
    # Last runs: the pull runs at that same instant, so both say the same day (#525). Events are append-only, so the clock moves, not the row.
    from datetime import timedelta
    frozen = clock.FIXED_NOW
    clock.FIXED_NOW = frozen - timedelta(days=1)
    try:
        plan = sync.plan_pull(db, 'rebrickable')
        result = sync.apply_pull(db, plan['id'], [], picks={'7213-1': copy_id})
    finally:
        clock.FIXED_NOW = frozen
    # The pull writes the sync state, frame 22 shows the frames' own state, so the staged values are put back; the receipt and the marks stay.
    if saved is not None:
        cols = [col for col in saved if col != 'source']
        db.execute(
            f"UPDATE main.sync_state SET {', '.join(f'{col} = ?' for col in cols)} WHERE source = 'rebrickable'",
            [saved[col] for col in cols],
        )
    event_id = result['event_id']
    if result['counts'].get('lost_added') != 3:
        raise ValueError(f"lost pull marked {result['counts'].get('lost_added')} parts, the card shows 3")
    if event_id != LOST_RECEIPT:
        raise ValueError(f'lost pull receipt is event {event_id}, LOST_RECEIPT must be {event_id}')
    return event_id


def stage(store):
    """Link frame 20's choices and stage frame 21's run, at the demo's own now, committing before the store closes."""
    from ..core import sync
    from ..core.admin import database
    from ..core.sources import base
    from ..core.sync import run as sync_run
    patched = clock.freeze_clock()
    try:
        with seams(), database(store) as db:
            # Clear the demo's missing marks: they would make twelve Lost Parts send rows that no frame shows.
            db.execute('UPDATE copy_part SET missing = 0 WHERE missing > 0 AND retired_at IS NULL')
            # Frame 20 names the wishlist "Wanted"; use that name here too.
            db.execute("UPDATE wishlist SET name = 'Wanted' WHERE id = 'default'")
            # Frame 22's "Put in" reads "Lot · Bulk bin"; with no stock rows the loose rows stay "here 0".
            db.execute("INSERT INTO lot(id, name, created_at, updated_at) VALUES('5320-bulk-bin', 'Bulk bin', ?, ?)",
                       (sync.now().isoformat(), sync.now().isoformat()))
            stage_fit(db)
            link(db)
            sync._store_plan(db, dict(stage_pick(db, sync_run.start(db)), id=RUN_ID))
            stage_preview(db)
            stage_names(db)
            stage_state(db)
            stage_lost_pull(db)
            # The frames show 140 of 1,000 used today.
            day = base.day_of()
            db.execute("INSERT OR IGNORE INTO source_budget(source, day) VALUES('rebrickable', ?)", (day,))
            db.execute("UPDATE source_budget SET used = 140 WHERE source = 'rebrickable' AND day = ?", (day,))
            db.commit()
    finally:
        clock.thaw_clock(patched)


def stage_demo(store):
    """The static demo's one result and one preview, made by the app's own calls. The caller holds `seams(DemoRemote())` and the frozen clock."""
    from werkzeug.datastructures import MultiDict
    from ..core import sync
    from ..core.admin import database
    from ..core.sync import run as sync_run
    with database(store) as db:
        link(db)
        run = sync_run.start(db)
        sync._store_plan(db, dict(run, id=RUN_RESULT))
        ids = {c['number']: c['item_id'] for c in run['candidates']}
        missing = [number for number in ('10254-1', '6382-1') if number not in ids]
        if missing:
            raise ValueError(f'demo sync: the run offers no set {", ".join(missing)}')
        sync_run.save_pick(db, RUN_RESULT, [ids['10254-1'], ids['6382-1']])
        run, plans = sync_run.load(db, RUN_RESULT)
        form = MultiDict([(f"choice:owned:{ids['10254-1']}", 'send'), (f"choice:wanted:{ids['6382-1']}", 'pull'),
                          ('part', sync_run.part_rows(plans)[0]['key'])])
        run = sync_run.apply(db, RUN_RESULT, form, via='app')
        # a stage is `done` with failed rows too: the public demo must show exactly this result
        wanted = {'pull': dict(copies=0, stock=0, wishes_added=1, wishes_changed=0), 'parts': dict(rows=1, pieces=24, lots_made=1), 'send': dict(sent=1)}
        found = {name: (run['stages'].get(name) or {}).get('counts') for name in wanted}
        if found != wanted or any(run['stages'][name]['status'] != 'done' for name in wanted):
            raise RuntimeError(f'demo sync: the result run is not the expected one: {run["stages"]}')
        sync._store_plan(db, dict(sync_run.start(db), id=RUN_PREVIEW))      # never applied
        db.commit()


DEMO_PATHS = {
    'preview': '/workbench/sync/rebrickable/run/' + RUN_PREVIEW + '/preview',
    'result': '/workbench/sync/rebrickable/run/' + RUN_RESULT + '/result',
}


TARGET_PATHS = {
    '20-rebrickable-choose-what': '/workbench/sync/rebrickable/choose',
    '21-rebrickable-pick-sets': '/workbench/sync/rebrickable/run/' + RUN_PICK + '/pick?by=theme',      # frame 21 draws the pick by theme
    '22-rebrickable-preview': '/workbench/sync/rebrickable/run/' + RUN_PREVIEW + '/preview',
    '23-rebrickable-run': '/workbench/sync/rebrickable/run/' + RUN_RUNNING + '/progress',
    '24-rebrickable-result': '/workbench/sync/rebrickable/run/' + RUN_RESULT + '/result',
    '47-rebrickable-preview-sources': '/workbench/sync/rebrickable/run/' + RUN_NAMES + '/preview',
}
