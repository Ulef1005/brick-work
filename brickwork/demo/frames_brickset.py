"""The world `frames-brickset`: screen b25 (/workbench/sync/brickset), with an invented Brickset.
Brickset is answered here and never called: the account's API key and user hash are saved in the collection's own key store (never the environment),
the owned and wanted set directions are saved, a previous run is staged a day back through `core.sync.run`, and the daily budget is set."""
from contextlib import contextmanager
import base64
import copy
import json
import os
from urllib.parse import parse_qs

from . import clock, frames

RUN_ID = '5250' * 8
API_KEY = 'invented-brickset-key'
HASH = 'bsuserhash0123456789'
PASSWORD = 'invented-brickset-password'
FERNET_KEY = base64.urlsafe_b64encode(b'frames-brickset-invented-key-32!').decode()   # invented, built here so no key-shaped literal sits in the file
ENV = {'BW_SECRET_KEY': FERNET_KEY}


class Remote:
    """The invented Brickset of b25, matching the demo collection's seven sets with one wanted set for the staged run."""

    IDS = {
        '7213-1': 1001, '7938-1': 1002, '10254-1': 1003,
        '10210-1': 1004, '31120-1': 1005, '8043-1': 1006, '21028-1': 1007,
    }
    OWNED = {
        '7213-1': (1001, 2), '7938-1': (1002, 1), '10254-1': (1003, 1),
        '10210-1': (1004, 1), '31120-1': (1005, 1), '8043-1': (1006, 1), '21028-1': (1007, 1),
    }
    WANTED = {'10254-1': 1003}

    def __init__(self):
        self.owned = dict(self.OWNED)
        self.wanted = dict(self.WANTED)
        self.qty_wanted = {}
        self.notes = {}
        self.flags = {}
        self.labels = []
        self.ratings = {}
        self.priorities = {}
        self.ids = dict(self.IDS)
        self.minifigs = {}
        self.calls = []

    def __call__(self, request):
        method = request.full_url.rsplit('/', 1)[1].split('?', 1)[0]
        raw_body = request.data.decode() if isinstance(request.data, bytes) else (request.data or '')
        body = {k: v[0] for k, v in parse_qs(raw_body).items()}
        self.calls.append((method, body))
        if method == 'checkKey':
            return {'status': 'success'}
        if method == 'login':
            if body.get('password') != PASSWORD:
                return {'status': 'error', 'message': 'Invalid username and/or password'}
            return {'status': 'success', 'hash': HASH}
        if body.get('userHash') != HASH:
            return {'status': 'error', 'message': 'Invalid user hash'}
        if method == 'checkUserHash':
            return {'status': 'success'}
        if method == 'getUserFlagLabels':
            return {'status': 'success', 'matches': len(self.labels), 'flags': self.labels}
        if method == 'getSets':
            params = json.loads(body['params'])

            def row(number, set_id, qty=None, wanted_qty=None):
                n, v = number.rsplit('-', 1)
                collection = {
                    'qtyOwned': qty or 0,
                    'notes': self.notes.get(number, ''),
                    'rating': self.ratings.get(number, 0),
                    'wantedPriority': self.priorities.get(number, 1),
                    'flags': [{'flagNo': f, 'value': f in self.flags.get(number, ())} for f in range(1, 9)] if number in self.flags else [],
                }
                if wanted_qty is not None:
                    collection['qtyWanted'] = wanted_qty
                return {'setID': set_id, 'number': n, 'numberVariant': int(v), 'collection': collection}

            if params.get('owned'):
                rows = [row(n, i, q) for n, (i, q) in self.owned.items()]
            elif params.get('wanted'):
                rows = [row(n, i, wanted_qty=self.qty_wanted.get(n, 1)) for n, i in self.wanted.items()]
            else:
                rows = [row(n, self.ids[n]) for n in params['setNumber'].split(',') if n in self.ids]
            return {'status': 'success', 'matches': len(rows), 'sets': rows}
        if method == 'getMinifigCollection':
            params = json.loads(body['params'])
            rows = [
                dict(minifigNumber=number, name=fig.get('name', ''),
                     ownedLoose=fig.get('loose', 0), ownedInSets=fig.get('in_sets', 0),
                     ownedTotal=fig.get('loose', 0) + fig.get('in_sets', 0), wanted=bool(fig.get('wanted')))
                for number, fig in self.minifigs.items()
                if (params.get('owned') and (fig.get('loose', 0) > 0 or fig.get('in_sets', 0) > 0))
                or (params.get('wanted') and fig.get('wanted'))
            ]
            return {'status': 'success', 'matches': len(rows), 'minifigs': rows}
        if method == 'setCollection':
            params = json.loads(body['params'])
            number = next(n for n, i in self.ids.items() if i == int(body['SetID']))
            if 'own' in params:
                if params['own']:
                    self.owned[number] = (int(body['SetID']), params['qtyOwned'])
                else:
                    self.owned.pop(number, None)
            if params.get('qtyWanted'):
                self.wanted[number] = int(body['SetID'])
                self.qty_wanted[number] = params['qtyWanted']
            if 'want' in params:
                if params['want']:
                    self.wanted[number] = int(body['SetID'])
                else:
                    self.wanted.pop(number, None)
                    self.qty_wanted.pop(number, None)
            if 'notes' in params:
                self.notes[number] = params['notes']
            for key, value in params.items():
                if key.startswith('flag'):
                    (self.flags.setdefault(number, set()).add if value else self.flags.setdefault(number, set()).discard)(int(key[4:]))
            return {'status': 'success'}
        raise AssertionError(method)


