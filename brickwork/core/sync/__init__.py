"""Collection sync with Rebrickable, Brickset and Brick Owl (#10, #522) on the 4.0 store (M.8j, issue #110; design 3.5, 5.2): owned sets and wanted sets,
pull and send.

Pull imports what the site has and Brick Work lacks, row by row, in one undoable transaction; it deletes here only a removal row (#798) the person ticked. Send writes counts
there after a review; removals only when ticked; Brick Work's Undo cannot reverse a remote change. One copy here is one physical unit;
the sites hold quantities. Copies' condition, completeness, box, instructions and storage never leave Brick Work; a wish's condition and maximum price do go to Brick Owl.

Every row speaks an item id. A remote set number is a Rebrickable number (Brickset's `number-variant` is the same numbering): it is
translated to an item by its born key, else by one confirmed BrickLink link, and an item is placed by its current kind (design 3.5): a
set becomes a copy (design 4.3's preselection, as Add), every other kind becomes stock of that kind. Sending names an item by its born
key or through `items.bricklink_key`; an item with no number at all is left out and listed as not on the site.

State per source lives in `sync_state` (link, baseline, last pull, last send; the migration carries only the link, so the first sync
after the cutover shows a full comparison and `_changed_both` has nothing to compare against). Plans are JSON files under data/sync/ and
expire after 24 hours; whether a plan was applied is the `plan` table's (`core/plans.py`)."""
from contextlib import contextmanager
import json
import logging
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from uuid import uuid4

from ...store4 import origins, pending
from ...store4.connect import as_current, has_catalogue, now as store_now
from .. import errors, items, keys, lending, stock
from .. import undo as undoing
from ..admin import audit, audit_returning_id
from ..custom_items import NOT_SENT, REFUSED as CUSTOM_REFUSED, without
from ..sources.base import KeyRejected, SourceError, WaitingForBudget, now
from ..transaction import transaction
from . import adapters, bricklink_stock, brickowl_run, brickset_fields, loose_stock, lost_parts, removal

LOG = logging.getLogger(__name__)

SOURCES = ('rebrickable', 'brickset', 'brickowl')
LABELS = {'rebrickable': 'Rebrickable', 'brickset': 'Brickset', 'brickowl': 'Brick Owl'}
UNANSWERED = 'Brick Owl did not answer for this set: the next run asks again.'      # #883: one reason, shared with the sync pages
SLOWED = 'Brick Owl asked to slow down: the next run asks again.'
NOT_ASKED = 'Brick Owl was not asked about this set yet: the budget resets tomorrow.'
# #883: a set the id lookup could not settle; the pick and result pages name it with its reason. The two texts without
# a full stop are how plans stored before #883 carry them (a plan lives up to PLAN_TTL).
HELD_BACK = (UNANSWERED, SLOWED, NOT_ASKED, SLOWED[:-1], NOT_ASKED[:-1])
NO_WISHLIST = 'Link a Brick Owl wishlist to send wishes to'
SEVERAL_NUMBERS = 'Several Brick Owl numbers name this item: not sent'
SET_NUMBER_FORM = 'Brick Owl needs a set number like 1234-1'
OTHER_ITEM_NUMBER = 'Another item here has this number at Brick Owl'
NO_SET_NUMBER = 'No set number on Brick Owl (the item has no number yet)'
REFUSED = (NO_WISHLIST, SEVERAL_NUMBERS, SET_NUMBER_FORM, OTHER_ITEM_NUMBER, NO_SET_NUMBER, NOT_SENT)
USER = {'rebrickable': 'rebrickable_user', 'brickset': 'brickset_user'}
PLAN_TTL = timedelta(hours=24)
KINDS = ('owned', 'wanted')      # the two kinds of row a comparison has
SEVERAL_LOTS_NOTE = 'Several lots of this set in this wishlist: price and condition are not compared'   # #522 slice 5: one text on both sides
COLUMNS = {'link': 'link_json', 'baseline': 'baseline_json', 'last_pull': 'last_pull_json', 'last_send': 'last_send_json'}
SETLIKE = tuple(kind for kind in items.KINDS if kind not in ('part', 'minifigure'))   # what a site's set list can hold
_KINDS_SQL = ','.join(repr(k) for k in SETLIKE)


def _source(source):
    if source not in SOURCES:
        raise errors.NotFound('Unknown sync source')
    return source


def _setting(db, source, name, default=None):
    row = db.execute(f'SELECT {COLUMNS[name]} FROM main.sync_state WHERE source=?', (source,)).fetchone()
    return json.loads(row[0]) if row and row[0] is not None else default


def _put(db, source, name, value):
    column = COLUMNS[name]
    text = None if value is None else json.dumps(value, sort_keys=True)
    db.execute(f'INSERT INTO main.sync_state(source, {column}, updated_at) VALUES(?, ?, ?) '
               f'ON CONFLICT(source) DO UPDATE SET {column}=excluded.{column}, updated_at=excluded.updated_at', (source, text, store_now()))


def _root(db):
    return Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve().parent / 'data' / 'sync'


_BO_GENERATION = 'brickowl-send.gen'


def _bo_generation(db):
    """The Brick Owl send generation: the token of the last write, or None before the first one. A missing file is the generation of an old
    collection; no `last_send` is read here, so a failed final commit cannot leave a plan believing its lots are still current."""
    try:
        return (_root(db) / _BO_GENERATION).read_text().strip() or None
    except FileNotFoundError:
        return None


def _bo_bump(db):
    """Move the Brick Owl send generation on, durably, before the first remote write of an apply. A crash after this leaves the new token on
    disk, so every other plan re-reads the lots. The file is not matched by `_save_plan`'s `.json`, `.lock` or `.tmp` clean-up globs."""
    root = _root(db)
    root.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex
    _write_atomic(root, _BO_GENERATION, token, durable=True)
    return token


def _write_atomic(root, name, text, durable=False, prefix=None):
    """Write `root/name` whole or not at all (single place, use it rather than writing a copy): a temporary file in the same folder, then `os.replace`.
    With `durable` the file is synced before the rename and the folder after it."""
    fd, temp = tempfile.mkstemp(dir=root, prefix=prefix or name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(text)
            if durable:
                handle.flush()
                os.fsync(handle.fileno())
        os.replace(temp, root / name)
        if durable:
            directory = os.open(root, os.O_RDONLY)      # the rename itself survives a power cut only once the folder is synced
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


@contextmanager
def _file_lock(path):
    """An exclusive flock on `path` across processes (single place, use it rather than writing a copy); the folder and the file are made if missing."""
    import fcntl      # Unix-only: importing it here keeps the rest of the sync core usable elsewhere
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, 'a')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


# Credentials -------------------------------------------------------------------------------

def _account_key(source):
    return f'{source}_account_name'


def _account(source):
    """A site with a per-user credential beside the API key; Brick Owl has none (#522)."""
    if _source(source) not in USER:
        raise errors.NotFound(LABELS[source] + ' signs in with its API key alone (Catalogues & keys)')
    return source


def account_name(db, source):
    _source(source)
    return brickset_fields._setting_row(db, _account_key(source)) or None


def _set_account_name(db, source, name):
    with transaction(db):
        brickset_fields._put_setting(db, _account_key(source), name)


def connect(db, source, username, password, *, http=None):
    """Exchange username + password at the site for its token/hash and store only that, encrypted.

    The password is used for one request and dropped; it never reaches the database, an event,
    a log line, an error or a reply.
    """
    _account(source)
    if not isinstance(username, str) or not username.strip() or len(username) > 200:
        raise errors.ValidationFailed('Enter your username')
    if not isinstance(password, str) or not password or len(password) > 500:
        raise errors.ValidationFailed('Enter your password')
    token = adapters.adapter(db, source, http).connect(username.strip(), password)
    field = keys.fields(USER[source])[0]
    keys.save(db, USER[source], {field: token})
    _set_account_name(db, source, username.strip())
    return credential_state(db, source)


def paste(db, source, value):
    """Store a token/hash the user generated on the site (write-only)."""
    _account(source)
    keys.save(db, USER[source], {keys.fields(USER[source])[0]: value})
    _set_account_name(db, source, None)
    return credential_state(db, source)


def remove(db, source):
    _account(source)
    keys.archive(db, USER[source])
    _set_account_name(db, source, None)
    return credential_state(db, source)


def test(db, source, *, http=None):
    _account(source)
    adapters.adapter(db, source, http).check_user()
    return dict(source=source, ok=True, checked_at=now().isoformat())


def credential_state(db, source):
    return dict(source=source, user=keys.state(db, USER[source], keys.USER_ENV[USER[source]]) if source in USER else None,
                key=keys.state(db, source))


# Link and status ---------------------------------------------------------------------------

LINK_OPTIONS = {'rebrickable': {'owned', 'wishlist', 'send_to', 'wish_list', 'lost_parts', 'keep_list_names', 'part_lists'},
                'brickset': {'wish_list'}, 'brickowl': {'wish_list', 'wishlist_id', 'wishlists', 'currency', 'unmatched', 'loose'}}
UNMATCHED_CHOICES = ('ask', 'skip')      # #522 slice 6: ask in the preview about a lot Brick Work cannot place, or always skip it
WISHLIST_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
pairs = brickowl_run.pairs         # #522 slice 4: the Brick Owl wishlist pairs of a link, one normaliser for every reader
bucket = brickowl_run.bucket       # the baseline bucket of a plan row: `wanted@<wishlist id>` or the bare kind


def link_currency(db, link_value):
    """The currency of a Brick Owl link (#522 slice 5): the one chosen when it was linked, else the configured one."""
    from .. import currency
    return link_value.get('currency') or currency.configured_currency(db)


def unmatched_choice(db, source):
    """#522 slice 6: what a run offers for Brick Owl lots Brick Work cannot place: 'ask' in the preview (the default), or 'skip' always."""
    return _setting(db, source, 'link', {}).get('unmatched', 'ask') if source == 'brickowl' else 'skip'


def _legacy(source, link_value):
    """The first pair's Brick Owl wishlist id: a bare `wanted` row or baseline bucket made before several wishlists belongs to it."""
    first = pairs(link_value) if source == 'brickowl' else []
    return first[0]['wishlist_id'] if first else None


def _wishlist_names(db):
    from .. import wishlists
    return {w['id']: w['name'] for w in wishlists.listing(db, archived=True)}


def _list_is_live(db, wish_list):
    from .. import wishlists
    try:
        wishlists.require(db, wish_list)
    except ValueError:
        return False
    return True


def _pairs_given(given):
    """The pairs of a `wishlists` option, checked. Single place, use it rather than writing a copy."""
    if not isinstance(given, list) or any(not isinstance(p, dict) or set(p) - {'wish_list', 'wishlist_id'} for p in given):
        raise errors.ValidationFailed('Send wishlists as a list of {wish_list, wishlist_id}')
    new = []
    for p in given:
        wid, wish_list = p.get('wishlist_id'), p.get('wish_list') or 'default'
        if not isinstance(wid, str) or not WISHLIST_ID.fullmatch(wid) or not isinstance(wish_list, str):
            raise errors.ValidationFailed('Choose a Brick Owl wishlist by id')
        new.append(dict(wish_list=wish_list, wishlist_id=wid))
    return new


def _pairs_upsert(current, stored, options):
    """The pairs after a `wishlist_id` option: the pair of that Brick Work list set, or only it dropped for null. Single place, use it rather than writing a copy."""
    wid = options['wishlist_id']
    if wid is not None and (not isinstance(wid, str) or not WISHLIST_ID.fullmatch(wid)):
        raise errors.ValidationFailed('Choose a Brick Owl wishlist by id')
    wish_list = options.get('wish_list') or stored.get('wish_list') or 'default'
    if wid is None:
        return [p for p in current if p['wish_list'] != wish_list]
    new = [dict(p) for p in current]
    at = next((i for i, p in enumerate(current) if p['wish_list'] == wish_list), None)
    if at is None:
        new.append(dict(wish_list=wish_list, wishlist_id=wid))
    else:
        new[at]['wishlist_id'] = wid
    return new


def _pairs_rename(current, options):
    """The pairs after a lone `wish_list` option: the one pair moved to that Brick Work list. Single place, use it rather than writing a copy."""
    if len(current) > 1:
        raise errors.ValidationFailed('Send wishlists to change the Brick Work list of one of several linked wishlists')
    return [dict(wish_list=options['wish_list'] or 'default', wishlist_id=p['wishlist_id']) for p in current]


def _merge_brickowl(stored, options):
    """The link of Brick Owl after `options`: `wishlists` replaces the pairs; the old keys (`wish_list`, `wishlist_id`) upsert the pair of that
    Brick Work list, and `wishlist_id: null` unlinks only that pair. Both forms in one call are refused. The top-level `wish_list` and
    `wishlist_id` mirror the first pair, for readers that know nothing of several. `currency` is kept beside them; without one in `options`
    the stored currency stays. So is the `unmatched` choice of a Brick Owl link. New branches go into its helpers, not back into the body."""
    old_keys = {'wish_list', 'wishlist_id'} & set(options)
    if 'wishlists' in options and old_keys:
        raise errors.ValidationFailed('Send wishlists, or wish_list and wishlist_id, not both')
    current = pairs(stored)
    if 'wishlists' in options:
        new = _pairs_given(options['wishlists'])
    elif 'wishlist_id' in options:
        new = _pairs_upsert(current, stored, options)
    elif 'wish_list' in options:
        new = _pairs_rename(current, options)
    else:
        new = current
    for key in ('wish_list', 'wishlist_id'):
        seen = [p[key] for p in new]
        if len(set(seen)) != len(seen):
            raise errors.ValidationFailed('Each ' + ('Brick Work list' if key == 'wish_list' else 'Brick Owl wishlist') + ' is linked once')
    value = dict(stored, **{k: v for k, v in options.items() if k in ('wish_list', 'wishlist_id', 'currency', 'unmatched', 'loose')})
    value['wishlists'] = new
    if value.get('wishlist_names'):      # the names of wishlists no longer linked go with them
        value['wishlist_names'] = {wid: name for wid, name in value['wishlist_names'].items() if wid in {p['wishlist_id'] for p in new}}
    value['wishlist_id'] = new[0]['wishlist_id'] if new else None
    value['wish_list'] = new[0]['wish_list'] if new else (options.get('wish_list') or 'default')      # no pair: only a list named now is kept (a stale, archived one must not block the unlink)
    return value


def remember_wishlist_names(db, source, names):
    """The Brick Owl names of the linked wishlists, as read in the choose step, kept on the link beside the pairs (`wishlist_names`, by wishlist id;
    no new column). Only a linked wishlist keeps a name."""
    if source != 'brickowl':
        return
    with transaction(db):
        stored = _setting(db, source, 'link', {})
        linked = {p['wishlist_id'] for p in pairs(stored)}
        kept = {wid: str(name)[:80] for wid, name in (names or {}).items() if wid in linked and name}
        if (stored.get('wishlist_names') or {}) != kept:
            _put(db, source, 'link', dict(stored, wishlist_names=kept))


def _drop_buckets(db, source, old, new):
    """A pair that is re-pointed or unlinked drops its baseline bucket: the counts it kept belong to the old pairing (#522 slice 4). A bare `wanted`
    bucket from before several wishlists was the first pair's: when that pair stays linked but is no longer first it moves to its own name, when it
    goes the bucket goes with it."""
    gone = [p for p in old if p not in new]
    baseline = _setting(db, source, 'baseline')
    if not baseline or not old:
        return
    names = {f"wanted@{p['wishlist_id']}" for p in gone}
    rekey = old[0] in new and old[:1] != new[:1]
    if old[0] in gone:
        names.add('wanted')
    changed = rekey and _rekey_legacy(baseline, old[0]['wishlist_id'])
    for section in ('remote', 'here', 'kept'):
        data = baseline.get(section) or {}
        for name in names:
            if name in data:
                del data[name]
                changed = True
    if 'kept' in baseline and not baseline['kept']:
        del baseline['kept']
    if changed:
        _put(db, source, 'baseline', baseline)


def _check_brickowl_options(options):
    """The `unmatched` and `loose` options of a Brick Owl link, checked. Single place, use it rather than writing a copy."""
    if 'unmatched' in options and options['unmatched'] not in UNMATCHED_CHOICES:
        raise errors.ValidationFailed('Unknown unmatched choice: ' + str(options['unmatched']))
    if 'loose' in options and type(options['loose']) is not bool:
        raise errors.ValidationFailed('loose is true or false')


def _check_currency(db, stored, options):
    """The `currency` option of a Brick Owl link: one the app knows, or the one already stored. Single place, use it rather than writing a copy."""
    if 'currency' not in options:
        return
    from .. import currency
    given = options['currency']
    stored_currency = str(stored.get('currency') or '').upper()
    if not isinstance(given, str) or not re.fullmatch(currency.CODE, given) or (given not in {currency.configured_currency(db), *currency.rates(db)} and given.upper() != stored_currency):
        raise errors.ValidationFailed('Choose a currency the app knows')


def _check_rebrickable_lists(value):
    """The owned, wishlist and send_to lists of a Rebrickable link, checked. Single place, use it rather than writing a copy."""
    owned = value.get('owned') or []
    if not isinstance(owned, list) or any(type(i) is not int or i <= 0 for i in owned):
        raise errors.ValidationFailed('Choose owned set lists by id')
    for key in ('wishlist', 'send_to'):
        if value.get(key) is not None and (type(value[key]) is not int or value[key] <= 0):
            raise errors.ValidationFailed('Choose a set list by id')
    if value.get('wishlist') and value['wishlist'] in owned:
        raise errors.ValidationFailed('The wishlist list cannot also be an owned list')
    if value.get('send_to') and owned and value['send_to'] not in owned:
        raise errors.ValidationFailed('Send to one of the owned lists')


def _check_switches(value, options):
    """The lost_parts, keep_list_names and part_lists settings of a link, checked. Single place, use it rather than writing a copy."""
    if 'lost_parts' in value and type(value['lost_parts']) is not bool:
        raise errors.ValidationFailed('lost_parts is true or false')
    if 'keep_list_names' in value and type(value['keep_list_names']) is not bool:
        raise errors.ValidationFailed('keep_list_names is true or false')
    parts = value.get('part_lists')
    if 'part_lists' in options and parts is not None and (not isinstance(parts, list) or any(type(i) is not int or i <= 0 for i in parts) or len(set(parts)) != len(parts)):
        raise errors.ValidationFailed('Choose part lists by id, once each')


def link(db, source, options):
    """Which remote lists are used. Rebrickable: owned (list ids, empty = all but the wishlist list),
    wishlist (one list id or null), send_to (the owned list that receives sends). Both sources:
    wish_list (the Brick Work wishlist that pulls and sends wishes, default 'default'). Rebrickable also takes lost_parts (true or false): the
    remembered switch "Bring in Lost Parts" of a pull (#457), on when never set; and keep_list_names (true or false): "Keep each set's
    Rebrickable list names as its source detail" (#531), on when never set; and part_lists (part list ids): the part lists a part-list pull
    brings into loose stock (#471), none when never set. Brick Owl takes wishlist_id (the id, as text, of the one Brick Owl wishlist that
    pulls and takes wishes, or null), currency (a known 3-letter code, chosen once and kept on the link) and unmatched ('ask' to offer the
    lots Brick Work cannot place in a run's preview, 'skip' to leave them out; 'ask' when never set). New checks go into its helpers, not back into the body."""
    _source(source)
    if not isinstance(options, dict):
        raise errors.ValidationFailed('Send the link options as an object')
    allowed = LINK_OPTIONS[source]
    if set(options) - allowed:
        raise errors.ValidationFailed('Unknown link option: ' + ', '.join(sorted(set(options) - allowed)))
    if source == 'brickowl':
        _check_brickowl_options(options)
    with transaction(db):      # read, merge and write under one lock: two saves cannot overwrite each other or the buckets one of them dropped
        stored = _setting(db, source, 'link', {})
        if source == 'brickowl':
            _check_currency(db, stored, options)
        value = _merge_brickowl(stored, options) if source == 'brickowl' else dict(stored, **options)
        if source == 'rebrickable':
            _check_rebrickable_lists(value)
        from .. import wishlists
        _check_switches(value, options)
        if source == 'brickowl':      # a pair kept as it was may point at a list archived since: only a new or changed pair needs a live list
            needed = [p['wish_list'] for p in pairs(value) if p not in pairs(stored)]
        else:
            needed = [value.get('wish_list') or 'default']
        for wish_list in needed:
            wishlists.require(db, wish_list)
        before = _setting(db, source, 'link')
        _put(db, source, 'link', value)
        if source == 'brickowl':
            _drop_buckets(db, source, pairs(stored), pairs(value))
        audit(db, 'sync:' + source, 'link', before, value)
    return status(db, source)


def lists(db, source, *, http=None):
    return adapters.adapter(db, _source(source), http).lists()


def status(db, source):
    _source(source)
    last_send = _setting(db, source, 'last_send')
    waiting = [r for r in (last_send or {}).get('rows', []) if r['result'] in ('failed', 'paused', 'key_rejected')]
    return dict(source=source, label=LABELS[source], account=account_name(db, source), credentials=credential_state(db, source),
                link=_setting(db, source, 'link', {}), last_pull=_setting(db, source, 'last_pull'),
                last_send=None if last_send is None else {k: v for k, v in last_send.items() if k != 'rows'},
                waiting=len(waiting))


# Translation ---------------------------------------------------------------------------------

def _stores(db):
    return ('main', 'catalogue') if has_catalogue(db) else ('main',)


def _born_items(db, numbers, kinds_sql):
    """number -> {item id: born provider} of the items whose born key it is. Single place, use it rather than writing a copy."""
    born = {n: {} for n in numbers}
    packed = json.dumps(numbers)
    for store in _stores(db):
        live = '' if store == 'main' else ' AND retired_at IS NULL AND id NOT IN (SELECT id FROM main.item)'
        for row in db.execute(f'SELECT id, born_key, born_provider FROM {store}.item WHERE born_key IN (SELECT value FROM json_each(?)) AND kind IN ({kinds_sql}){live}', (packed,)):
            born[row['born_key']][items._merged_target(db, row['id'])] = row['born_provider']
    return born


def _linked_items(db, numbers, kinds_sql):
    """number -> the set of item ids a confirmed BrickLink link names. Single place, use it rather than writing a copy."""
    linked = {n: set() for n in numbers}
    for store in _stores(db):
        live = '' if store == 'main' else ' AND i.retired_at IS NULL AND l.item_id NOT IN (SELECT id FROM main.item)'
        for row in db.execute(f"""SELECT l.item_id, l.provider_key FROM {store}.item_link l JOIN {store}.item i ON i.id=l.item_id
                                  WHERE l.provider='bricklink' AND l.provider_key IN (SELECT value FROM json_each(?)) AND l.status IN ({items._IN})
                                  AND i.kind IN ({kinds_sql}){live}""", (json.dumps(numbers), *items.CONFIRMED)):
            linked[row['provider_key']].add(items._merged_target(db, row['item_id']))
    return linked


def translate(db, remote_numbers, kinds=None):
    """Remote set number -> the item id it names, or None. A number is a Rebrickable number (Brickset's `number-variant` is the same
    numbering): the item whose born key it is (a local BrickLink-born item counts by its BrickLink number), else the one item a confirmed
    BrickLink link names; a number that names several items, or none, or only a part or figure, is None (the plan lists it as not matched).
    Pass `kinds` to match those item kinds instead of `SETLIKE`. New store reads go into its helpers, not back into the body."""
    numbers = sorted(set(remote_numbers))
    if not numbers:
        return {}
    kinds_sql = _KINDS_SQL if kinds is None else ','.join(repr(k) for k in kinds)
    born = _born_items(db, numbers, kinds_sql)
    out = {}
    for number, found in born.items():
        rebrickable = [i for i, provider in found.items() if provider == 'rebrickable']
        out[number] = (rebrickable or list(found))[0] if len(rebrickable or found) == 1 else None      # the number is a Rebrickable one: its item wins a local twin
    rest = [n for n in numbers if not born[n]]
    linked = _linked_items(db, rest, kinds_sql)
    out.update({n: next(iter(ids)) if len(ids) == 1 else None for n, ids in linked.items()})
    return out


def _translate(db, source, numbers):
    """Like `translate`, and for Brick Owl also resolves any unmatched number from the operator's manual links."""
    out = translate(db, numbers)
    if source != 'brickowl':
        return out
    for number, item_id in brickowl_run.placed(db, list(out)).items():      # a placement by hand wins over a later automatic match (#522 slice 6)
        out[number] = items._merged_target(db, item_id)
    return out


def reverse(db, item_ids):
    """Item id -> the set number a site knows it by: the Rebrickable number of a Rebrickable-born item, else the BrickLink number
    (`items.bricklink_key`; a local BrickLink-born item is its own). An item with no number at all is None: it is left out and listed."""
    out = {}
    for item_id in sorted(set(item_ids)):
        label = items.label(db, item_id)
        if label.source == 'rebrickable':
            out[item_id] = label.number
            continue
        try:
            out[item_id] = items.bricklink_key(db, item_id)[1]
        except items.Unidentified:
            out[item_id] = None
    return out