FAKE = Remote()


@contextmanager
def seams():
    """The invented Fernet key and the fake Brickset, put back afterwards. Every `BW_BRICKSET_*` variable (the source keys and the daily budget)
    is taken out of the environment while it runs, so the world shows only what the key store holds. The adapter keeps no spacing here:
    under the gate's frozen clock no time passes, so a spaced call would wait for ever."""
    from ..core.sources import base
    from ..core.sync import adapters
    cleared = [k for k in os.environ if k.startswith('BW_BRICKSET_')]
    saved_keys = {k: os.environ.get(k) for k in (*ENV, *cleared)}
    saved = base.transport, adapters.transport
    spacing = vars(adapters.BricksetUser).get('minimum_spacing')
    os.environ.update(ENV)
    for key in cleared:
        os.environ.pop(key, None)
    base.transport = adapters.transport = FAKE
    adapters.BricksetUser.minimum_spacing = 0
    try:
        yield
    finally:
        base.transport, adapters.transport = saved
        if spacing is None:
            del adapters.BricksetUser.minimum_spacing
        else:
            adapters.BricksetUser.minimum_spacing = spacing
        for key, value in saved_keys.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

FORM = {'owned_dir': 'both', 'wishlist_dir': 'both', 'wish_list': 'default'}


def link(db, sync_run):
    """Save Brickset's choices through the app's own call."""
    sync_run.save_choices(db, copy.deepcopy(FORM), source='brickset')


def layer():
    """The world's catalogue and collection: the demo frames layer with no extra catalogue rows."""
    return frames.Layer()


def stage_run(db, sync_run):
    """Stage a finished Brickset run a day back so the page shows its last run and receipt."""
    from datetime import timedelta
    from ..core import sync
    frozen = clock.FIXED_NOW
    clock.FIXED_NOW = frozen - timedelta(days=1)
    try:
        run = sync_run.start(db, source='brickset')
        sync._store_plan(db, dict(run, id=RUN_ID))
        picked = [c['item_id'] for c in run['candidates']]
        if not picked:
            raise ValueError('the staged Brickset run found no candidates; the page would show an empty last run')
        sync_run.save_pick(db, RUN_ID, picked)
        sync_run.apply(db, RUN_ID, {f'choice:wanted:{item_id}': 'pull' for item_id in picked})
    finally:
        clock.FIXED_NOW = frozen


def stage(store):
    """Connect Brickset in the key store, save choices and stage a last run, committing before the store closes."""
    from ..core import keys
    from ..core.admin import database
    from ..core.sources import base
    from ..core.sync import run as sync_run   # imported before the freeze, as the other worlds do
    FAKE.__init__()   # a fresh invented Brickset for every build; its call log stays for the caller to check
    patched = clock.freeze_clock()
    try:
        with seams(), database(store) as db:
            keys.save(db, 'brickset', {'key': API_KEY})
            keys.save(db, 'brickset_user', {'hash': HASH})
            link(db, sync_run)
            stage_run(db, sync_run)
            day = base.day_of()
            db.execute("INSERT OR IGNORE INTO source_budget(source, day) VALUES('brickset', ?)", (day,))
            db.execute("UPDATE source_budget SET used = 12 WHERE source = 'brickset' AND day = ?", (day,))
            db.commit()
    finally:
        clock.thaw_clock(patched)


TARGET_PATHS = {
    '25-brickset': '/workbench/sync/brickset',
}