def _placed_ids(db, source):
    """#522 slice 6: the items a Brick Owl lot was placed on by hand. Their loose stock counts as held whatever the item's kind, so a placed
    part or minifigure is not offered "Add N here" again at the next pull."""
    if source != 'brickowl':
        return frozenset()
    return frozenset(items._merged_target(db, r[0]) for r in db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl' AND provider_kind=? AND status='manual'", (brickowl_run.LINK_KIND,)))


def _here_owned(db, held=()):
    """Copies of sets plus loose stock of the set-like kinds; `held` names items whose loose stock counts whatever their kind (#522 slice 6)."""
    owned = {r[0]: r[1] for r in db.execute('SELECT item_id, count(*) FROM main.copy WHERE archived_at IS NULL GROUP BY item_id')}
    for item_id, quantity in db.execute(f'SELECT item_id, sum(quantity) FROM main.stock WHERE archived_at IS NULL AND (kind IN ({_KINDS_SQL}) OR item_id IN (SELECT value FROM json_each(?))) GROUP BY item_id',
                                        (json.dumps(sorted(held)),)):
        owned[item_id] = owned.get(item_id, 0) + quantity
    return {k: v for k, v in owned.items() if v}


def _here_wanted(db, wish_list):
    return {r[0]: r[1] for r in db.execute(
        f'SELECT item_id, sum(quantity) FROM main.wish WHERE archived_at IS NULL AND wishlist_id=? AND kind IN ({_KINDS_SQL}) GROUP BY item_id', (wish_list,))}


def _here_terms(db, wish_list):
    """The price, currency and condition of each live wish of `wish_list`, by item id (#522 slice 5)."""
    return {r['item_id']: (r['max_price'], r['max_price_currency'], r['condition']) for r in db.execute(
        'SELECT item_id, max_price, max_price_currency, condition FROM main.wish WHERE archived_at IS NULL AND wishlist_id=? AND color_key=0', (wish_list,))}


def _here(db, wish_list, source=None):
    """What this collection holds per item id: copies of sets plus loose stock of the other kinds; wishes of the linked list."""
    return dict(owned=_here_owned(db, _placed_ids(db, source)), wanted=_here_wanted(db, wish_list))


def _numbers(remote):
    """Every set number a site holds, in any of its lists: a set only in a second wishlist is matched like any other."""
    found = set(remote['owned']) | set(remote['wanted'])
    for counts in (remote.get('lists') or {}).values():
        found |= set(counts)
    return found


def _wanted_slots(source, link_value, remote):
    """The wanted sides of a comparison: one per Brick Owl wishlist pair `(wid, Brick Work list, remote counts)`, or the one bare side (wid None)
    of every other link. Lists read before several wishlists have no `lists`: the one `wanted` is the first pair's."""
    linked = pairs(link_value) if source == 'brickowl' else []
    if not linked:
        return [dict(wid=None, wish_list=link_value.get('wish_list') or 'default', there=remote['wanted'])]
    lists = remote.get('lists')
    return [dict(wid=p['wishlist_id'], wish_list=p['wish_list'],
                 there=(lists or {}).get(p['wishlist_id'], {}) if lists is not None else remote['wanted'] if n == 0 else {}) for n, p in enumerate(linked)]


def _read(section, name, legacy_name=None, missing=False):
    """A bucket of a baseline section; the first pair also reads a bare `wanted` bucket made before several wishlists. Single place, use it rather than writing a copy: `{}` when neither exists, None with `missing`."""
    section = section or {}
    if name in section:
        return section[name]
    if legacy_name and legacy_name in section:
        return section[legacy_name]
    return None if missing else {}


def _rekey_legacy(baseline, legacy):
    """Move the bare `wanted` bucket of each baseline section to `wanted@<legacy>`; True when one moved. Single place, use it rather than writing a copy."""
    moved = False
    for section in ('remote', 'here', 'kept'):
        if 'wanted' in (baseline.get(section) or {}):
            baseline[section].setdefault(f'wanted@{legacy}', {}).update(baseline[section].pop('wanted'))
            moved = True
    return moved


def _gone_entry(entry):
    """A `kept` entry of a row left as 'Gone there': `[0, here, 'gone']`, never a two-element conflict Keep."""
    return isinstance(entry, (list, tuple)) and len(entry) == 3 and entry[2] == 'gone'


def _gone_row(row):
    """A row still left as 'Gone there': no copy at the site, copies here, and the row carries the gone marker, from the baseline or from the
    pull that drew it. A change in the count here does not end it; a copy at the site or no copies here does."""
    return (bool(row.get('kept_gone') or row.get('gone_there')) and row.get('remote') == 0
            and (row.get('here') or 0) > 0)


def _item_rows(db, item_ids, selects):
    """`{item id: row}` from the collection's row, else the catalogue's. `selects` is a column list read from `item` in each store, or a
    `{store: SELECT text}` whose one `?` takes the ids and whose columns include `id`. Single place for this walk, use it rather than writing a copy."""
    packed = json.dumps(sorted(set(item_ids)))
    out = {}
    for store in _stores(db):
        sql = f'SELECT {selects} FROM {store}.item WHERE id IN (SELECT value FROM json_each(?))' if isinstance(selects, str) else selects[store]
        for r in db.execute(sql, (packed,)):
            out.setdefault(r['id'], r)
    return out


def _names(db, item_ids):
    """`{item id: (born number or None, name)}` from the collection's row, else the catalogue's. A custom set has its own number."""
    out = {i: (r['born_key'], r['name']) for i, r in _item_rows(db, item_ids, 'id, born_key, name').items()}
    for item_id in set(out) - set(without(db, list(out))):
        number, name = out[item_id]
        out[item_id] = (number or items.label(db, item_id).number, name)
    return out


# Plans -------------------------------------------------------------------------------------

def _save_plan(db, plan):
    root = _root(db)
    root.mkdir(parents=True, exist_ok=True)
    cutoff = now() - PLAN_TTL
    for old in root.glob('*.json'):
        try:
            if datetime.fromisoformat(json.loads(old.read_text())['created_at']) < cutoff:
                old.unlink()
        except (OSError, ValueError, KeyError):
            old.unlink(missing_ok=True)
    for stray in root.glob('*.tmp'):                      # a write that a crash cut short
        try:
            if stray.stat().st_mtime < (now() - timedelta(hours=1)).timestamp():
                stray.unlink()
        except OSError:
            pass
    for lock in root.glob('*.lock'):                      # a run's lock file (core/sync/run.py) goes with its plan file
        # brickowl-send.lock is kept with its plan; brickowl-send.gen is a generation, not a lock or plan, and no glob above matches it
        if lock.name != 'brickowl-send.lock' and not (root / (lock.stem + '.json')).exists():
            lock.unlink(missing_ok=True)
    _write_plan(root, plan)
    return plan


def _write_plan(root, plan, durable=False):
    """Write a plan file whole or not at all: a temporary file in the same folder, then `os.replace`, so a reader or a crash never sees half of it.
    With `durable` it also survives a power cut."""
    text = json.dumps(plan)
    _write_atomic(root, plan['id'] + '.json', text, durable=durable, prefix=plan['id'] + '.')


class PlanExpired(errors.ValidationFailed):
    """The plan file is missing or older than PLAN_TTL: a plan applied before may still be answered from the database (#1205)."""


class RunApplied(PlanExpired):
    """A run whose file is gone or too old, but which ran to its end (#1251): its run audit event says so, when, and for which site
    (`source`), so a caller can keep a run id of another site opening nothing."""

    def __init__(self, message, source):
        super().__init__(message)
        self.source = source


def _expired(db, plan_id, direction):
    """The refusal for a plan file that is gone or too old. A run that ran to its end answers that it ran (#1251): the audit event a run
    writes when it settles (`entity sync:<source>`, field `run`) is its marker, whatever its stages did, as the run file's own `applied`
    is. A run claimed and never settled has none and still answers expired; so does any lookup the database cannot answer."""
    if direction == 'run':
        try:
            row = db.execute("SELECT at, entity_id FROM main.event WHERE entity_kind='sync' AND field='run' "
                             "AND CASE WHEN json_valid(new_value) THEN json_extract(new_value, '$.run') END=? ORDER BY id LIMIT 1", (plan_id,)).fetchone()
        except sqlite3.Error:
            row = None
        if row is not None:
            return RunApplied(f'This run already ran on {row["at"][:10]} · start a new one to sync again', row['entity_id'])
    return PlanExpired('This sync plan has expired · make a new one')


def load_plan(db, plan_id, direction=None):
    if not isinstance(plan_id, str) or len(plan_id) != 32 or not plan_id.isalnum():
        raise errors.ValidationFailed('Unknown sync plan')
    try:
        plan = json.loads((_root(db) / (plan_id + '.json')).read_text())
    except (OSError, ValueError):
        raise _expired(db, plan_id, direction) from None
    if datetime.fromisoformat(plan['created_at']) < now() - PLAN_TTL:
        raise _expired(db, plan_id, direction)
    if direction and plan['direction'] != direction:
        raise errors.ValidationFailed('This is a ' + plan['direction'] + ' plan')
    return plan


def _store_plan(db, plan, durable=False):
    _write_plan(_root(db), plan, durable=durable)


def _fetch(db, source, http):
    client = adapters.adapter(db, source, http)
    link_value = _setting(db, source, 'link', {})
    if source != 'brickowl':
        return client, link_value, client.fetch(link_value)
    with _brickowl_send_lock(db):      # never between a send's generation bump and its writes: the lots read here match `gen`
        gen = _bo_generation(db)
        remote = client.fetch(link_value)
    if isinstance(remote, dict):
        remote['gen'] = gen      # carried with the read, also when `fetched` is handed to plan_send by a run
    return client, link_value, remote


def _candidates(db, numbers):
    """Items in Brick Work whose born key is in `numbers` (any kind), as `{number: [candidate dicts]}` ordered by `item_id`."""
    wanted = sorted(set(numbers))
    if not wanted:
        return {}
    found = {n: set() for n in wanted}
    packed = json.dumps(wanted)
    for store in _stores(db):
        live = ' AND catalogue_retired_at IS NULL' if store == 'main' else ' AND retired_at IS NULL AND id NOT IN (SELECT id FROM main.item)'
        for row in db.execute(f'SELECT id, born_key FROM {store}.item WHERE born_key IN (SELECT value FROM json_each(?)){live}', (packed,)):
            found[row['born_key']].add(items._merged_target(db, row['id']))
    all_ids = sorted({item_id for ids in found.values() for item_id in ids})
    if not all_ids:
        return {n: [] for n in wanted}
    names = _names(db, all_ids)
    kinds = {i: r['kind'] for i, r in _item_rows(db, all_ids, 'id, kind').items()}
    out = {}
    for number in wanted:
        entries = []
        for item_id in sorted(found[number]):
            item_number, label = names.get(item_id, (None, None))
            entries.append(dict(item_id=item_id, kind=kinds.get(item_id), number=item_number or number, name=label))
        out[number] = entries
    return out


def row_key(kind, item_id, wishlist_id=None):
    """The key of a plan row: `<kind>:<item id>`, plus `@<wishlist id>` for a Brick Owl pair. Single place, use it rather than writing a copy."""
    return f'{kind}:{item_id}' + (f'@{wishlist_id}' if wishlist_id else '')


def _slot_lot_ids(lots, kind, wid, number):
    """The lot ids (as strings) for `number` in one slot of `remote['lots']`, or `[]` when absent."""
    if not lots:
        return []
    if kind == 'owned':
        entries = (lots.get('owned') or {}).get(number)
    elif wid is None:
        entries = (lots.get('wanted') or {}).get(number)
    else:
        entries = ((lots.get('lists') or {}).get(wid) or {}).get(number)
    return [str(e['lot_id']) for e in (entries or []) if isinstance(e, dict) and e.get('lot_id') is not None]


def _compare(db, source, link_value, remote, presence=()):
    """Rows per item and kind with remote, here and baseline counts; unmatched remote numbers kept apart. A Brick Owl wishlist pair has a
    wanted row per set and pair (`wanted:<item id>@<wishlist id>`, with its Brick Work list). A kind in `presence` compares presence only,
    never quantity. New branches go into its helpers, not back into the body."""
    baseline = _setting(db, source, 'baseline', {})
    owned_here = _here_owned(db, _placed_ids(db, source))
    slots = [dict(kind='owned', wid=None, wish_list=None, there=remote['owned'], here=owned_here)]
    slots += [dict(s, kind='wanted', here=_here_wanted(db, s['wish_list'])) for s in _wanted_slots(source, link_value, remote)]
    legacy = _legacy(source, link_value)
    mapping = _translate(db, source, _numbers(remote))
    names = _names(db, [i for i in mapping.values() if i] + [i for s in slots for i in s['here']])
    list_names = _wishlist_names(db) if legacy else {}
    terms = {s['wish_list']: _here_terms(db, s['wish_list']) for s in slots if source == 'brickowl' and s['kind'] == 'wanted'}
    owl = dict(no_wish=set(), ids={}, lots={}, candidates={})
    if source == 'brickowl':
        no_wish = {n for n, item_id in mapping.items() if item_id and _item_kind(db, item_id) not in SETLIKE}      # placed on a figure for an owned lot: no wish
        owl = dict(no_wish=no_wish, ids=remote.get('ids') or {}, lots=remote.get('lots') or {},
                   candidates=_candidates(db, [n for n, item_id in mapping.items() if item_id is None or n in no_wish]))
    rows, unmatched = [], []
    for slot in slots:
        kind, wid, here = slot['kind'], slot['wid'], slot['here']
        extra = dict(wish_list=slot['wish_list'], wishlist_id=wid, list_name=list_names.get(slot['wish_list'], slot['wish_list'])) if wid else {}
        there, numbers_of, missing = _slot_there(source, slot, extra, mapping, owl)
        unmatched += missing
        name = bucket(dict(kind=kind, wishlist_id=wid))
        old = 'wanted' if wid and wid == legacy else None
        base_remote = _read(baseline.get('remote'), name, old)
        base_here = _read(baseline.get('here'), name, old)
        base_kept = _read(baseline.get('kept'), name, old)
        for item_id in sorted(set(there) | set(here)):
            r, remote_no = there.get(item_id, [0, None])
            number, label = names.get(item_id, (None, None))
            entry = base_kept.get(str(item_id))
            here_count = here.get(item_id, 0)
            row = dict(key=row_key(kind, item_id, wid), kind=kind, item_id=item_id, number=number or label, name=label, remote_no=remote_no,
                       remote=r, here=here_count,
                       baseline_remote=base_remote.get(str(item_id)), baseline_here=base_here.get(str(item_id)),
                       kept=isinstance(entry, list) and len(entry) == 2 and entry == [r, here_count],      # #686: a Keep counts while both counts are still the ones kept
                       kept_gone=_gone_entry(entry),                                                       # #798: a three-element entry is a gone-there memory, never a Keep
                       **extra)
            if source == 'brickowl' and len(numbers_of.get(item_id, ())) > 1:
                row['remote_numbers'] = numbers_of[item_id]      # #522 slice 6: several numbers name this item; one count cannot be written to one of them
            if source == 'brickowl' and kind == 'wanted':
                price, cur, condition = terms.get(slot['wish_list'], {}).get(item_id, (None, None, None))
                row.update(here_price=price, here_currency=cur, here_condition=condition)
            rows.append(row)
    if source == 'brickowl':
        unmatched += _unreadable_entries(remote, slots)
    _presence_only(rows, presence)
    return rows, unmatched


def _slot_there(source, slot, extra, mapping, owl):
    """`(there, numbers_of, unmatched)` of one slot: the remote counts by item (`[count, first number]`), the numbers that name each item, and the
    entries for the numbers no item matches. `owl` holds the Brick Owl reads (`no_wish`, `ids`, `lots`, `candidates`). Single place, use it rather than writing a copy."""
    kind, wid = slot['kind'], slot['wid']
    there, numbers_of, unmatched = {}, {}, []
    for number, quantity in slot['there'].items():
        target = mapping.get(number)
        if kind == 'wanted' and source == 'brickowl' and number in owl['no_wish']:
            target = None      # a wishlist lot of its own: the owned lot's placement on a figure or gear does not carry to it
        if target is None:
            entry = dict(key=row_key(kind, f'?{number}', wid), kind=kind, remote_no=number, remote=quantity,
                         state='unmatched', reason='No unique set in Brick Work for this number', **extra)
            if source == 'brickowl':
                entry.update(boid=owl['ids'].get(number),
                             lot_ids=_slot_lot_ids(owl['lots'], kind, wid, number),
                             candidates=owl['candidates'].get(number, []))
            unmatched.append(entry)
            continue
        entry = there.setdefault(target, [0, number])
        entry[0] += quantity
        numbers_of.setdefault(target, []).append(number)
    return there, numbers_of, unmatched


def _unreadable_entries(remote, slots):
    """The unmatched entries of the Brick Owl lots and wishes that carry no set number or quantity: owned lots first, then wishlist lots. Single place, use it rather than writing a copy."""
    out = []
    for lot_id in remote.get('unreadable_ids') or []:
        out.append(dict(key=f'owned:unreadable:{lot_id}', kind='owned', remote_no=None, remote=0,
                        state='unmatched', reason='no set number or quantity',
                        lot_ids=[] if lot_id.startswith('none:') else [lot_id], boid=None, candidates=[], unreadable=True))
    wish_lists = {s['wid']: s['wish_list'] for s in slots if s['wid']}
    for wid, lot_id in remote.get('unreadable_wishes') or []:      # a wishlist lot is a wanted entry of its own list, not an owned one
        out.append(dict(key=f'wanted:unreadable:{wid}:{lot_id}', kind='wanted', remote_no=None, remote=0,
                        state='unmatched', reason='no set number or quantity', wishlist_id=wid, wish_list=wish_lists.get(wid),
                        lot_ids=[] if lot_id.startswith('none:') else [lot_id], boid=None, candidates=[], unreadable=True))
    return out


def _presence_only(rows, presence):
    """#690: Quantity unticked on the Brickset page: a row of a kind in `presence` compares presence only. Single place, use it rather than writing a copy."""
    for row in rows:
        if row['kind'] in presence:
            if row['remote'] and row['here']:
                row['remote'] = row['here']
            elif row['remote']:
                row['remote'] = 1
            elif row['here']:
                row['here'] = 1
            row['kept'] = False


def _changed_both(row):
    if row.get('kept'):
        return True
    if row.get('kept_gone') and row['remote'] == 0:       # a gone-there memory is not a conflict Keep, however the counts here move
        return False
    if row['baseline_remote'] is None and row['baseline_here'] is None:
        return False
    r, h = row['remote'], row['here']
    br, bh = row['baseline_remote'] or 0, row['baseline_here'] or 0
    return r != br and h != bh and r != h


def lost_parts_on(db, source):
    """The remembered switch "Bring in Lost Parts": a Rebrickable pull reads the Lost Parts list unless the link says false (on by default)."""
    return source == 'rebrickable' and _setting(db, source, 'link', {}).get('lost_parts', True) is not False


def _why(exc):
    """A sentence for the reason the Lost Parts list was not read; never carries the token or the key."""
    if isinstance(exc, WaitingForBudget):
        return 'Rebrickable is paused (the daily budget is used up or it asked to wait)'
    if isinstance(exc, KeyRejected):
        return 'Rebrickable refused the key or user token'
    return 'Rebrickable could not be read'


def keep_list_names_on(db, source):
    """The remembered switch "Keep each set's Rebrickable list names as its source detail" (#531): on unless the link says false."""
    return source == 'rebrickable' and _setting(db, source, 'link', {}).get('keep_list_names', True) is not False


LIST_ACTIONS = {'renamed': ('rename', 'keep'), 'removed': ('drop', 'keep'), 'unlinked': ('keep', 'drop'), 'unchanged': ('skip',)}


def _plan_lists(db, plan, remote, switch):
    """#531: the plan keeps the linked lists (key, name, the set numbers in each) and, per row, the names of the lists its set is in; and one
    preview line per list this collection recorded before: renamed, removed, unlinked or unchanged at Rebrickable, with the number of sets whose
    source detail it carries and the default choice (Rename it, Drop the name, Keep, Skip). A list name follows its list on every set that carries
    it, picked or not; nothing else on a copy changes. New branches go into its helpers, not back into the body."""
    if switch is not None and switch != keep_list_names_on(db, 'rebrickable'):
        link(db, 'rebrickable', {'keep_list_names': bool(switch)})
    keep = keep_list_names_on(db, 'rebrickable')
    if not keep:
        plan['lists'] = dict(keep=False, names={}, members={}, preview=[])
        for row in plan['rows']:
            row['lists'] = []
        return
    names = {k: v for k, v in (remote.get('names') or {}).items()}
    members = {k: sorted(n for n, q in v.items() if q > 0) for k, v in remote['per_list'].items() if k in names}
    plan['lists'] = dict(keep=True, names=names, members=members, preview=[])
    wish = str(plan['link'].get('wishlist') or '')
    for row in plan['rows']:
        row['lists'] = _row_lists(row, names, members, wish)
    plan['lists']['preview'] = _list_preview(db, names, {str(i) for i in remote.get('all_list_ids', names)})


def _row_lists(row, names, members, wish):
    """The names of the linked lists a plan row's set is in (the wish list for a wanted row, the others for an owned one). Single place, use it rather than writing a copy."""
    want = row['kind'] == 'wanted'
    return [names[k] for k in sorted(members) if (k == wish) == want and row.get('remote_no') in members[k]]


def _list_preview(db, names, all_ids):
    """One preview line per list this collection recorded before (renamed, removed, unlinked or unchanged). Single place, use it rather than writing a copy."""
    preview = []
    mixed = origins.mixed_lists(db, 'rebrickable')
    for key, (old, count) in origins.lists_of(db, 'rebrickable').items():
        if key.startswith('part:'):   # a part list's lines (#471) belong to the part-list pull, not to a set list
            continue
        if key in names:
            state = 'unchanged' if names[key] == old and key not in mixed else 'renamed'
        else:
            state = 'unlinked' if key in all_ids else 'removed'
        preview.append(dict(key=key, old_name=old, name=names.get(key), state=state, sets=count, action=LIST_ACTIONS[state][0],
                            choices=list(LIST_ACTIONS[state])))
    return preview


def _list_choices(plan, chosen):
    """`{list key: action}` for the plan's preview lines: the defaults, with `chosen` ({key: action}) over them."""
    lines = {line['key']: line for line in (plan.get('lists') or {}).get('preview', [])}
    if chosen is None:
        chosen = {}
    if not isinstance(chosen, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in chosen.items()):
        raise errors.ValidationFailed('Send the list choices as an object of list id to choice')
    unknown = set(chosen) - set(lines)
    if unknown:
        raise errors.ValidationFailed('Unknown Rebrickable lists: ' + ', '.join(sorted(unknown)[:5]))
    for key, action in chosen.items():
        if action not in lines[key]['choices']:
            raise errors.ValidationFailed(f'Choose {" or ".join(lines[key]["choices"])} for the list {lines[key]["old_name"] or key}')
    return {key: chosen.get(key, line['action']) for key, line in lines.items()}


def _lost_section(db, client, rows, remote):
    """The Lost Parts section of a Rebrickable pull plan: the read (or the reason it failed), planned against the copies this pull adds. Single place, use it rather than writing a copy."""
    on, read = lost_parts_on(db, 'rebrickable'), None
    if on:
        try:
            read = client.lost_parts()
        except SourceError as failure:
            read = _why(failure)
    adds = {}                                       # #513: the copies this pull adds by default, so their Lost Parts are marked in the same pull
    for row in rows:
        if row['kind'] == 'owned' and row['remote'] > row['here'] and not _changed_both(row):
            adds[row['item_id']] = adds.get(row['item_id'], 0) + row['remote'] - row['here']
    section = lost_parts.plan_section(db, read, dict(remote['owned']), translate, how=lost_parts.rule(db), on=on, adds=adds)
    names = _names(db, [e['item_id'] for e in section['sets']])
    for entry in section['sets']:
        entry['number'], entry['name'] = names.get(entry['item_id'], (None, None))
        entry['number'] = entry['number'] or entry['set_no']
    return section


def _pull_state(row):
    """`(state, action, count)` of a row whose counts differ. Pure. Single place, use it rather than writing a copy."""
    r, h = row['remote'], row['here']
    if _changed_both(row):
        return 'conflict', None, max(0, r - h)
    if r > h:
        return 'add', 'add', r - h
    if r == 0:
        return 'only_here', None, 0
    return 'differs', None, 0


def _removal_offer(db, source, row, state):
    """#798: fewer there than here, so the newest free copy can go if ticked; `{}` when the row offers no removal. Single place, use it rather than writing a copy."""
    r, h = row['remote'], row['here']
    if not (row['kind'] == 'owned' and r < h and source == 'rebrickable' and (state == 'conflict' or (state == 'only_here' and ((row['baseline_remote'] or 0) > 0 or row.get('kept_gone'))))
            and _is_set(db, row['item_id'])):
        return {}
    offer = removal.plan_row(db, row['item_id'], h - r)
    return dict(offer, gone_there=True) if state == 'only_here' else offer      # #798: left unticked, it is remembered when the baseline is rewritten


def plan_pull(db, source, *, http=None, lost_parts_switch=None, keep_list_names=None, fetched=None, presence=None):
    """What the site has that Brick Work lacks. Writes nothing to the collection. A Rebrickable plan also holds the Lost Parts section
    (`plan['lost']`, `lost_parts.plan_section`) unless the switch is off: `lost_parts_switch` (true or false) sets and remembers the switch,
    None keeps the remembered one. A Lost Parts list that cannot be read never stops the set comparison. `keep_list_names` sets and
    remembers the #531 switch the same way. `presence` names the kinds whose quantity is unticked on the Brickset page: those compare presence only (None reads Brickset's saved choices). New branches go into its helpers, not back into the body."""
    _source(source)
    if presence is None:
        presence = brickset_fields.presence(brickset_fields.choices(db)) if source == 'brickset' else ()
    if lost_parts_switch is not None and source == 'rebrickable' and lost_parts_switch != lost_parts_on(db, source):
        link(db, source, {'lost_parts': bool(lost_parts_switch)})
    client, link_value, remote = _fetch(db, source, http) if fetched is None else fetched
    rows, unmatched = _compare(db, source, link_value, remote, presence)
    section = _lost_section(db, client, rows, remote) if source == 'rebrickable' else None
    out = []
    for row in rows:
        if row['remote'] == row['here']:
            continue
        state, action, count = _pull_state(row)
        entry = dict(row, state=state, action=action, count=count, tickable=count > 0)
        entry.update(_removal_offer(db, source, row, state))
        out.append(entry)
    if source == 'brickowl':
        _block_archived(db, out)
        for row in out:      # #522 slice 5: several lots of one set carry no terms here either; apply_pull already leaves them off
            if row['kind'] == 'wanted' and remote.get('lots') and row['kind'] in remote['lots'] and len(brickowl_run.row_lots(remote['lots'], row)) > 1:
                row['terms_note'] = SEVERAL_LOTS_NOTE
    plan = dict(id=uuid4().hex, created_at=now().isoformat(), direction='pull', source=source, link=link_value,
                remote=_remote_of(remote), rows=out, unmatched=unmatched,
                summary=_summary(out, unmatched, rows))
    if source == 'rebrickable' and remote.get('per_list') is not None:
        _plan_lists(db, plan, remote, keep_list_names)
        plan['link'] = dict(link_value, keep_list_names=keep_list_names_on(db, source))
    if section is not None:
        plan['lost'] = section
    return _save_plan(db, plan)


def _remote_of(remote):
    """The remote counts a plan keeps: owned, wanted and, for Brick Owl, the counts of each wishlist by id and the lots themselves."""
    out = dict(owned=dict(remote['owned']), wanted=dict(remote['wanted']))
    if remote.get('lots') is not None:
        out['lots'] = remote['lots']
    if remote.get('lists') is not None:
        out['lists'] = {wid: dict(counts) for wid, counts in remote['lists'].items()}
        if 'lists' in (remote.get('lots') or {}):      # the run's own read: how many lots each wishlist has (the pick step shows it)
            out['lot_counts'] = {wid: sum(len(v) for v in lots.values()) for wid, lots in remote['lots']['lists'].items()}
    if remote.get('ids') is not None:
        out['ids'] = dict(remote['ids'])
    if remote.get('unreadable_ids') is not None:
        out['unreadable_ids'] = list(remote['unreadable_ids'])
    if remote.get('unreadable_wishes') is not None:
        out['unreadable_wishes'] = [list(w) for w in remote['unreadable_wishes']]
    return out


def _block_archived(db, rows):
    """One archived Brick Work list blocks only its own rows (#522 slice 4): a row that would write to it cannot be ticked and says why."""
    live = {}
    for row in rows:
        wish_list = row.get('wish_list')
        if row['kind'] != 'wanted' or not wish_list or not row.get('tickable'):
            continue
        if wish_list not in live:
            live[wish_list] = _list_is_live(db, wish_list)
        if not live[wish_list]:
            name = (row.get('list_name') or wish_list)
            row.update(state='unmatched', action=None, tickable=False, blocked='list_archived', reason=f'The Brick Work wishlist {name} is archived')


def _is_set(db, item_id):
    row = db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()
    return row is not None and row[0] == 'set'


def _summary(rows, unmatched, compared):
    counts = {}
    for row in rows:
        counts.setdefault(row['kind'], {}).setdefault(row['state'], 0)
        counts[row['kind']][row['state']] += 1
    for kind in ('owned', 'wanted'):
        counts.setdefault(kind, {})['same'] = sum(1 for r in compared if r['kind'] == kind and r['remote'] == r['here'])
        counts[kind]['unmatched'] = (sum(1 for r in unmatched if r['kind'] == kind)      # remote numbers with no set here
                                     + sum(1 for r in rows if r['kind'] == kind and r['state'] == 'unmatched'))      # rows marked on the send side
    return counts


def _ticked(plan, ticked):
    """Effective rows: defaults when `ticked` is None; else exactly the ticked tickable rows."""
    keys_ = {r['key'] for r in plan['rows']}
    if ticked is None:
        return [r for r in plan['rows'] if r['action']]
    if not isinstance(ticked, list) or any(not isinstance(k, str) for k in ticked):
        raise errors.ValidationFailed('Send ticked rows as a list of keys')
    unknown = set(ticked) - keys_
    if unknown:
        raise errors.ValidationFailed('Unknown sync rows: ' + ', '.join(sorted(unknown)[:5]))
    rows = [r for r in plan['rows'] if r['key'] in set(ticked)]
    if any(not (r['tickable'] or r.get('removable')) for r in rows):
        raise errors.ValidationFailed('Only rows with something to do can be ticked')
    return rows


def _flag(db, source, receipt):
    name = 'imported from ' + LABELS[source]
    row = db.execute("SELECT id FROM main.flag WHERE kind='tag' AND lower(name)=lower(?) AND archived_at IS NULL", (name,)).fetchone()
    if row:
        return row[0]
    identifier = uuid4().hex
    db.execute("INSERT INTO main.flag(id, name, kind, shown_on_grid, created_at) VALUES(?, ?, 'tag', 0, ?)", (identifier, name, store_now()))
    receipt['flag_created'] = identifier
    return identifier


def _placed_wish(db, wish_list, item_id, kind, count, via, actor, terms=None):
    """Raise the live wish of the item in the list by `count`, keeping its condition, or make one with `terms` (price, currency and condition), and return the receipt entry."""
    from .. import add
    old = db.execute('SELECT condition FROM main.wish WHERE wishlist_id=? AND item_id=? AND color_key=0 AND archived_at IS NULL', (wish_list, item_id)).fetchone()
    scratch = {}
    values = dict(condition=old['condition'] if old else (terms or {}).get('condition') or 'any')
    if old is None and terms:
        values.update(max_price=terms.get('max_price'), max_price_currency=terms.get('max_price_currency'))
    add._add_wish(db, dict(list_id=wish_list, item_id=item_id, kind=kind, color_id=None, quantity=count, decision='another', **values), scratch, via, actor)
    return scratch['wish']


def placement_target(db, item_id):
    """#522 slice 6: `(item id, problem)` for a placement onto `item_id`: a merged item is replaced by the item it was merged into, as
    `translate` does; an unknown or retired target has a problem (a sentence) and no placement."""
    target = items._merged_target(db, item_id)
    live = found = False
    for store in _stores(db):
        column = 'catalogue_retired_at' if store == 'main' else 'retired_at'
        row = db.execute(f'SELECT {column} FROM {store}.item WHERE id=?', (target,)).fetchone()
        if row is not None:
            found, live = True, row[0] is None
            break
    if not found:
        return target, f'Unknown item {item_id}'
    if not live:
        return target, f'Item {item_id} is retired'
    return target, None


def _item_kind(db, item_id):
    rows = _item_rows(db, [item_id], 'id, kind')
    return next(iter(rows.values()))['kind'] if rows else None


def placement_problem(db, entry, target, link=None):
    """#522 slice 6: why the unmatched `entry` cannot be placed on item `target` (a sentence), or None. What the preview's dropdown could
    offer is all the web and the API accept: no part (loose stock of a part needs a colour a lot does not give), and a wishlist lot only on a
    set-like item, in a list that is not archived."""
    kind = _item_kind(db, target)
    if kind == 'part':
        return 'A part needs a colour: add it by hand'
    if not without(db, [target]):      # a remote lot is never linked to a custom set
        return CUSTOM_REFUSED['link']
    boid = entry.get('boid')
    if boid:      # one Brick Owl item has one manual placement: a second one on another item would silently move the first
        other = db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl' AND provider_kind=? AND provider_key=? AND status='manual' "
                           'AND color_key=0', (brickowl_run.LINK_KIND, boid)).fetchall()
        elsewhere = [items._merged_target(db, r['item_id']) for r in other]
        elsewhere = [i for i in elsewhere if i != target]
        if elsewhere:
            number = _names(db, elsewhere[:1]).get(elsewhere[0], (None, None))[0]
            return f'Brick Owl item already placed on {number or "another item"}'
    if entry['kind'] == 'wanted':
        if kind not in SETLIKE:
            return 'A wishlist lot can only be placed on a set'
        wish_list = entry.get('wish_list') or (link or {}).get('wish_list') or 'default'
        if not _list_is_live(db, wish_list):
            return f"The Brick Work wishlist {entry.get('list_name') or wish_list} is archived"
    return None


def _lot_label(entry):
    """What the user sees for an unmatched lot: `lot <id>` (its Brick Owl lot id, else the set number), else `Brick Owl lot`."""
    lots = entry.get('lot_ids') or ()
    ident = (lots[0] if lots else None) or entry.get('remote_no')
    return f'lot {ident}' if ident else 'Brick Owl lot'


def _late_problem(db, plan, entry, item_id, problem):
    """The sentence for a refusal that can arise between queueing and running (with a `late` list it skips this lot only), or None. Single place, use it rather than writing a copy."""
    offered = {items._merged_target(db, c.get('item_id')) for c in entry.get('candidates') or () if c.get('item_id')}      # a merge since the preview moved both sides
    if problem:
        return f'{problem} for {_lot_label(entry)}'
    if plan.get('source') == 'brickowl' and unmatched_choice(db, 'brickowl') != 'ask':
        return f'Placements are switched off for {_lot_label(entry)}: unmatched lots are always skipped'
    if item_id not in offered and any(c.get('kind') in SETLIKE for c in entry.get('candidates') or ()):
        return f'Place {_lot_label(entry)} on one of the items offered for it'      # the typed box is for a lot with no set to place it on
    return None


def _validate_placements(db, plan, placements, late=None):
    """Validate `{unmatched key: item_id}` placements before any write; return `[(key, entry, item_id)]`. A merged item is replaced by its
    target. The same Brick Owl item placed twice on the same item (an owned and a wishlist lot) is fine; on two items it is refused. New checks go into its helpers, not back into the body."""
    if placements is None:
        return []
    if not isinstance(placements, dict):
        raise errors.ValidationFailed('Send placements as an object of row key to item id')
    unmatched = {e['key']: e for e in plan.get('unmatched') or ()}
    seen_boids, out = {}, []
    for key, item_id in placements.items():
        if not isinstance(key, str) or key not in unmatched:
            raise errors.ValidationFailed(f'Unknown unmatched row: {key}')
        entry = unmatched[key]
        boid = entry.get('boid')
        if entry.get('unreadable') or not boid:
            raise errors.ValidationFailed(f'Unmatched row {key} cannot be placed')
        if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id <= 0:
            raise errors.ValidationFailed(f'Invalid item for {key}')
        item_id, problem = placement_target(db, item_id)
        problem = problem or placement_problem(db, entry, item_id, plan.get('link'))
        late_problem = _late_problem(db, plan, entry, item_id, problem)
        if late_problem:
            if late is None:
                raise errors.ValidationFailed(late_problem)
            late.append(dict(key=key, lot=_lot_label(entry), reason=late_problem))
            continue
        if seen_boids.setdefault(boid, item_id) != item_id:
            raise errors.ValidationFailed(f'Two placements cannot name the same Brick Owl item ({boid}) on different items')
        out.append((key, entry, item_id))
    return out


def _place_link(db, key, entry, item_id, stamp):
    """Write or upgrade the manual Brick Owl set link for a placed lot and return its receipt entry."""
    items.ensure(db, item_id)
    evidence_json = json.dumps({'set_number': entry['remote_no']}, sort_keys=True)
    existing = db.execute(
        'SELECT id, status, method, origin, evidence_json FROM main.item_link '
        "WHERE provider='brickowl' AND provider_kind=? AND provider_key=? AND item_id=? AND color_key=0",
        (brickowl_run.LINK_KIND, entry['boid'], item_id)).fetchone()
    if existing is None:
        link_id = db.execute(
            'INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, evidence_json, decided_at) '
            "VALUES(?, NULL, 'brickowl', ?, ?, 'manual', 'user', 'user', ?, ?)",
            (item_id, brickowl_run.LINK_KIND, entry['boid'], evidence_json, stamp)).lastrowid
        return dict(item_id=item_id, key=key, link_id=link_id, previous=None, created=True)
    if existing['status'] != 'manual':
        previous = dict(status=existing['status'], method=existing['method'], origin=existing['origin'], evidence_json=existing['evidence_json'])
        db.execute("UPDATE main.item_link SET status='manual', method='user', origin='user', evidence_json=?, decided_at=? WHERE id=?",
                   (evidence_json, stamp, existing['id']))
        return dict(item_id=item_id, key=key, link_id=existing['id'], previous=previous, created=False)
    return dict(item_id=item_id, key=key, link_id=existing['id'], previous=None, created=False)


def _placed_row(entry, item_id, name, here_count, count, wish_list):
    """Synthetic pull row for a placed Brick Owl lot, matching `_ticked` row shape."""
    row = dict(key=row_key(entry['kind'], item_id, entry.get('wishlist_id')), kind=entry['kind'], item_id=item_id,
               number=entry['remote_no'], name=name, remote_no=entry['remote_no'], remote=entry['remote'],
               here=here_count, baseline_remote=None, baseline_here=None, kept=False, kept_gone=False,
               state='add', action='add', count=count, tickable=True, removable=False)
    if entry['kind'] == 'wanted':
        row['wish_list'] = entry.get('wish_list') or wish_list
        if 'wishlist_id' in entry:
            row['wishlist_id'] = entry['wishlist_id']
        if 'list_name' in entry:
            row['list_name'] = entry['list_name']
    return row


def _already(db, done):
    """The reply for a plan already applied; one that placed lots says so again (the receipt keeps the report), so a retried job still reports them."""
    out = dict(event_id=done['event_id'], already_applied=True, counts=done['counts'])
    row = db.execute('SELECT new_value FROM main.event WHERE id=?', (done['event_id'],)).fetchone()
    try:
        report = json.loads(row[0]).get('placed_report') if row and row[0] else None
    except (TypeError, ValueError, AttributeError):
        report = None
    if report:
        out['placed'] = report
    return out


def _lost_removal_clash(section, rows, lost, picks):
    """Refuse a pull whose ticked removal and Lost Parts step name the same copy; single place, use it rather than writing a copy."""
    chosen = picks if isinstance(picks, dict) else {}
    targets = {}     # item id -> the copies Lost Parts writes; several site numbers can name one item
    for e in section.get('sets') or ():
        if not (lost is None or e.get('state') == 'pick' or e['set_no'] in lost):
            continue
        copy_id = chosen.get(e['set_no']) if e.get('state') == 'pick' else e.get('copy_id')
        if isinstance(copy_id, (int, str)):      # anything else is refused by lost_parts.apply's own check, later
            targets.setdefault(e['item_id'], set()).add(copy_id)
    for row in rows:      # the copy Lost Parts writes: the pick, or the one copy the plan names
        if row.get('removable') and (set(row.get('remove_ids') or ()) & targets.get(row['item_id'], set())):
            raise errors.ValidationFailed(f"Set {row['number']}: the same copy can't be removed and get Lost Parts; untick one")


def _lot_terms(db, plan, row):
    """The Brick Owl price and condition of a wanted row, or None when its lot is not exactly one; single place, use it rather than writing a copy."""
    plan_lots = (plan.get('remote') or {}).get('lots') or (plan.get('state') or {}).get('lots') or plan.get('lots') or {}
    lots = brickowl_run.row_lots(plan_lots, row) if plan_lots else []
    if len(lots) == 1 and not row.get('several_lots'):      # Q5: one lot in this wishlist; several (or none) carry no price and no condition
        lot = lots[0]
        price = lot.get('price')
        max_price = None
        if price is not None:
            q = Decimal(price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            max_price = str(q) if q > 0 else None
        return dict(max_price=max_price,
                    max_price_currency=link_currency(db, plan['link']) if max_price is not None else None,
                    condition=lot.get('condition') or 'any')
    return None


def _place_lots(db, plan, placed, rows, receipt, wish_list, stamp):
    """Link the lots the person placed, add the rows their counts call for to `rows`, and return the placed report; single place, use it rather than writing a copy."""
    source, placed_report = plan['source'], []
    receipt['placed'] = []
    by_key = {r['key']: r for r in plan.get('rows') or ()}
    held = frozenset(item_id for _, _, item_id in placed)      # loose stock of a placed part or minifigure counts as held
    counted = _placed_ids(db, source)      # items whose stock this pull's plan already counted: before any link is made here
    owned_here = _here_owned(db, held | counted) if any(e['kind'] == 'owned' for _, e, _ in placed) else {}
    wanted_here, total = {}, {}
    names = _names(db, [item_id for _, _, item_id in placed])
    per_row = {}
    for _, entry, item_id in placed:
        plan_key = row_key(entry['kind'], item_id, entry.get('wishlist_id'))
        per_row[plan_key] = per_row.get(plan_key, 0) + 1
    for key, entry, item_id in placed:
        receipt['placed'].append(_place_link(db, key, entry, item_id, stamp))
        plan_key = row_key(entry['kind'], item_id, entry.get('wishlist_id'))
        if entry['kind'] == 'owned':
            here_count = owned_here.get(item_id, 0)
        else:
            entry_list = entry.get('wish_list') or wish_list
            if entry_list not in wanted_here:
                wanted_here[entry_list] = _here_wanted(db, entry_list)
            here_count = wanted_here[entry_list].get(item_id, 0)
        # plan_pull's rule over every lot on the item: the remote counts of all lots against what is here; what the item's own plan row
        # (a lot Brick Work already matched) adds is not added twice
        if plan_key in by_key:
            matched = by_key[plan_key]['remote']
        elif entry['kind'] == 'owned' and item_id not in counted and _item_kind(db, item_id) not in SETLIKE:
            matched = 0      # loose stock the plan never counted: same count here is a link only, a different one the usual row (#522 slice 6)
        else:
            matched = here_count
        before = total.get(plan_key, matched)
        total[plan_key] = before + (entry.get('remote') or 0)
        count = max(0, total[plan_key] - here_count) - max(0, before - here_count)
        if count > 0:
            _, label = names.get(item_id, (None, None))
            rows.append(_placed_row(entry, item_id, label, here_count, count, wish_list))
            rows[-1]['several_lots'] = per_row[plan_key] > 1 or plan_key in by_key      # one row's terms are for one lot only
    for link, (key, entry, item_id) in zip(receipt['placed'], placed):
        candidate = next((c for c in entry.get('candidates') or () if c.get('item_id') == item_id), None)
        kind = 'set' if ((candidate or {}).get('kind') == 'set' or (candidate is None and _is_set(db, item_id))) else 'loose'
        own_number, own_name = names.get(item_id, (None, None))
        placed_report.append(dict(key=link['key'], item_id=item_id, number=own_number or entry['remote_no'], name=own_name, kind=kind))
    return placed_report


def _take_row(db, plan, row, receipt, touched, flag, wish_list, via, actor):
    """Take in one ticked row (a wish, a removal, copies of a set or loose stock), noting it in `receipt` and `touched`; single place, use it rather than writing a copy."""
    from .. import add, wishlists
    item_id = row['item_id']
    items.ensure(db, item_id)
    kind = db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()[0]
    touched.add(item_id)
    if row['kind'] == 'wanted':
        row_list = row.get('wish_list') or wish_list
        wishlists.require(db, row_list)
        terms = _lot_terms(db, plan, row) if plan['source'] == 'brickowl' else None
        receipt['wishes'].append(_placed_wish(db, row_list, item_id, kind, row['count'], via, actor, terms))
    elif kind == 'set' and row.get('removable'):
        receipt['removed'] += removal.archive(db, row, via, actor)      # #798: Take N from the site, Remove here
    elif kind == 'set':
        for _ in range(row['count']):
            copy_id, waiting = add._add_copy(db, dict(item_id=item_id, condition=None, completeness=None, note=None), via, actor)
            receipt['copies'].append(copy_id)
            receipt['guards'][copy_id] = dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())
            db.execute('INSERT INTO main.copy_flag(copy_id, flag_id) VALUES(?, ?)', (copy_id, flag))
            if waiting:
                receipt['pending'].append(dict(waiting, copy_id=copy_id))
    else:
        change = stock.add_loose(db, item_id=item_id, quantity=row['count'], condition=None, via=via, actor=actor)
        receipt['stock'].append(change)
        loose_stock._add_tagged(db, receipt, flag, change)


def _pull_counts(receipt):
    """The counts a pull's result page and receipt name, from what its receipt holds; single place, use it rather than writing a copy."""
    counts = dict(copies=len(receipt['copies']), stock=sum(c['quantity'] for c in receipt['stock']),
                  wishes_added=sum(1 for w in receipt['wishes'] if w['created']),
                  wishes_changed=sum(1 for w in receipt['wishes'] if not w['created']))
    if receipt['removed']:
        counts['removed'] = len(receipt['removed'])      # #798: only a pull that took copies off says so
    if receipt.get('lost', {}).get('sets'):
        lost_counts = receipt['lost']
        counts.update(lost_sets=len(lost_counts['sets']), lost_added=lost_counts['added'], lost_replaced=lost_counts['replaced'],
                      lost_cleared=lost_counts['cleared'])
    return counts


def apply_pull(db, plan_id, ticked=None, *, late=None, lost=None, picks=None, lists=None, kept=None, kept_covered=KINDS, kept_skipped=(), incoming=None, mark_only=False, placements=None, via=None, actor=None):
    """Place one copy per missing unit of a set (design 4.3's preselection; flagged, condition and completeness unset), loose stock of the
    other kinds, and the missing wishes, in one transaction with one receipt. A ticked removal row (`removable`, with its `remove_ids`) archives
    those copies; nothing else is deleted or lowered.

    Lost Parts (#457): a Rebrickable plan that read them also writes the missing marks of the ticked sets (`lost`: set numbers, None for every
    set that has a copy to use) on the copy the plan names, or on the copy `picks` ({set number: copy id}) chooses for a set with several. That
    can lower or clear a mark, by the rule the plan froze. Each copy's marks are one `checker.mark` receipt; this pull's receipt keeps their
    event ids, so its one Undo takes the sets, stock, wishes and marks back together.

    Last synced from (#531) is written only on rows of the kinds ('owned', 'wanted') that come in: `incoming`, which a run takes from its own
    directions. Any other pull uses the saved directions of the site and the kinds of the rows it takes in.

    `mark_only`: a run with nothing to take in. The pull then writes its receipt and Last synced from and nothing else: no row, no Lost Parts
    step, no list rename or drop. It leaves the baseline as it is, and so does its Undo: a new baseline would make a set gone here read as
    already seen, and no longer offer to remove it at the site."""
    # A driver over its helpers: new branches go into the helpers, not back into this body.
    from .. import pictures, plans
    from ..admin import origin
    from .. import add
    from ..pipeline import queue_new_items
    try:
        plan = load_plan(db, plan_id, 'pull')
    except PlanExpired:      # the file is gone or too old: a plan applied before still answers from the database (#1205)
        done = plans.applied(db, 'sync', plan_id)
        if done:
            return _already(db, done)
        raise
    done = plans.applied(db, 'sync', plan_id)           # the database decides; the plan file can say applied for a write that rolled back
    if done:
        return _already(db, done)
    rows = _ticked(plan, ticked)
    placed = _validate_placements(db, plan, placements, late)
    placed_report = []
    section = plan.get('lost')
    if section and section.get('on') and not mark_only:
        _lost_removal_clash(section, rows, lost, picks)
    list_choices = _list_choices(plan, lists)
    if mark_only:
        rows, list_choices = [], {key: 'keep' for key in list_choices}      # a name recorded here stays, also where the preview's default is Rename
    if via is None:
        via, actor = origin()
    source, stamp = plan['source'], store_now()
    wish_list = plan['link'].get('wish_list') or 'default'
    receipt = dict(plan=plan_id, source=source, copies=[], stock=[], wishes=[], pending=[], flag=None, flag_created=None, baseline_before=None,
                   stock_flags=[], guards={}, jobs=[], synced=[], removed=[])
    from .. import wishlists
    with transaction(db), origins.adding(source):      # #551: every row this pull makes reads Added via <site>
        done = plans.applied(db, 'sync', plan_id)       # checked again under the write lock: a second submit waits here and finds the first one's marker
        if done:
            return _already(db, done)
        if source != 'brickowl':      # Brick Owl: each wanted row needs its own list (below), so one archived list blocks only its rows
            wishlists.require(db, wish_list)
        if placed and not mark_only:
            placed_report = _place_lots(db, plan, placed, rows, receipt, wish_list, stamp)
        if incoming is None:      # no run says: the saved directions, and whatever this pull takes in, which comes in by that
            from . import run as sync_run
            incoming = tuple({*sync_run.kinds_in(sync_run.directions(db, source)), *(r['kind'] for r in rows)})
        adds_owned = any(r['kind'] == 'owned' and not r.get('removable') and r['count'] > 0 for r in rows)
        flag = receipt['flag'] = _flag(db, source, receipt) if adds_owned else None
        touched = set()
        for row in rows:
            _take_row(db, plan, row, receipt, touched, flag, wish_list, via, actor)
        if section and section.get('on') and not mark_only:
            receipt['lost'] = _lost_report(section, lost_parts.apply(db, section, lost, picks, new_copies=set(receipt['copies']),
                                                                    translate=translate, flag_name='imported from ' + LABELS[source]))
        receipt['lists'] = _apply_lists(db, plan, list_choices) if not mark_only and (plan.get('lists') or {}).get('keep') else dict(renamed=[], dropped=[])
        left_out = left_out_lists(kept_skipped)
        receipt['synced'] = _mark_synced(db, plan, wish_list, stamp, list_choices, left=_unticked(plan, rows), kinds=incoming, left_out=left_out)
        receipt['jobs'] = queue_new_items(db, touched)
        add.queue_models(db, receipt['copies'], via, actor, wish_item_ids=[w['after']['item_id'] for w in receipt['wishes'] if w['created']])
        if mark_only:
            receipt['marks_only'] = True
            receipt['marked'] = pull_marked_rows(db, plan, incoming, left_out)      # rows, not Last synced from lines: Last runs names the count
        else:
            receipt['baseline_before'] = _setting(db, source, 'baseline')
            baseline_after = _baseline(db, plan, wish_list, kept, [r['key'] for r in rows], (receipt['baseline_before'] or {}).get('kept'), kept_covered, kept_skipped, receipt['baseline_before'])
            receipt['baseline_changed'] = _baseline_changed(receipt['baseline_before'], baseline_after)
            _put(db, source, 'baseline', baseline_after)
        counts = receipt['counts'] = _pull_counts(receipt)
        if placed_report:
            receipt['placed_report'] = placed_report      # what the result page names; a retried job reads it back
        _put(db, source, 'last_pull', dict(at=stamp, plan=plan_id, counts=counts))
        event = audit_returning_id(db, 'sync:' + plan_id, 'receipt', None, receipt, via=via, actor=actor)
        plans.mark(db, 'sync', plan_id, dict(event_id=event, counts=counts, at=stamp), source=source, created_at=plan['created_at'])
    pictures.queue_missing(db, touched, via=via, actor=actor)     # #183: items that had a job but still lack a picture (new ones are queued above)
    plan['applied'] = dict(event_id=event, counts=counts, at=stamp)
    try:
        _store_plan(db, plan)
    except Exception as exc:
        LOG.warning('Failed to store sync plan %s after commit: %s', plan_id, type(exc).__name__)
    out = dict(event_id=event, already_applied=False, counts=counts)
    if placements:
        out['placed'] = placed_report
    return out


def _apply_lists(db, plan, choices):
    """#531: Rename it puts the new name on every row that carries the list; Drop the name removes the list from every row's source detail.
    Returns what Undo needs: `{renamed: [touch entries], dropped: [rows]}`."""
    out = dict(renamed=[], dropped=[])
    names = (plan.get('lists') or {}).get('names', {})
    for key, action in choices.items():
        if str(key).startswith('part:'):
            continue
        if action == 'rename':
            out['renamed'] += origins.rename_list(db, 'rebrickable', key, names[key])
        elif action == 'drop':
            out['dropped'] += origins.drop_list(db, 'rebrickable', key)
    return out


def left_out_lists(skipped):
    """The Brick Owl wishlist ids a run left out, from the `'@<wishlist id>'` entries of its skipped set."""
    return {s[1:] for s in skipped or () if isinstance(s, str) and s.startswith('@')}


def _unticked(plan, rows):
    """(baseline bucket, item id) of the rows the person could tick and did not."""
    legacy = _legacy(plan['source'], plan['link'])
    return {(bucket(r, legacy), r['item_id']) for r in plan['rows'] if r['tickable']} - {(bucket(r, legacy), r['item_id']) for r in rows}


def pull_marked_rows(db, plan, kinds, left_out=()):
    """How many rows here a pull of `plan` that takes nothing in would write Last synced from on, for the `kinds` that come in (#531). A run
    with nothing to add must still run its pull when there are any, or the rows that already match are never marked."""
    wish_list = plan['link'].get('wish_list') or 'default'
    targets = _synced_targets(db, plan, wish_list, None, _unticked(plan, []), kinds, left_out)
    return len({(table, row_id) for table, row_id, *_ in targets})


def _mark_synced(db, plan, wish_list, stamp, choices=None, left=frozenset(), kinds=KINDS, left_out=()):
    """Last synced from (#551): every live copy, set-like stock row and wish of the linked list whose item the site holds now reads as
    matched to the site at this pull, whether this pull made it or not, for the `kinds` that come in (copies and stock are 'owned', wishes
    'wanted'); a row the person left unticked (`left`: (kind, item id)) is not touched. Returns `{table: [touch entries]}` for the receipt."""
    source = plan['source']
    out = dict(copy=[], stock=[], wish=[])
    for table, row_id, list_key, list_name in _synced_targets(db, plan, wish_list, choices, left, kinds, left_out):
        out[table].append(origins.touch(db, table, row_id, source, at=stamp, list_key=list_key, list_name=list_name))
    return out


def _synced_targets(db, plan, wish_list, choices, left, kinds=KINDS, left_out=()):
    """`(table, row id, list key, list name)` for each Last synced from line `_mark_synced` writes."""
    mapping = _translate(db, plan['source'], _numbers(plan['remote']))
    lists = plan.get('lists')
    if plan['source'] == 'rebrickable' and lists and lists['keep']:
        yield from _synced_targets_by_list(db, wish_list, mapping, lists, str(plan['link'].get('wishlist') or ''), choices or {}, left, kinds)
        return
    owned = json.dumps(_held(mapping, plan['remote']['owned'], 'owned', left))
    yield from _rows_of(db, _target_queries(wish_list, owned if 'owned' in kinds else None))
    if 'wanted' not in kinds:
        return
    for slot in _wanted_slots(plan['source'], plan.get('link') or {}, plan['remote']):      # a plan made before links were stored has none
        name = bucket(dict(kind='wanted', wishlist_id=slot['wid']))
        if slot['wid'] and (slot['wid'] in left_out or not _list_is_live(db, slot['wish_list'])):      # a wishlist the run left out, or an archived Brick Work list, is left alone
            continue
        wanted = json.dumps(_held(mapping, slot['there'], name, left))
        yield from _rows_of(db, _target_queries(slot['wish_list'], None, wanted))


def _held(mapping, counts, name, left):
    """The sorted item ids of the numbers in `counts` that the site holds and that are not in `left` under `name`; single place, use it rather than writing a copy."""
    return sorted({mapping[n] for n, q in counts.items() if q and mapping.get(n) and (name, mapping[n]) not in left})


def _rows_of(db, queries, key='', name=None):
    """`(table, row id, key, name)` for each row the `queries` find, read lazily one query at a time; single place, use it rather than writing a copy."""
    for table, sql, args in queries:
        for r in db.execute(sql, args).fetchall():
            yield table, r[0], key, name


def _target_queries(wish_list, owned=None, wanted=None):
    """The live rows of the items in `owned` (copies and set-like stock) and in `wanted` (wishes of the linked list), as (table, sql, args)."""
    queries = []
    if owned is not None:
        queries.append(('copy', 'SELECT id FROM main.copy WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?)) ORDER BY id', (owned,)))
        queries.append(('stock', f'SELECT id FROM main.stock WHERE archived_at IS NULL AND quantity>0 AND kind IN ({_KINDS_SQL}) '
                        'AND item_id IN (SELECT value FROM json_each(?)) ORDER BY id', (owned,)))
    if wanted is not None:
        queries.append(('wish', f'SELECT id FROM main.wish WHERE archived_at IS NULL AND wishlist_id=? AND kind IN ({_KINDS_SQL}) '
                        'AND item_id IN (SELECT value FROM json_each(?)) ORDER BY id', (wish_list, wanted)))
    return queries


def _synced_targets_by_list(db, wish_list, mapping, lists, wish, choices, left, kinds):
    """Last synced from per Rebrickable list (#531): a set in two lists gets two lines, each with the list's name as read now (or the name
    recorded before, when the person chose to keep it over a rename at Rebrickable)."""
    recorded = origins.lists_of(db, 'rebrickable')
    for key in sorted(lists['members']):
        name = recorded[key][0] if choices.get(key) == 'keep' and key in recorded else lists['names'][key]
        kind = 'wanted' if key == wish else 'owned'
        if kind not in kinds:
            continue
        items = json.dumps(sorted({mapping[n] for n in lists['members'][key] if mapping.get(n) and (kind, mapping[n]) not in left}))
        yield from _rows_of(db, _target_queries(wish_list, **{kind: items}), key, name)


def _lost_report(section, report):
    """What the pull's receipt (and its result page) keeps of the Lost Parts step."""
    return dict(status=section['status'], message=section.get('message'), rule=section['rule'], clearing=section['clearing'],
                unreadable=section['unreadable'], events=report['events'], sets=report['sets'], added=report['added'], replaced=report['replaced'],
                cleared=report['cleared'], unmatched=report['unmatched'], left_out=report['left_out'], skipped=report['skipped'], labelled=report['labelled'],
                unmatched_sets=section['unmatched_sets'])


def kept_rows(rows, keys, resolved=(), existing=None, covered=KINDS, skipped=(), legacy=None):
    """`{bucket: {item id as text: [remote, here]}}`: the Keep choices still standing after a run (#686); a bucket is a kind, or `wanted@<wishlist
    id>` for a Brick Owl wishlist pair. A conflict row of `rows` is kept when it
    is named in `keys` (the run's choice Keep) or was already kept, unless this run resolved it (`resolved`: the row keys it took or sent). The
    run covers the kinds in `covered` and every set but `skipped` (the item ids the run could touch and the person did not pick). For a row it
    covers, an entry whose row is no longer a conflict (the counts met, or the set is gone) is dropped. The entries of a kind or a set it does
    not cover stay as they are, and its rows are not written. A stale pair ends itself too: it counts only while both counts still equal it.
    A row left as 'Gone there' is kept as `[0, here, 'gone']` while the site holds no copy; taking the copies away, sending them there, or the
    site having the set again ends it, while a change in the count here does not. A bare `wanted` entry made before several wishlists is the
    first pair's (`legacy`)."""
    keys, resolved, skipped = set(keys or ()), set(resolved or ()), set(skipped or ())
    out = {}
    for name, items in (existing or {}).items():
        kind = name.split('@')[0]
        unpicked = '@' + (name.partition('@')[2] or (legacy if name == 'wanted' else None) or '') in skipped      # a wishlist the run left out (#522 slice 4): its entries stay; a bare `wanted` is the first pair's
        left = {item: pair for item, pair in items.items() if kind not in covered or int(item) in skipped or unpicked}
        if left:
            out.setdefault(f'wanted@{legacy}' if name == 'wanted' and legacy else name, {}).update(left)
    for row in rows:
        if row['kind'] not in covered or row['item_id'] in skipped or row['key'] in resolved:
            continue
        if row.get('state') == 'conflict' and (row['key'] in keys or row.get('kept')):
            out.setdefault(bucket(row, legacy), {})[str(row['item_id'])] = [row['remote'], row['here']]
        elif _gone_row(row):      # #798: a gone-there row stays remembered while the site holds no copy and the copies are still here
            out.setdefault(bucket(row, legacy), {})[str(row['item_id'])] = [0, row['here'], 'gone']
    return out


def remember_kept(db, source, rows, keys, covered=KINDS, skipped=()):
    """A run's Keep choices are written before its stages run (#686), whatever the stages do: only the `kept` map of the baseline changes (no
    receipt, nothing to undo). `rows` are the rows the person saw, `covered` the kinds the run shows."""
    with transaction(db):
        baseline = _setting(db, source, 'baseline', {'remote': {'owned': {}, 'wanted': {}}, 'here': {'owned': {}, 'wanted': {}}})
        kept = kept_rows(rows, keys, existing=baseline.get('kept'), covered=covered, skipped=skipped, legacy=_legacy(source, _setting(db, source, 'link', {})))
        if (baseline.get('kept') or {}) != kept:
            _put(db, source, 'baseline', dict(baseline, kept=kept) if kept else {k: v for k, v in baseline.items() if k != 'kept'})


def _old_bucket(old, section, name, wid, legacy):
    """The earlier baseline's counts for a bucket, or the bare `wanted` bucket of a Brick Owl link saved before several wishlists; None if neither. Single place, use it rather than writing a copy."""
    return _read(old.get(section), name, 'wanted' if wid and wid == legacy else None, missing=True)


def _baseline(db, plan, wish_list, kept=None, resolved=(), existing=None, covered=KINDS, skipped=(), before=None):
    """Remote counts as last seen and here counts now, per item id (as text: JSON keys), and the Keep choices still standing (#686), including
    the marked `[0, here, 'gone']` entries of rows left as 'Gone there' (#798). A Brick Owl wishlist pair has its own bucket,
    `wanted@<wishlist id>`, in each of the three; every other site keeps `owned` and `wanted`."""
    # new branches go into helpers like _old_bucket, not back into this body
    mapping = _translate(db, plan['source'], _numbers(plan['remote']))
    remote, here = {}, {}
    slots = [dict(kind='owned', wid=None, there=plan['remote']['owned'], here=_here_owned(db, _placed_ids(db, plan['source'])))]
    slots += [dict(s, kind='wanted', here=_here_wanted(db, s['wish_list'])) for s in _wanted_slots(plan['source'], plan['link'], plan['remote'])]
    left_out, legacy = left_out_lists(skipped), _legacy(plan['source'], plan['link'])
    old = (before or {})
    for slot in slots:
        name = bucket(dict(kind=slot['kind'], wishlist_id=slot['wid']))
        sides = (('remote', remote), ('here', here))
        # a wishlist the run left out, or a kind it did not cover (with some counts already), keeps the counts it had and nothing of this read is written
        if slot['wid'] in left_out or (slot['kind'] not in covered and any(_old_bucket(old, section, name, slot['wid'], legacy) is not None for section, _ in sides)):
            for section, target in sides:
                if _old_bucket(old, section, name, slot['wid'], legacy) is not None:
                    target[name] = _old_bucket(old, section, name, slot['wid'], legacy)
            continue
        remote[name] = {}
        for number, quantity in slot['there'].items():
            if mapping.get(number):
                key = str(mapping[number])
                remote[name][key] = remote[name].get(key, 0) + quantity
        here[name] = {str(i): n for i, n in slot['here'].items()}
        old_pair = tuple(_old_bucket(old, section, name, slot['wid'], legacy) or {} for section, _ in sides)
        for item_id in skipped:
            if isinstance(item_id, str) and item_id.startswith('@'):
                continue                                  # a wishlist left out, not a set
            key = str(int(item_id))
            if key in old_pair[0] or key in old_pair[1]:
                # a set the run could touch and did not keeps its old pair as one, an absent side being 0, even when this read lost it;
                # with no old count on either side, this read's stays, so a later drop there is still seen
                for counts, target in zip(old_pair, (remote[name], here[name])):
                    if key in counts:
                        target[key] = counts[key]
                    else:
                        target.pop(key, None)
    out = dict(at=now().isoformat(), remote=remote, here=here)
    held = kept_rows(plan['rows'], kept, resolved, existing, covered, skipped, legacy)
    if held:
        out['kept'] = held
    return out


def _baseline_changed(before, after):
    """Per section (`remote`, `here`, `kept`), bucket and string item id whose value changed from `before` to `after`: `[old, new]`."""
    changed = {}
    for section in ('remote', 'here', 'kept'):
        b_sec = (before or {}).get(section) or {}
        a_sec = (after or {}).get(section) or {}
        for name in sorted(set(b_sec) | set(a_sec)):
            b_items = b_sec.get(name) or {}
            a_items = a_sec.get(name) or {}
            for item_id in sorted(set(b_items) | set(a_items)):
                old = b_items.get(item_id)
                new = a_items.get(item_id)
                if old != new:
                    changed.setdefault(section, {}).setdefault(name, {})[item_id] = [old, new]
    if (before or {}).get('at') != (after or {}).get('at'):
        changed['at'] = [(before or {}).get('at'), (after or {}).get('at')]      # when the baseline was read: put back with the entries
    return changed


def _moved_pairs(cur, prev, changed):
    """The (bucket, item id) pairs a later write moved: a send or later run updates (remote, here) together, so if either side moved, both are left. Single place, use it rather than writing a copy."""
    touched_pairs = set()
    for name in sorted({*(changed.get('remote') or {}), *(changed.get('here') or {})}):
        ids = {*(changed.get('remote', {}).get(name) or {}), *(changed.get('here', {}).get(name) or {})}
        for item_id in ids:
            for section in ('remote', 'here'):
                entry = (changed.get(section) or {}).get(name, {}).get(item_id)
                wrote = entry[1] if entry is not None else (prev.get(section) or {}).get(name, {}).get(item_id)
                now_val = (cur.get(section) or {}).get(name, {}).get(item_id)
                if now_val != wrote:
                    touched_pairs.add((name, item_id))
                    break
    return touched_pairs


def _put_back(out, changed, moved):
    """Put each entry the pull changed back to its old value in `out` when it still holds the pull's, unless its pair was `moved`. Single place, use it rather than writing a copy."""
    for section, buckets in (changed or {}).items():
        if section == 'at':
            continue
        sec = out.setdefault(section, {})
        for name, items_ in buckets.items():
            bucket_map = sec.setdefault(name, {})
            for item_id, pair in items_.items():
                old, new = pair
                if section in ('remote', 'here') and (name, item_id) in moved:
                    continue
                if bucket_map.get(item_id) == new:
                    if old is None:
                        bucket_map.pop(item_id, None)
                    else:
                        bucket_map[item_id] = old


def _put_back_at(out, changed):
    """Put the read time back when no later write moved it on. Single place, use it rather than writing a copy."""
    if 'at' in (changed or {}) and out.get('at') == changed['at'][1]:
        if changed['at'][0] is None:
            out.pop('at', None)
        else:
            out['at'] = changed['at'][0]


def _tidy_buckets(out, prev):
    """Buckets as before the pull: an empty one there is kept, an empty one the pull made goes. Single place, use it rather than writing a copy."""
    for section in ('remote', 'here', 'kept'):
        had = prev.get(section)
        sec = out.get(section)
        if sec is not None:
            for name in [n for n, items_ in sec.items() if not items_ and n not in (had or {})]:
                del sec[name]
        if had is not None:
            sec = out.setdefault(section, {})
            for name, items_ in had.items():
                if not items_:
                    sec.setdefault(name, {})
        if section in out and not out[section] and had is None:
            del out[section]


def _restore_baseline(current, changed, before):
    """Restore only the baseline entries this pull changed whose value still equals what this pull wrote."""
    # new rules go into the helpers above, not back into this body
    out = json.loads(json.dumps(current)) if current else {}
    prev = before or {}
    _put_back(out, changed, _moved_pairs(current or {}, prev, changed))
    _put_back_at(out, changed)
    _tidy_buckets(out, prev)
    if before is None and not any(out.get(s) for s in ('remote', 'here', 'kept')):
        return None
    return out


def _wishes_unchanged(db, by_wish):
    """Single place, use it rather than writing a copy: refuse the Undo, before any write, when a wish this pull raised is not what it left."""
    for entries in by_wish.values():
        row = db.execute('SELECT * FROM main.wish WHERE id=?', (entries[0]['id'],)).fetchone()
        if row is None or dict(row) != as_current('wish', entries[-1]['after']):
            raise ValueError(removal.CHANGED)


def _previous_pull(db, source, before_id):
    """Single place, use it rather than writing a copy: the last pull of `source` before event `before_id` that is not undone (`at`, `plan`, `counts`), or None."""
    for earlier in db.execute(f"""SELECT e.at, e.new_value FROM main.event e
                                 WHERE NOT {undoing.undone_sql('e')}
                                   AND e.field='receipt' AND e.entity_kind='sync'
                                   AND json_valid(e.new_value) AND json_extract(e.new_value, '$.source')=? AND e.id < ?
                                 ORDER BY e.id DESC""", (source, before_id)):
        value = json.loads(earlier['new_value'])
        if isinstance(value, dict):
            return dict(at=earlier['at'], plan=value.get('plan'), counts=value.get('counts'))
    return None


def _undo_placed(db, entries):
    """Single place, use it rather than writing a copy: the item links a pull placed, deleted when it made them and put back as they were otherwise."""
    for entry in reversed(entries):
        if entry['created']:
            db.execute('DELETE FROM main.item_link WHERE id=?', (entry['link_id'],))
        elif entry.get('previous') is not None:
            prev = entry['previous']
            db.execute('UPDATE main.item_link SET status=?, method=?, origin=?, evidence_json=? WHERE id=?',
                       (prev['status'], prev['method'], prev['origin'], prev['evidence_json'], entry['link_id']))


def _undo_pull(db, event, via, actor):
    """Reverse one pull exactly: the wishes, the stock, the copies it made (each still untouched), its flag and the baseline. Refused whole when
    anything it wrote was changed since."""
    # new rules go into the helpers above, not back into this body
    from .. import add
    try:
        r = json.loads(event['new_value'])
    except (TypeError, ValueError):
        r = None
    if (not isinstance(r, dict) or not r.get('source') or not r.get('plan') or not isinstance(r.get('guards'), dict)
            or not all(isinstance(r.get(key), list) for key in ('stock', 'wishes', 'copies'))):      # every key the undo reads
        raise ValueError('This sync record is incomplete and cannot be undone')
    stamp = store_now()
    for event_id in reversed((r.get('lost') or {}).get('events', [])):        # #457: the missing marks first; refused whole when a mark changed since
        try:
            undoing.undo_event(db, event_id, via=via, actor=actor)
        except errors.UndoBlocked:
            raise ValueError(removal.CHANGED) from None
    by_wish = {}      # two rows of one pull can raise one wish: the newest `after` is what the wish must still be, the oldest entry is what Undo restores
    for entry in r['wishes']:
        by_wish.setdefault(entry['id'], []).append(entry)
    _wishes_unchanged(db, by_wish)
    for entry in reversed([entries[0] for entries in by_wish.values()]):
        row = db.execute('SELECT * FROM main.wish WHERE id=?', (entry['id'],)).fetchone()
        if entry['created']:
            db.execute('UPDATE main.wish SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, entry['id']))
        else:
            b = entry['before']
            db.execute('UPDATE main.wish SET quantity=?, updated_at=? WHERE id=?', (b['quantity'], b['updated_at'], entry['id']))
        audit(db, 'wish:' + entry['id'], 'undo_sync', dict(row), dict(db.execute('SELECT * FROM main.wish WHERE id=?', (entry['id'],)).fetchone()), via=via, actor=actor)
    flag = r.get('flag')
    for change in reversed(r['stock']):
        stock.undo_added(db, change, via=via, actor=actor)
        if [change['id'], flag] in r.get('stock_flags', [[change['id'], flag]] if change['created'] else []):   # only a link this pull made
            db.execute('DELETE FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], flag))
    removal.restore(db, r.get('removed') or [], via, actor)      # #798: the copies this pull took off, back as they were (refused whole when one changed)
    for copy_id in reversed(r['copies']):
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
        if row is not None and row['archived_at'] is not None:
            continue
        db.execute('DELETE FROM main.copy_flag WHERE copy_id=? AND flag_id=?', (copy_id, flag))
        if (not add._copy_untouched(db, copy_id, r['guards'][copy_id])
                or lending.copy_has_open_lendings(db, copy_id) or lending.borrows_open(db, copy_id)):      # #1822
            raise ValueError(removal.CHANGED)
        if row['inventory_pending']:
            pending.cancel_pending_in(db, copy_id, via=via, actor=actor)
        db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
        audit(db, 'copy:' + copy_id, 'archived_at', None, stamp, via=via, actor=actor)
    if r.get('flag_created'):
        loose_stock._drop_unused_flag(db, r['flag_created'])
    for entries in (r.get('synced') or {}).values():   # a pull saved before 4.8 has none
        for entry in reversed(entries):
            origins.untouch(db, entry)
    named = r.get('lists') or {}
    origins.restore(db, named.get('dropped', []))
    for entry in reversed(named.get('renamed', [])):
        origins.untouch(db, entry)
    _undo_placed(db, r.get('placed') or ())
    if not r.get('marks_only'):
        if 'baseline_changed' in r:
            _put(db, r['source'], 'baseline', _restore_baseline(_setting(db, r['source'], 'baseline'), r['baseline_changed'], r['baseline_before']))
        else:
            _put(db, r['source'], 'baseline', r['baseline_before'])
    last = _setting(db, r['source'], 'last_pull')
    if (last or {}).get('plan') == r['plan']:                    # only the pull still named as the latest one takes its Last sync back
        _put(db, r['source'], 'last_pull', _previous_pull(db, r['source'], event['id']))
    return undoing.mark_undone(db, event, 'sync:' + r['plan'], via=via, actor=actor)


undoing.register('sync', 'receipt', _undo_pull)


def undo(db, event_id):
    """Reverse one pull exactly (`core.undo`); refused when anything it wrote was changed since."""
    return undoing.undo_event(db, event_id)


def _no_wishlist(rows, source):
    for row in rows:
        if row['kind'] == 'wanted' and row['tickable']:
            row.update(action=None, tickable=False, reason=NO_WISHLIST if source == 'brickowl' else f'Link a {LABELS[source]} wishlist to send wishes to')


def _one_item_per_number(db, source, rows):
    """Brick Owl counts per set number, and its lots read back in the form `1234-1`. A row is never sent when its number has another form (the
    lot would not be found again, and each send would add one) or when the number does not name the row's item here (a local twin of a
    catalogue set: its count would replace the other item's lots)."""
    named = _translate(db, source, {r['remote_no'] for r in rows if r['remote_no'] and r['state'] not in ('unmatched', 'not_sent')})
    for row in rows:
        if row['state'] in ('unmatched', 'not_sent'):
            continue
        if len(row.get('remote_numbers') or ()) > 1:
            reason = SEVERAL_NUMBERS      # the item's total cannot be written to the lots of one of them
        elif brickowl_run._normalize_set_number(row['remote_no']) != row['remote_no']:
            reason = SET_NUMBER_FORM
        elif named.get(row['remote_no']) != row['item_id']:
            reason = OTHER_ITEM_NUMBER
        else:
            continue
        row.update(state='not_sent', action=None, tickable=False, reason=reason)      # refused here, not a lot there that Brick Work cannot place (#522 slice 6)


def _price_words(raw):
    """A positive price that rounds to nothing, as the note names it: at most 12 places, so a stored value of a million zeros stays a short note."""
    floor = Decimal('1e-12')
    return format(raw.quantize(floor, rounding=ROUND_DOWN), 'f').rstrip('0') if raw >= floor else 'below ' + format(floor, 'f')


def _send_terms(db, link_value, row):
    """Single place, use it rather than writing a copy: the price, condition and their notes a send that creates a wish lot writes."""
    # #522 slice 5: only a send that creates a lot writes the here wish's price and condition; what it cannot write is said on the row
    price, cur, condition = row.get('here_price'), row.get('here_currency'), row.get('here_condition')
    link_cur = link_currency(db, link_value)
    send_price, notes = None, []
    if price is not None:            # a stored zero is a price that is not sent, not no price at all
        if cur != link_cur:
            notes.append(f'Price in {cur}, the link uses {link_cur}: not sent')
        else:
            unreadable = False
            try:
                send_price = brickowl_run.send_price_text(price)
            except ValueError:
                unreadable = True
            if send_price is None:
                raw = None
                if not unreadable:
                    try:
                        raw = Decimal(str(price))
                        unreadable = not (raw.is_finite() and raw >= 0)
                    except (InvalidOperation, TypeError, ValueError):
                        unreadable = True
                if unreadable:
                    notes.append('Price not readable: not sent')
                else:      # a positive price below 0.0005 rounds to nothing: say its own value, not 0 (#1232)
                    notes.append(f'Price {_price_words(raw)} is not sent' if raw > 0 else 'Price 0 is not sent')
    if condition == 'new':
        row['send_condition'] = 'newi'      # the lowest new code Brick Owl accepts
    elif condition == 'used':
        notes.append('Brick Owl has no used-only minimum: condition not sent')
    row['send_price'] = send_price
    if notes:
        row['terms_note'] = ' · '.join(notes)


def _lookup_ids(db, source, client, out, remote):
    """Single place, use it rather than writing a copy: the set ids a send needs, as (known, waiting, unanswered, throttled, lookups)."""
    known = dict(remote.get('ids', {}))
    missing = [r['remote_no'] for r in out if r['remote_no'] and r['remote_no'] not in known and (source == 'brickset' or r['tickable'])]
    waiting, unanswered, throttled, lookups = set(), set(), set(), None
    if missing and source == 'brickowl':
        # #522: an id asked once is kept on the set's item; only a set with no known id is asked, and an answer is stored as it arrives
        wanted = {r['remote_no']: r['item_id'] for r in out if r['remote_no'] in missing and r['tickable']}      # not a twin refused above: the link goes on the item sent (#1232)
        known.update(brickowl_run.cached_ids(db, wanted))
        todo = {n: i for n, i in wanted.items() if n not in known}
        if todo:
            found, rest, resets_at, failed, slow = client.lookup_ids(todo)
            known.update(found)
            waiting, unanswered, throttled = set(rest), set(failed), set(slow)
        if waiting or unanswered or throttled:      # `budget`: the day's budget stopped the lookups, not a 429 or unanswered number
            lookups = dict(total=len(wanted), done=len(wanted) - len(waiting | unanswered | throttled), resets_at=resets_at, budget=bool(waiting))
    elif missing:
        known.update(client.set_ids(missing))
    return known, waiting, unanswered, throttled, lookups


def _hold_unknown(source, out, known, waiting, unanswered, throttled):
    """Single place, use it rather than writing a copy: a row whose set number has no id is held back (slowed, not asked, unanswered) or unmatched."""
    for row in out:
        if row['remote_no'] and row['remote_no'] not in known and row['state'] != 'unmatched' and (source == 'brickset' or row['tickable']):
            if row['remote_no'] in throttled:      # Brick Owl asked to slow down: the next run asks again
                row.update(action=None, tickable=False, reason=SLOWED)
                continue
            if row['remote_no'] in waiting:        # not asked yet, which is not "does not know": the next run asks
                row.update(action=None, tickable=False, reason=NOT_ASKED)
                continue
            if row['remote_no'] in unanswered:     # asked, but no 200 for this number: the next run asks again
                row.update(action=None, tickable=False, reason=UNANSWERED)
                continue
            row.update(state='unmatched', action=None, tickable=False, reason=LABELS[source] + ' does not know this set number')


def _lot_costs(row, lots, changes, ids):
    """Single place, use it rather than writing a copy: what a send of this row costs at Brick Owl, and a delete that unticks it."""
    # #522: write calls, and one id lookup read for a new lot whose id the plan lacks
    row['calls'] = brickowl_run.row_calls(lots, row['send'], priced=bool(row.get('send_price') or row.get('send_condition'))) if row['tickable'] else 0
    row['lookup'] = brickowl_run.needs_lookup(lots, row['send'], row['remote_no'], ids) if row['tickable'] else 0
    if any(step[0] == 'delete' for step in changes):
        row.update(action=None, deletes_lot=True)


def _rebrickable_target(source, link_value, remote, out, extra):
    """Single place, use it rather than writing a copy: the lists a Rebrickable send reads and writes, and the rows with nowhere to go."""
    extra['per_list'] = {k: dict(v) for k, v in remote['per_list'].items()}
    owned_lists = remote.get('owned_lists') or []
    extra['send_to'] = link_value.get('send_to') or (owned_lists[0] if len(owned_lists) == 1 else None)
    if extra['send_to'] is None:
        for row in out:
            if row['kind'] == 'owned' and row['tickable']:         # a removal or a conflict too: none of them has a list to go to
                row.update(action=None, tickable=False, reason='Link one owned Rebrickable list to send to')
    if not link_value.get('wishlist'):                # #514: with no wishlist linked a wish has nowhere to go, so it is not offered
        _no_wishlist(out, source)


def plan_send(db, source, *, http=None, kinds=None, fetched=None, presence=None):
    """The remote calls a send would make: one row per set whose count differs. Removals unticked. A kind in `presence` compares presence only (None reads Brickset's saved choices). New branches go into its helpers, not back into the body."""
    _source(source)
    if presence is None:
        presence = brickset_fields.presence(brickset_fields.choices(db)) if source == 'brickset' else ()
    client, link_value, remote = _fetch(db, source, http) if fetched is None else fetched
    rows, unmatched = _compare(db, source, link_value, remote, presence)
    if kinds is not None:
        rows = [r for r in rows if r['kind'] in kinds]
    numberless = [r['item_id'] for r in rows if r['remote_no'] is None]
    targets = reverse(db, numberless)
    custom = set(numberless) - set(without(db, numberless))      # their own number is never sent or looked up
    out = []
    for row in rows:
        r, h = row['remote'], row['here']
        if r == h:
            continue
        own = row['remote_no'] is None and row['item_id'] in custom
        remote_no = None if own else row['remote_no'] or targets.get(row['item_id'])
        send = h
        state = 'conflict' if _changed_both(row) else 'remove' if h == 0 else 'add' if r == 0 else 'change'
        unmatched_here = remote_no is None
        no_number = NOT_SENT if own else NO_SET_NUMBER if source == 'brickowl' else 'No set number on ' + LABELS[source] + ' (the item has no number yet)'
        out.append(dict(row, remote_no=remote_no, send=send, state='unmatched' if unmatched_here else state,
                        action='send' if state in ('add', 'change') and not unmatched_here else None,
                        tickable=not unmatched_here,
                        reason=no_number if unmatched_here else None))
    extra = {}
    if source == 'brickowl':
        _one_item_per_number(db, source, out)
        if not pairs(link_value):                                      # a wish has nowhere to go (#514)
            _no_wishlist(out, source)
        else:
            _block_archived(db, out)                                   # a wish list archived here takes nothing: its rows are not offered
    if source in ('brickset', 'brickowl'):
        known, waiting, unanswered, throttled, lookups = _lookup_ids(db, source, client, out, remote)
        if lookups:
            extra['lookups'] = lookups
        _hold_unknown(source, out, known, waiting, unanswered, throttled)
        extra['ids'] = {k: v for k, v in known.items()}
        if source == 'brickowl':
            extra['lots'] = remote['lots']
            extra['lots_at'] = remote.get('gen')      # the generation read with the lots, before the site was called
            for row in out:      # a send that takes a whole lot away there, whatever its condition, says so and is never ticked by default
                lots = brickowl_run.row_lots(remote['lots'], row)
                changes = brickowl_run.lot_changes(lots, row['send']) if row['tickable'] else []
                if row['kind'] == 'wanted' and any(step[0] == 'create' for step in changes):
                    _send_terms(db, link_value, row)
                # #522 slice 5: several lots of one set in one wishlist carry no price or condition; the row says so, and neither is sent
                if row['kind'] == 'wanted' and len(lots) > 1:
                    row['terms_note'] = (row['terms_note'] + ' · ' + SEVERAL_LOTS_NOTE) if row.get('terms_note') else SEVERAL_LOTS_NOTE
                    row.pop('send_price', None)      # a several-lot row never sends a price (or a condition), not even on a create step
                    row.pop('send_condition', None)
                _lot_costs(row, lots, changes, extra['ids'])
    else:
        _rebrickable_target(source, link_value, remote, out, extra)
    plan = dict(id=uuid4().hex, created_at=now().isoformat(), direction='send', source=source, link=link_value,
                remote=_remote_of(remote), state=extra, rows=out, unmatched=unmatched,
                summary=_summary(out, unmatched, rows),
                note='Sending changes ' + LABELS[source] + '. Brick Work\'s Undo cannot reverse a remote change.')
    lookups = (plan.get('state') or {}).get('lookups')      # #522: a plan made while Brick Owl ids were still being looked up says so
    plan.update(complete=not lookups, unasked=(lookups['total'] - lookups['done']) if lookups else 0, resets_at=lookups.get('resets_at') if lookups else None)
    return _save_plan(db, plan)


def credential_words(source):
    return 'key or user token' if source in USER else 'key'


def _brickowl_send_lock(db):
    """Serialise Brick Owl sends across plans and processes so no two sends write from the same lot snapshot."""
    return _file_lock(_root(db) / 'brickowl-send.lock')


def apply_send(db, plan_id, ticked=None, *, http=None):
    """Perform the ticked remote calls in order. Each row records sent, unchanged, failed, paused
    (budget) or key_rejected. A budget stop pauses the rest; a rejected key or token stops the rest.
    Re-applying the same plan retries only rows that were not sent. Nothing is retried silently."""
    plan = load_plan(db, plan_id, 'send')
    if plan['source'] == 'brickowl':
        with _brickowl_send_lock(db):
            return _apply_send(db, load_plan(db, plan_id, 'send'), ticked, http=http)
    return _apply_send(db, plan, ticked, http=http)


WENT = ('sent', 'unchanged')      # single place for "a send row went through": use it rather than writing the tuple again


def _result_counts(rows):
    """Single place for the per-result count of send rows (dicts with a `result`): use it rather than writing a copy."""
    counts = {}
    for row in rows:
        counts[row['result']] = counts.get(row['result'], 0) + 1
    return counts


def _send_status(rows):
    """Single place for the done/partial status of a send stage: use it rather than writing a copy."""
    return 'done' if all(r['result'] in WENT for r in rows) else 'partial'      # a paused or refused row is not done either (#894)


def send_units(source, rows):
    """Single place for how send rows go out, one list per call: Brickset gets one call per set number, any other source one per row. Use it rather than writing a copy."""
    if source != 'brickset':
        return [[row] for row in rows]
    grouped = {}
    for row in rows:
        grouped.setdefault(row['remote_no'], []).append(row)
    return list(grouped.values())


def _resync_lots(db, plan, client):
    """Before a Brick Owl send writes: the lots are read again when another send wrote since or this process died mid-call, and `client` bumps the generation before its first write."""
    current = _bo_generation(db)
    if current != plan['state'].get('lots_at'):      # another send wrote since these lots were read
        plan['state'].pop('lots', None)
        plan['state']['lots_at'] = current
        plan['state']['reread_since_preview'] = True      # kept on the plan: a job applies this plan one unit per call
        _store_plan(db, plan)
    if plan['state'].pop('writing', None):      # the process died inside a call: what arrived there is not known
        plan['state'].pop('lots', None)         # so the lots are read again before anything is written
    bumped = False

    def before_write():
        """Move the generation on once, before the first call that changes Brick Owl in this apply. The lock held by `apply_send` keeps
        another plan from writing from the old snapshot between the bump and the call."""
        nonlocal bumped
        if bumped:
            return
        bumped = True
        plan['state']['lots_at'] = _bo_bump(db)
        _store_plan(db, plan)      # durable before the remote call, even if the final commit never happens
    client.on_write = before_write


def _send_unit(client, source, group, plan):
    """One call for one unit of rows: `(outcome, stop)`, where `stop` is the result that stops the units after it (a paused budget or a refused key), else None."""
    try:
        result = client.send_set(group, plan['link'], plan['state']) if source == 'brickset' else client.send(group[0], plan['link'], plan['state'])
        return dict(result=result, detail=None, at=now().isoformat()), None
    except WaitingForBudget as paused:
        return dict(result='paused', detail='Waiting for the daily budget', retry_at=paused.retry_at), 'paused'
    except KeyRejected:
        return dict(result='key_rejected', detail=LABELS[source] + ' refused the ' + credential_words(source)), 'key_rejected'
    except (SourceError, errors.BrickWorkError, ValueError) as failure:
        return dict(result='failed', detail=LABELS[source] + ' could not be reached'
                    if str(failure).startswith(source + ' could not be reached') else str(failure)), None


def _apply_send(db, plan, ticked=None, *, http=None):
    plan_id = plan['id']
    source = plan['source']
    rows = _ticked(plan, ticked)
    results = plan.setdefault('results', {})
    client = adapters.adapter(db, source, http)
    units = send_units(source, [r for r in rows if results.get(r['key'], {}).get('result') not in WENT])
    stop = None
    if source == 'brickowl':
        _resync_lots(db, plan, client)
    for group in units:
        if stop:
            for row in group:
                results[row['key']] = dict(result=stop, detail=None)
            continue
        if source == 'brickowl' and group[0]['kind'] == 'wanted' and group[0].get('wish_list') and not _list_is_live(db, group[0]['wish_list']):
            name = group[0].get('list_name') or group[0]['wish_list']      # archived since the plan was made: nothing goes out for it
            results[group[0]['key']] = dict(result='failed', detail=f'The Brick Work wishlist {name} is archived')
            _store_plan(db, plan)
            continue
        if source == 'brickowl':
            plan['state']['writing'] = True
            for row in group:
                if row['kind'] == 'wanted' and (row.get('send_price') is not None or row.get('send_condition') is not None):
                    pending = plan['state'].setdefault('terms_pending', {})
                    pending[row['key']] = 'retry' if row['key'] in pending else 'first'      # a marker left by a failed or killed attempt: the terms are owed
            _store_plan(db, plan)
        if source == 'brickowl':
            client.on_mark = lambda: _store_plan(db, plan)      # #821: a create's mark is stored before the create goes out
        outcome, stop = _send_unit(client, source, group, plan)
        plan['state'].pop('writing', None)
        if outcome['result'] in ('paused', 'key_rejected', 'failed'):
            created = plan['state'].get('terms_created') or {}
            pending = plan['state'].get('terms_pending') or {}
            for row in group:      # no create means no terms owed: do not let 'first' become a retry on a lot we did not make
                if row['kind'] == 'wanted' and row['key'] in pending and row['key'] not in created:
                    pending.pop(row['key'], None)
        notes = plan['state'].get('terms_note') or {}
        for row in group:      # a retry that found no single lot owes no terms: the note belongs to this row, not the shared outcome
            entry = dict(outcome)
            if row['key'] in notes:
                entry['detail'] = notes.pop(row['key'])
            if plan['state'].get('reread_since_preview') and entry['result'] == 'unchanged' and not entry.get('detail'):
                entry['detail'] = 'Brick Owl already holds this: a send since this preview made the change.'
            results[row['key']] = entry
        _store_plan(db, plan)
    sent = [r for r in rows if results.get(r['key'], {}).get('result') in WENT]
    summary = _result_counts(results.values())
    report = dict(at=now().isoformat(), plan=plan_id, counts=summary,
                  rows=[dict(key=k, result=v['result'], detail=v.get('detail')) for k, v in results.items()])   # #514: the reason stays with the row
    _record_send(db, source, plan, sent, report)
    return dict(plan=plan_id, counts=summary, rows=[dict(key=k, **v) for k, v in results.items()],
                note='Remote changes are not undone by Brick Work\'s Undo.')


def _record_send(db, source, plan, sent, report):
    """The closing transaction of a send: the baseline moves for the rows that went, the report is kept and the audit is written."""
    with transaction(db):
        baseline = _setting(db, source, 'baseline', {'remote': {'owned': {}, 'wanted': {}}, 'here': {'owned': {}, 'wanted': {}}})
        legacy = _legacy(source, plan['link'])
        if legacy:      # a bucket made before several wishlists is the first pair's: it moves to its own name
            _rekey_legacy(baseline, legacy)
        for row in sent:
            name = bucket(row, legacy)
            baseline.setdefault('remote', {}).setdefault(name, {})[str(row['item_id'])] = row['send']
            baseline.setdefault('here', {}).setdefault(name, {})[str(row['item_id'])] = row['here']
            (baseline.get('kept') or {}).get(name, {}).pop(str(row['item_id']), None)      # sent: no longer a kept conflict (#686)
        if 'kept' in baseline:
            baseline['kept'] = {k: v for k, v in (baseline['kept'] or {}).items() if v}
            if not baseline['kept']:
                del baseline['kept']
        _put(db, source, 'baseline', baseline)
        _put(db, source, 'last_send', report)
        # A record, not an undoable receipt: remote changes cannot be taken back from here.
        audit(db, 'sync:' + source, 'send', None, dict(plan=report['plan'], counts=report['counts']))

from . import part_lists  # noqa: E402,F401 — registers the part-list pull's Undo (#471)
from . import set_fields  # noqa: E402,F401 — registers the set-fields pull's Undo (#690)
from . import brickowl_lots  # noqa: E402,F401 — registers the Brick Owl lots pull's Undo (#522)
