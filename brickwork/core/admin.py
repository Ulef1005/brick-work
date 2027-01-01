"""New-store admin queries and atomic, app-audited mutations. No legacy adapters."""
from .transaction import transaction
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import uuid

from .connect import connect
from ..store4.audit import OPERATION_KEY, value_text
from ..store4.connect import SCHEMA_VERSION, now as store4_now
from .pipeline import LIVE_STATES, Pipeline, TYPES, setting, validate_priority
from .sources.base import now, redact

VALUES = {'owners': ('flag', 'owner'), 'statuses': ('flag', 'status'),
          'tags': ('flag', 'tag'), 'storages': ('storage', None),
          'purchase-places': ('place', None)}


@contextmanager
def database(path, *, read_only=False, require_catalogue=True):
    # An absent production store is a setup error, never a silently empty collection.
    if not Path(path).is_file():
        raise ValueError('Brick Work database is not available')
    db = connect(path, read_only=read_only, require_catalogue=require_catalogue)
    try:
        yield db
    finally:
        db.close()


def origin():
    """(via, actor) for an event written now: the request's audit origin, else the app."""
    from .sources.base import AUDIT_ORIGIN, AUDIT_ACTOR, AUDIT_EXPLICIT
    via = AUDIT_ORIGIN.get() if AUDIT_EXPLICIT.get() else 'app'
    return via, AUDIT_ACTOR.get() if via == 'api' else None


# OPERATION_KEY lives in store4.audit (imported above), where the event writers read it.
def begin_operation(key=None):
    """Start a new operation in this context (a web request, a CLI command, a worker pass) and return its key.

    Every event written after this call shares the key (`event.operation_key`, design 5.2). Call it once at the entry point;
    `end_operation()` clears it. Code with no operation (a test, a script) writes events with a NULL key."""
    key = key or uuid.uuid4().hex
    OPERATION_KEY.set(key)
    return key


def end_operation():
    OPERATION_KEY.set(None)


@contextmanager
def operation(key=None):
    """`begin_operation` for the length of a block; the previous key is restored on exit."""
    token = OPERATION_KEY.set(key or uuid.uuid4().hex)
    try:
        yield OPERATION_KEY.get()
    finally:
        OPERATION_KEY.reset(token)


def split_entity(entity):
    """The 3.3-style entity string as the 4.0 pair: split at the first colon (`copy:<id>` -> ('copy', '<id>')); no colon, or
    nothing after it, gives an entity_id of None."""
    kind, _, ident = str(entity).partition(':')
    return kind, ident or None


def audit(db, entity, field, old=None, new=None, *, via=None, actor=None):
    """Write one event on the 4.0 `event` table. The signature is the 3.3 one; `entity` is split into `entity_kind` and
    `entity_id` (`split_entity`), `operation_key` is the current operation's. `old`/`new` are stored by `store4.audit.value_text`, the one rule every event writer
    uses (None as NULL, strings as they are, dicts and lists as sorted JSON)."""
    from .sources.base import AUDIT_ORIGIN, AUDIT_ACTOR, AUDIT_EXPLICIT
    if via is None:
        via = AUDIT_ORIGIN.get() if AUDIT_EXPLICIT.get() else 'app'
        actor = AUDIT_ACTOR.get() if actor is None else actor
    if via not in ('app', 'cli', 'api', 'import', 'migration'):
        raise ValueError('invalid audit origin')
    actor = actor if via == 'api' else None
    kind, ident = split_entity(entity)
    db.execute('INSERT INTO event(at,via,actor,entity_kind,entity_id,field,old_value,new_value,operation_key) VALUES(?,?,?,?,?,?,?,?,?)',
               (store4_now(), via, actor, kind, ident, field,
                None if old is None else redact(value_text(old)), None if new is None else redact(value_text(new)),
                OPERATION_KEY.get()))


def audit_returning_id(db, entity, field, old=None, new=None, *, via=None, actor=None):
    """`audit`, returning the new event's id: the single place for "write an event and name it", use it rather than reading `last_insert_rowid()`."""
    audit(db, entity, field, old, new, via=via, actor=actor)
    return db.execute('SELECT last_insert_rowid()').fetchone()[0]


# ---------- identity admin (M.8i part 2): the list and the decisions are in `core/identity_admin.py` ----------

def unresolved(db, root=None):
    from . import identity_admin
    return identity_admin.unresolved(db, root)


def count_unresolved(db):
    from . import identity_admin
    return identity_admin.count_unresolved(db)


# ---------- values (Tools & Admin → Values; M.8i) ----------
#
# Owners, statuses and tags are `flag` rows of that kind; storage locations are `storage`; purchase places are `place`. A flag or place
# change is one `collection` receipt (generic Undo); a location goes through the ledger (its guards and history).

REFERENCES = {
    'flag': (('copy_flag', 'flag_id'), ('stock_flag', 'flag_id'), ('wish_flag', 'flag_id')),
    'place': (('copy', 'place_id'), ('stock', 'place_id'), ('lot', 'place_id')),
    'storage': (('copy', 'storage_id'), ('stock', 'storage_id'), ('lot', 'storage_id'), ('identification_action', 'storage_id')),
}
SYSTEM_VALUE = 'Brick Work uses this value itself · it cannot be renamed or archived'


def value_rows(db, group):
    if group not in VALUES:
        raise ValueError('Unknown value group')
    table, kind = VALUES[group]
    where = ' WHERE archived_at IS NULL' + (' AND kind=?' if kind else '')
    rows = db.execute(f'SELECT * FROM main.{table}' + where + ' ORDER BY name COLLATE NOCASE,id', (kind,) if kind else ())
    # Aggregate once per reference table, never once per value row.
    counts = [(t, column, dict(db.execute(f'SELECT {column},count(*) FROM main.{t} WHERE {column} IS NOT NULL GROUP BY {column}')))
              for t, column in REFERENCES[table]]
    return [dict(row, count=sum(found.get(row['id'], 0) for _, _, found in counts),
                 references=[(t, c, found.get(row['id'], 0)) for t, c, found in counts])
            for row in rows]


def _value_name(name):
    """The stripped name of a value, or the refusal; single place, use it rather than writing a copy."""
    if not name or not name.strip() or len(name.strip()) > 120:
        raise ValueError('Enter a name of up to 120 characters')
    return name.strip()


def _storage_value_write(db, action, identifier, name, confirmed):
    """A storage location goes through the ledger (it strips the name itself); single place, use it rather than writing a copy."""
    from . import ledger
    if action == 'delete':
        if not confirmed:
            raise ValueError('Confirm deletion and its reference count')
        return ledger.storage_archive(db, identifier)
    return ledger.storage_save(db, identifier if action == 'rename' else None, name)[1]


def value_write(db, group, action, identifier=None, name=None, confirmed=False):
    """Add, rename or archive a value; returns the event id of the change (Undo takes it back)."""
    # new branches go into the helpers, not into this body
    if group not in VALUES or action not in ('add', 'rename', 'delete'):
        raise ValueError('Unknown value action')
    table, kind = VALUES[group]
    stripped = None if action == 'delete' else _value_name(name)
    if table == 'storage':
        return _storage_value_write(db, action, identifier, name, confirmed)
    with transaction(db):
        from .collection import receipt, snapshot
        before = snapshot(db, table, [identifier]) if action != 'add' else []
        if action != 'add' and (not before or before[0]['archived_at'] or (kind and before[0]['kind'] != kind)):
            raise ValueError('Value is no longer available')
        if before and table == 'flag' and before[0]['system']:
            raise ValueError(SYSTEM_VALUE)
        if action == 'add':
            identifier = uuid.uuid4().hex
            if table == 'flag':
                db.execute('INSERT INTO main.flag(id,name,kind,shown_on_grid,created_at) VALUES(?,?,?,1,?)', (identifier, stripped, kind, store4_now()))
            else:
                db.execute('INSERT INTO main.place(id,name,created_at) VALUES(?,?,?)', (identifier, stripped, store4_now()))
        elif action == 'rename':
            db.execute(f'UPDATE main.{table} SET name=? WHERE id=?', (stripped, identifier))
        else:
            if not confirmed:
                raise ValueError('Confirm deletion and its reference count')
            db.execute(f'UPDATE main.{table} SET archived_at=? WHERE id=?', (store4_now(), identifier))
        return receipt(db, [(table, before, snapshot(db, table, [identifier]))], 'archive' if action == 'delete' else 'save')


# ---------- settings (Tools & Admin → Settings; M.8i) ----------
#
# The preferences live in `setting` (design 5.2), the freshness rules in `source_freshness`. The Settings page edits the retail country, the
# source order of the three source steps and the freshness rules; the price preferences are `price_settings`' (CLI, API), the display currency
# and the exchange rates `currency`'s. A save writes one `settings:save` event with the stored values before and after (only what changed),
# which Undo puts back; a setting that was never stored comes back absent.

FRESHNESS = {'prices': 30, 'metadata': 365, 'pictures': None}           # 3.3's defaults (release/0.5 schema), for every source below
FRESHNESS_SOURCES = ('bricklink', 'rebrickable', 'brickset', 'brickognize', 'manual')
SOURCE_STEPS = ('pictures', 'metadata', 'market_price')                  # the steps whose sources are an order (the others use the catalogue)
COUNTRIES = ('DE', 'US', 'UK', 'CA')


def seed_freshness(db):
    """The freshness rules a new collection starts with (3.3's: prices 30 days, metadata 365, pictures never). Only into an empty table."""
    with transaction(db):
        if db.execute('SELECT 1 FROM main.source_freshness LIMIT 1').fetchone():
            return 0
        known = {r[0] for r in db.execute('SELECT id FROM main.source')}
        rows = [(s, kind, days) for s in FRESHNESS_SOURCES if s in known for kind, days in FRESHNESS.items()]
        db.executemany('INSERT INTO main.source_freshness(source,kind,max_age_days) VALUES(?,?,?)', rows)
        return len(rows)


SYSTEM_FLAGS = ('Set is checked', 'Box present', 'Instructions present')     # the statuses the app itself reads (checker, workbench)


def seed_new(db):
    """What a fresh collection starts with (user journey § 1): the freshness rules, the three system status flags and the `database/setup`
    event, in one transaction. Only on a fresh file (no freshness rules yet); returns whether it seeded. A flag of that name already live
    (from an import) is kept as it is."""
    with transaction(db):
        if not seed_freshness(db):
            return False
        for name in SYSTEM_FLAGS:
            if db.execute("SELECT 1 FROM main.flag WHERE archived_at IS NULL AND kind='status' AND name=?", (name,)).fetchone():
                continue
            flag = dict(id=uuid.uuid4().hex, name=name, kind='status', shown_on_grid=1, system=1, created_at=store4_now())
            db.execute('INSERT INTO main.flag(id,name,kind,shown_on_grid,system,created_at) VALUES(:id,:name,:kind,:shown_on_grid,:system,:created_at)', flag)
            audit(db, 'flag:' + flag['id'], 'record', None, flag, via='cli')
        audit(db, 'database', 'setup', new=SCHEMA_VERSION, via='cli')
        return True


def ensure_collection(path):
    """The collection file at `path`, created and seeded when missing (an existing one keeps its own). It opens without a catalogue: onboarding
    builds the catalogue next (design 6.1) and `brickwork setup` says where it goes."""
    from contextlib import closing
    from pathlib import Path
    from .connect import connect
    from . import take_in
    from ..store4 import use_lock
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    use_lock.hold(path)                 # again: a new folder had no place for the lock file before
    with closing(connect(path, require_catalogue=False)) as db:
        seeded = seed_new(db)
    take_in.make_folders(path)
    return seeded


def effective_priority(raw):
    """The source order per step as the pipeline uses it: the stored `source_priority` where it names the step, else design 6.8's default.
    Each picture kind (the stored ones and the default's) shows the order `pictures.order_from` gives the jobs, so a kind with no stored list
    shows the fallback it gets (`*`, else the default); an unknown source is kept."""
    from .pipeline import DEFAULT_PRIORITY
    from .pictures import order_from
    try:
        stored = json.loads(raw) if raw else {}
    except ValueError:
        stored = {}
    stored = stored if isinstance(stored, dict) else {}
    result = {step: stored.get(step) or DEFAULT_PRIORITY[step] for step in SOURCE_STEPS}
    table = stored.get('pictures')
    kinds = list(dict.fromkeys([*(table if isinstance(table, dict) else {}), *DEFAULT_PRIORITY['pictures']]))
    result['pictures'] = {kind: order_from(table, kind, known_only=False) for kind in kinds}
    return result


def settings(db):
    from .price_settings import DEFAULTS, MAX_STORED
    values = dict(db.execute('SELECT key,value FROM main.setting WHERE length(value)<=? OR key NOT IN (SELECT value FROM json_each(?))',
                             (MAX_STORED, json.dumps(sorted(DEFAULTS)))))   # a price preference over 64 characters counts as unset (#1224)
    from . import part_groups, try_one
    from .sync import lost_parts, lost_parts_send
    from .price_settings import read
    from .candidate_sets import common_max
    from .language import SETTING_KEY as LANGUAGE_KEY, stored_setting
    return dict(**read(db), language=stored_setting(values.get(LANGUAGE_KEY)), official_download_limit_mb=int(values.get('official_download_limit_mb') or 500), labels_address=values.get('labels_address') or '', part_list_grouping=values.get('part_list_grouping') or 'grouped', rebrickable_lost_parts_rule=lost_parts.rule(db), rebrickable_lost_parts_send=lost_parts_send.enabled(db), rebrickable_lost_parts_send_rule=lost_parts_send.send_rule(db), try_one_tonight=try_one.enabled(db), part_group_overrides=part_groups.parse_overrides(values.get('part_group_overrides')), retail_country=values.get('retail_country') or 'DE', candidate_sets_common_max=common_max(db),
                priority=effective_priority(values.get('source_priority')),
                import_order={k.removeprefix('import_order:'): json.loads(v) for k, v in sorted(values.items())
                              if k.startswith('import_order:') and v},
                display_currency=values.get('display_currency') or values.get('bricklink_currency') or 'EUR',
                freshness=[dict(r) for r in db.execute('SELECT * FROM main.source_freshness ORDER BY source,kind')])


def patch_settings(db, data):
    """PATCH /settings (#47): any subset of the whitelisted settings, in one transaction.

    freshness: [{source, kind, max_age_days}] (as GET /settings returns it); import_order:
    {item kind: [the six steps]}; repair: {shipping, fees, min_order, use_loose_stock}; prefer_bricklink_inventory: true or false (new
    copies take BrickLink's part list, design 4.4); candidate_sets_common_max: a whole number of 25 or more (Lot Detective ignores lines held by more
    sets than this, #200; default 300).
    """
    # New branches go into its helpers (_check_patch_values, _freshness_rules, _patch_common_max, _patch_import_order), not back into this body.
    from . import errors, price_settings
    allowed = {'labels_address', 'retail_country', 'bricklink_region', 'bricklink_currency', 'incomplete_discount_pct',
               'source_priority', 'import_order', 'freshness', 'repair', 'display_currency', 'prefer_bricklink_inventory', 'candidate_sets_common_max', 'part_list_grouping', 'part_group_overrides', 'rebrickable_lost_parts_rule',
               'rebrickable_lost_parts_send', 'rebrickable_lost_parts_send_rule', 'try_one_tonight', 'language'}
    if not isinstance(data, dict) or not data:
        raise errors.ValidationFailed('Send at least one setting')
    if set(data) - allowed:
        raise errors.UnsupportedSetting('Unsupported setting: ' + ', '.join(sorted(set(data) - allowed)))
    price = _check_patch_values(data)
    with transaction(db):
        if price:
            price_settings.save(db, price)
        if {'retail_country', 'source_priority', 'freshness', 'part_list_grouping', 'part_group_overrides', 'rebrickable_lost_parts_rule',
                                                                                                  'rebrickable_lost_parts_send', 'rebrickable_lost_parts_send_rule', 'try_one_tonight', 'language'} & set(data):
            current = settings(db)
            rules = _freshness_rules(data, current)
            try:
                if 'source_priority' in data:
                    validate_priority(data['source_priority'])      # an explicit null is refused, not read as "not sent"
                save_settings(db, data.get('retail_country', current['retail_country']),
                              data['source_priority'] if 'source_priority' in data else None, rules, part_list_grouping=data.get('part_list_grouping'),
                              part_group_overrides=(data['part_group_overrides'] or {}) if 'part_group_overrides' in data else None,
                              rebrickable_lost_parts_rule=data.get('rebrickable_lost_parts_rule'),
                              rebrickable_lost_parts_send=data.get('rebrickable_lost_parts_send'),
                              rebrickable_lost_parts_send_rule=data.get('rebrickable_lost_parts_send_rule'),
                              try_one_tonight=data.get('try_one_tonight'), language=data.get('language'))
            except ValueError as exc:
                raise errors.ValidationFailed(str(exc)) from None
        if 'labels_address' in data:
            from .labels import save_address
            try:
                save_address(db, data['labels_address'])
            except ValueError as exc:
                raise errors.ValidationFailed(str(exc)) from None
        if 'display_currency' in data:
            from .currency import set_display
            set_display(db, data['display_currency'])
        if 'prefer_bricklink_inventory' in data:
            if type(data['prefer_bricklink_inventory']) is not bool:
                raise errors.ValidationFailed('prefer_bricklink_inventory is true or false')
            from ..store4 import copies
            via, actor = origin()
            copies.set_prefer_bricklink_in(db, data['prefer_bricklink_inventory'], via=via, actor=actor)
        if 'candidate_sets_common_max' in data:
            _patch_common_max(db, data['candidate_sets_common_max'])
        if 'import_order' in data:
            _patch_import_order(db, data['import_order'])
        return settings(db)


def _check_patch_values(data):
    """The checks of a PATCH /settings body that run before its transaction, in order; returns the price fields to save (single place, use it rather than writing a copy)."""
    from . import errors
    if 'part_list_grouping' in data:
        from .part_groups import MODES
        if data['part_list_grouping'] not in MODES:
            raise errors.ValidationFailed('Choose grouped, bricklink or none for part_list_grouping')
    if 'language' in data:
        from .language import valid_setting
        try:
            valid_setting(data['language'])
        except ValueError as exc:
            raise errors.ValidationFailed(str(exc)) from None
    if 'rebrickable_lost_parts_rule' in data:
        from .sync.lost_parts import RULE_VALUES, valid_rule
        try:
            valid_rule(data['rebrickable_lost_parts_rule'])
        except ValueError:
            raise errors.ValidationFailed('Choose ' + ', '.join(RULE_VALUES) + ' for rebrickable_lost_parts_rule') from None
    if 'rebrickable_lost_parts_send' in data and type(data['rebrickable_lost_parts_send']) is not bool:
        raise errors.ValidationFailed('rebrickable_lost_parts_send is true or false')
    if 'rebrickable_lost_parts_send_rule' in data:
        from .sync.lost_parts_send import RULE_VALUES as SEND_RULES, valid_rule as valid_send_rule
        try:
            valid_send_rule(data['rebrickable_lost_parts_send_rule'])
        except ValueError:
            raise errors.ValidationFailed('Choose ' + ', '.join(SEND_RULES) + ' for rebrickable_lost_parts_send_rule') from None
    if 'try_one_tonight' in data and type(data['try_one_tonight']) is not bool:
        raise errors.ValidationFailed('try_one_tonight is true or false')
    if 'part_group_overrides' in data:
        from .part_groups import valid_overrides
        try:
            valid_overrides(data['part_group_overrides'])
        except ValueError as exc:
            raise errors.ValidationFailed(str(exc)) from None
    price = {k: data[k] for k in ('bricklink_region', 'bricklink_currency', 'incomplete_discount_pct') if k in data}
    if 'repair' in data:
        repair = data['repair']
        if not isinstance(repair, dict) or set(repair) - {'shipping', 'fees', 'min_order', 'use_loose_stock'}:
            raise errors.ValidationFailed('repair takes shipping, fees, min_order and use_loose_stock')
        price.update({'repair_' + k: v for k, v in repair.items()})
    return price


def _freshness_rules(data, current):
    """The freshness rules `save_settings` gets for a PATCH: the stored ones, or the body's `freshness` once its shape and days check out (single place, use it rather than writing a copy)."""
    from . import errors
    rules = [(r['source'], r['kind'], '' if r['max_age_days'] is None else r['max_age_days']) for r in current['freshness']]
    if 'freshness' in data:
        if not isinstance(data['freshness'], list) or any(not isinstance(r, dict) or set(r) - {'source', 'kind', 'max_age_days'}
                                                          for r in data['freshness']):
            raise errors.ValidationFailed('freshness is a list of {source, kind, max_age_days}')
        rules = []
        for r in data['freshness']:
            days = r.get('max_age_days')
            if days is not None and (type(days) is not int or days < 0):
                raise errors.ValidationFailed('Freshness days must be a whole number of zero or more')
            rules.append((r.get('source'), r.get('kind'), '' if days is None else days))
    return rules


def _patch_common_max(db, value):
    """Save Lot Detective's `candidate_sets_common_max` with its audit when it changed (single place, use it rather than writing a copy)."""
    from . import errors
    from .candidate_sets import SETTING_KEY, common_max, valid_common_max
    try:
        value = valid_common_max(value)
    except ValueError as exc:
        raise errors.ValidationFailed(str(exc)) from None
    before = common_max(db)
    if value != before:
        db.execute('INSERT OR REPLACE INTO main.setting(key,value) VALUES(?,?)', (SETTING_KEY, str(value)))
        audit(db, 'settings', 'candidate_sets', {SETTING_KEY: before}, {SETTING_KEY: value})


def _patch_import_order(db, orders):
    """Check and save the import order per item kind, with its audit (single place, use it rather than writing a copy)."""
    from . import errors
    from .pipeline import STEPS
    if not isinstance(orders, dict) or not orders:
        raise errors.ValidationFailed('import_order is {item kind: [steps]}')
    for kind, order in orders.items():
        if kind not in TYPES or not isinstance(order, list) or len(order) != len(STEPS) or set(order) != set(STEPS):
            raise errors.ValidationFailed('Each import order lists all six steps once')
    before = {k: json.loads(v) for k, v in db.execute("SELECT key,value FROM main.setting WHERE key LIKE 'import_order:%'")}
    db.executemany('INSERT OR REPLACE INTO main.setting(key,value) VALUES(?,?)',
                   [('import_order:' + k, json.dumps(v)) for k, v in sorted(orders.items())])
    audit(db, 'settings', 'import_order', before, {'import_order:' + k: v for k, v in orders.items()})


def _stored_pair(db, keys):
    return {k: setting(db, k) for k in keys}


def _stored_freshness(db, which=None):
    rows = db.execute('SELECT source,kind,max_age_days FROM main.source_freshness').fetchall()
    return {f'{r[0]}/{r[1]}': r[2] for r in rows if which is None or f'{r[0]}/{r[1]}' in which}


def save_settings(db, country, priority, freshness, part_list_grouping=None, part_group_overrides=None, official_download_limit_mb=None,
                  rebrickable_lost_parts_rule=None, rebrickable_lost_parts_send=None, rebrickable_lost_parts_send_rule=None,
                  try_one_tonight=None, language=None):
    """Save the retail country, the source order, the freshness rules, the part grouping and the category moves (`part_group_overrides`:
    `{category: group}`; `{}` clears them, None leaves them) from the Settings page; returns the event id (None when nothing
    differs from what is stored). `rebrickable_lost_parts_rule` is the sync's Lost Parts rule and `language` the language setting (None
    leaves either). Refused whole on a value that does not fit. `priority` None leaves the stored source order alone."""
    # New checks go into _check_settings and the write into _apply_settings, not back into this body.
    from .part_groups import OVERRIDES_KEY, encode_overrides, parse_overrides
    from .language import SETTING_DEFAULT, SETTING_KEY as LANGUAGE_KEY
    from .sync import lost_parts, lost_parts_send
    from . import try_one
    official_download_limit_mb, moves, rules = _check_settings(db, country, priority, freshness, part_list_grouping, part_group_overrides, official_download_limit_mb,
                                                               rebrickable_lost_parts_rule, rebrickable_lost_parts_send, rebrickable_lost_parts_send_rule,
                                                               try_one_tonight, language)
    with transaction(db):
        stored = _stored_pair(db, ('retail_country', 'source_priority', 'part_list_grouping', OVERRIDES_KEY, 'official_download_limit_mb', lost_parts.KEY, lost_parts_send.KEY, lost_parts_send.RULE_KEY, try_one.KEY, LANGUAGE_KEY))
        wanted = {'retail_country': country}
        # A value equal to what the screen would show for a setting never stored is not a change.
        shown = {'retail_country': stored['retail_country'] or 'DE'}
        if priority is not None:                              # None leaves the stored order as it is (the screen's display is not a value to save)
            wanted['source_priority'] = json.dumps(priority, sort_keys=True)
            shown['source_priority'] = json.dumps(effective_priority(stored['source_priority']), sort_keys=True)
        if official_download_limit_mb is not None:
            wanted['official_download_limit_mb'] = official_download_limit_mb
            shown['official_download_limit_mb'] = stored['official_download_limit_mb'] or '500'
        if part_list_grouping is not None:
            wanted['part_list_grouping'] = part_list_grouping
            shown['part_list_grouping'] = stored['part_list_grouping'] or 'grouped'
        if language is not None:
            wanted[LANGUAGE_KEY] = language
            shown[LANGUAGE_KEY] = SETTING_DEFAULT if stored[LANGUAGE_KEY] is None else stored[LANGUAGE_KEY]    # an unknown value is replaced
        if rebrickable_lost_parts_rule is not None:
            wanted[lost_parts.KEY] = rebrickable_lost_parts_rule
            shown[lost_parts.KEY] = stored[lost_parts.KEY] if stored[lost_parts.KEY] in lost_parts.RULE_VALUES else lost_parts.DEFAULT_RULE
        if rebrickable_lost_parts_send is not None:
            wanted[lost_parts_send.KEY] = 'on' if rebrickable_lost_parts_send else 'off'
            shown[lost_parts_send.KEY] = 'on' if lost_parts_send.enabled(db) else 'off'
        if rebrickable_lost_parts_send_rule is not None:
            wanted[lost_parts_send.RULE_KEY] = rebrickable_lost_parts_send_rule
            shown[lost_parts_send.RULE_KEY] = lost_parts_send.send_rule(db)
        if try_one_tonight is not None:
            wanted[try_one.KEY] = 'on' if try_one_tonight else 'off'
            shown[try_one.KEY] = 'on' if try_one.enabled(db) else 'off'
        if part_group_overrides is not None:
            wanted[OVERRIDES_KEY] = moves                    # None: no moves, so the setting is absent
            shown[OVERRIDES_KEY] = encode_overrides(parse_overrides(stored[OVERRIDES_KEY]))
        changed = {k: v for k, v in wanted.items() if v != shown[k]}
        current = _stored_freshness(db)
        unknown = set(rules) - set(current)
        if unknown:
            raise ValueError('Unknown freshness rule')
        moved = {k: v for k, v in rules.items() if current[k] != v}
        if not changed and not moved:
            return None
        old = {'setting': {k: stored[k] for k in changed}, 'freshness': {k: current[k] for k in moved}}
        new = {'setting': changed, 'freshness': moved}
        _apply_settings(db, changed, moved)
        return audit_returning_id(db, 'settings', 'save', old, new)


def _apply_settings(db, setting, freshness):
    """Write a `{setting: value}` (None deletes) and a `{source/kind: days}` pair, for a save and for its undo (single place, use it rather than writing a copy)."""
    for key, value in setting.items():
        if value is None:
            db.execute('DELETE FROM main.setting WHERE key=?', (key,))
        else:
            db.execute('INSERT OR REPLACE INTO main.setting(key,value) VALUES(?,?)', (key, value))
    for key, days in freshness.items():
        source, kind = key.split('/')
        db.execute('UPDATE main.source_freshness SET max_age_days=? WHERE source=? AND kind=?', (days, source, kind))


def _check_settings(db, country, priority, freshness, part_list_grouping, part_group_overrides, official_download_limit_mb,
                    rebrickable_lost_parts_rule, rebrickable_lost_parts_send, rebrickable_lost_parts_send_rule, try_one_tonight, language):
    """The checks of `save_settings` before its transaction, in order; returns the normalised download limit, the encoded category moves and the freshness rules by key (single place, use it rather than writing a copy)."""
    from .part_groups import MODES, encode_overrides
    from .sync import lost_parts, lost_parts_send
    if official_download_limit_mb is not None:
        if not str(official_download_limit_mb).isdecimal() or not 1 <= int(official_download_limit_mb) <= 5000:
            raise ValueError('Choose an Official download limit from 1 to 5000 MB')
        official_download_limit_mb = str(int(official_download_limit_mb))
    if part_list_grouping is not None and part_list_grouping not in MODES:
        raise ValueError('Choose grouped, bricklink or none for part_list_grouping')
    if language is not None:
        from .language import valid_setting
        valid_setting(language)
    if rebrickable_lost_parts_rule is not None:
        lost_parts.valid_rule(rebrickable_lost_parts_rule)
    if rebrickable_lost_parts_send_rule is not None:
        lost_parts_send.valid_rule(rebrickable_lost_parts_send_rule)
    if rebrickable_lost_parts_send is not None and type(rebrickable_lost_parts_send) is not bool:
        raise ValueError('rebrickable_lost_parts_send is true or false')
    if try_one_tonight is not None and type(try_one_tonight) is not bool:
        raise ValueError('try_one_tonight is true or false')
    moves = None if part_group_overrides is None else encode_overrides(part_group_overrides)     # ValueError on a move that does not fit
    if country not in COUNTRIES:
        raise ValueError('Choose a supported retail country')
    if priority is not None:
        validate_priority(priority)
        from .pipeline import DEFAULT_PRIORITY
        known = {r[0] for r in db.execute('SELECT id FROM main.source')}
        known |= {n.split(':')[0] for kinds in DEFAULT_PRIORITY.values() for names in kinds.values() for n in names}     # code-owned: echoing a default never fails
        for sources in (s for kinds in priority.values() for s in kinds.values()):
            for name in sources:
                if name.split(':')[0] not in known:
                    raise ValueError('Unknown source ' + name)
    rules = {}
    for source, kind, days in freshness:
        days = None if days == '' or days is None else int(days)
        if days is not None and days < 0:
            raise ValueError('Freshness days must be zero or more')
        rules[f'{source}/{kind}'] = days
    return official_download_limit_mb, moves, rules


def _undo_settings(db, event, via, actor):
    old, new = json.loads(event['old_value']), json.loads(event['new_value'])
    if _stored_pair(db, new['setting']) != new['setting'] or _stored_freshness(db, new['freshness']) != new['freshness']:
        raise ValueError('Item changed · undo the later save first')
    _apply_settings(db, old['setting'], old['freshness'])
    return undoing.mark_undone(db, event, 'settings', via=via, actor=actor)


def stale_prices(db):
    """The held or wanted (item, colour, condition) whose market price is not fresh from some enabled source of its kind's order.

    One row per line the collection holds (a set copy, loose stock, a wish) with `item_id`, `color_id`, `condition` (words; None for
    "any"), `name` and, for display, the BrickLink `item_type` letter and `item_no`. Fresh means a successful, unvoided sold or stock
    observation younger than the source's `prices` freshness rule (7 days when there is none)."""
    from . import collection_prices, items
    rows = db.execute('''SELECT i.id AS item_id, i.name, i.kind, w.color_id, w.condition FROM main.item i JOIN
        (SELECT item_id, NULL color_id, condition FROM main.copy WHERE archived_at IS NULL
         UNION SELECT item_id, color_id, condition FROM main.stock WHERE archived_at IS NULL AND kind!='minifigure'
         UNION SELECT item_id, color_id, CASE condition WHEN 'any' THEN NULL ELSE condition END FROM main.wish WHERE archived_at IS NULL) w
        ON w.item_id=i.id WHERE i.merged_into IS NULL AND i.id NOT IN (SELECT item_id FROM main.custom_item)
        AND ''' + items.identified_sql('i') + ''' ORDER BY i.id, w.color_id, w.condition''').fetchall()
    priority = collection_prices.priority(db)
    rules = {(r['source'], r['kind']): r['max_age_days'] for r in db.execute('SELECT source, kind, max_age_days FROM main.source_freshness')}
    enabled = dict(db.execute('SELECT id, enabled FROM main.source'))
    observed = {}
    for r in db.execute("""SELECT item_id, color_id, condition, source, max(observed_at) AS observed FROM main.price_observation
                           WHERE guide IN ('sold','stock') AND error IS NULL AND voided_at IS NULL GROUP BY 1, 2, 3, 4"""):
        observed[r['item_id'], r['color_id'], r['condition'], r['source']] = r['observed']
        key = (r['item_id'], r['color_id'], None, r['source'])                   # a quote with no condition answers "any"
        observed[key] = max(observed.get(key) or '', r['observed'] or '')
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in rows})
    moment, result = now(), []
    for row in rows:
        stale = False
        for source in (s.split(':')[0] for s in priority.get(row['kind'], priority.get('*', ['bricklink']))):
            if source in enabled and not enabled[source]:
                continue
            days = rules.get((source, 'prices'), rules.get((source, 'price'), 7))
            if days is None:
                continue
            stamp_found = observed.get((row['item_id'], row['color_id'], row['condition'], source))
            try:
                seen = datetime.fromisoformat(stamp_found.replace('Z', '+00:00')) if stamp_found else None
                if seen is not None and seen.tzinfo is None:
                    seen = seen.replace(tzinfo=timezone.utc)
                fresh = seen is not None and (moment - seen).total_seconds() < days * 86400
            except ValueError:
                fresh = False
            stale |= not fresh
        if stale:
            label = labels.get((row['item_id'], row['color_id']))
            result.append(dict(item_id=row['item_id'], color_id=row['color_id'], condition=row['condition'], name=row['name'],
                               item_type=items.type_of_kind(row['kind']), item_no=(label.number if label else None) or ''))
    return result


def live_import_job(db, item_id):
    """The id of an item's pipeline job that has not finished (queued, running or waiting for a budget), ignoring model-only (`omr`, `convert`) jobs, else None."""
    row = db.execute(
        f"SELECT j.id FROM main.job j WHERE j.kind='item' AND j.item_id=? AND j.state IN {LIVE_STATES}"
        " AND NOT (EXISTS (SELECT 1 FROM main.job_step s WHERE s.job_id=j.id)"
        " AND NOT EXISTS (SELECT 1 FROM main.job_step s WHERE s.job_id=j.id AND s.name NOT IN ('omr', 'convert')))"
        " ORDER BY j.id LIMIT 1",
        (item_id,),
    ).fetchone()
    return row[0] if row else None


def queue_refresh(db, rows, steps=('market_price',)):
    """Queue `steps` for each item of `rows` (dicts with `item_id`) that has no unfinished pipeline job; returns the job ids. A bulk action:
    the jobs are one batch (#127), shown as one row in Jobs, cancelled together, and overtaken by interactive work. Custom sets are left out."""
    from .custom_items import without
    from .pipeline import new_batch
    pipeline = Pipeline(db)
    batch = new_batch('prices' if tuple(steps) == ('market_price',) else '-'.join(steps).replace('_', '-'))
    with transaction(db):
        jobs = []
        for item_id in without(db, sorted({r['item_id'] for r in rows})):
            if live_import_job(db, item_id) is not None:
                continue
            jobs.append(pipeline.queue_steps(item_id, steps, via='app', batch=batch))
        return jobs


def queue_missing_booklets(db):
    """Queue the identity step for booklets without a PDF. A PDF belongs to a set, and a booklet shares the files of the set with its number
    (`collection.instruction_files`). The identity step is local in 4.0 and the pipeline has no instruction-PDF step, so this checks the item's
    number only; it never downloads a PDF. Returns (queued job ids, skipped items: the ones with no number)."""
    rows = db.execute("""SELECT i.id, i.born_key FROM main.item i WHERE i.kind='instructions' AND i.merged_into IS NULL AND NOT EXISTS(
        SELECT 1 FROM main.instruction_file f JOIN main.item s ON s.id=f.item_id
        WHERE f.archived_at IS NULL AND (s.id=i.id OR (s.born_key=i.born_key AND i.born_key IS NOT NULL))) ORDER BY i.id""").fetchall()
    ok = [{'item_id': r['id']} for r in rows if r['born_key'] is not None]
    skipped = [str(r['id']) for r in rows if r['born_key'] is None]
    return queue_refresh(db, ok, steps=('identity',)), skipped


def count_jobs(db, *, batches=True):
    from .pipeline import BATCH_SQL
    return db.execute("SELECT count(*) FROM main.job" + ('' if batches else f' WHERE {BATCH_SQL} IS NULL')).fetchone()[0]


FETCH_HEADINGS = {'instruction_thumbnail': 'Instruction preview', 'instruction_download': 'Download instructions', 'instruction_scan': 'Scan the instruction folder', 'rebrickable_set': 'Rebrickable set', 'bricklink_subsets': 'BrickLink part list', 'reconcile': 'Reconcile with the catalogue'}


def jobs(db, limit=300, *, batches=True):
    """The newest jobs, newest first, each with its steps and a heading (the Jobs list): pipeline jobs and the two fetch kinds.
    `count_jobs` says how many there are in all. With `batches=False` the jobs of a bulk action are left out: Jobs shows each batch as
    one row (#127, `pipeline.batches`)."""
    from collections import defaultdict
    from . import items
    from .pipeline import BATCH_SQL
    where = '' if batches else f'WHERE {BATCH_SQL} IS NULL '
    rows = [dict(r) for r in db.execute(f'SELECT * FROM main.job {where}ORDER BY id DESC LIMIT ?', (limit,))]
    steps = defaultdict(list)
    for row in db.execute('SELECT * FROM main.job_step WHERE job_id IN (SELECT value FROM json_each(?)) ORDER BY job_id, position',
                          (json.dumps([r['id'] for r in rows]),)):
        steps[row['job_id']].append(dict(row))
    labels = items.labels(db, {(r['item_id'], None) for r in rows if r['item_id'] is not None})
    for r in rows:
        try:
            number = (json.loads(r['payload'] or '{}') or {}).get('number')
        except (TypeError, ValueError, AttributeError):
            number = None
        number = str(number) if type(number) in (str, int) else None     # anything else is a corrupt payload: no number, never Python syntax
        label = labels.get((r['item_id'], None))
        shown = label.text if label else (f"item {r['item_id']}" if r['item_id'] is not None else None)
        r['steps'] = steps[r['id']]
        r['item_label'] = shown
        r['heading'] = shown if r['kind'] == 'item' else ' '.join(x for x in (FETCH_HEADINGS.get(r['kind'], r['kind']), number or shown) if x)
    return rows


def statistics(db):
    """The collection counted by shown completeness, theme, storage and purchase place (live copies), and spent against retail."""
    from . import completeness
    def grouped(expression, joins=''):
        return [dict(r) for r in db.execute(f'''SELECT coalesce({expression},'Not recorded') label,count(*) count
            FROM main.copy c JOIN main.item i ON i.id=c.item_id {joins} WHERE c.archived_at IS NULL GROUP BY label ORDER BY count DESC,label''')]
    return {'completeness': grouped(f"CASE ({completeness.shown_sql('c')}) WHEN 'sealed' THEN 'Sealed' WHEN 'complete' THEN 'Complete' WHEN 'incomplete' THEN 'Incomplete' ELSE 'Not checked' END"),
            'theme': grouped("""coalesce((SELECT value FROM main.item_property p WHERE p.item_id=c.item_id AND p.key='theme' AND p.source='brickset'
                                           ORDER BY p.fetched_at DESC LIMIT 1), i.theme_name)"""),
            'storage': grouped('s.name', 'LEFT JOIN main.storage s ON s.id=c.storage_id AND s.archived_at IS NULL'),
            'purchase place': grouped('p.name', 'LEFT JOIN main.place p ON p.id=c.place_id'),
            'spent_vs_retail': _spent_vs_retail(db)}


def _spent_vs_retail(db):
    from .retail import spent_vs_retail
    return spent_vs_retail(db)


def check(db):
    """The database check: SQLite's integrity and foreign-key checks of the collection (and of the attached catalogue, which is a file of its
    own), and the rows of every table of the collection."""
    from ..store4.connect import has_catalogue
    result = {'integrity_check': [r[0] for r in db.execute('PRAGMA main.integrity_check')],
              'foreign_key_check': [dict(r) for r in db.execute('PRAGMA main.foreign_key_check')],
              'row_counts': {r[0]: db.execute(f'SELECT count(*) FROM main."{r[0]}"').fetchone()[0]
                             for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")}}
    if has_catalogue(db):
        result['catalogue_integrity_check'] = [r[0] for r in db.execute('PRAGMA catalogue.integrity_check')]
    return result


def check_all(db):
    """`check` plus the cross-file checks of the pair (`store4.crosscheck`): what `brickwork check` and the Database page run. API v2's
    `/database/check` stays `check`, so its response keeps its shape."""
    from ..store4 import crosscheck
    result = check(db)
    result['cross_checks'] = crosscheck.run(db)
    return result


CHECK_KEY = 'maintenance:database_check'
CHECK_FINDINGS_STORED = 200


def check_ok(result):
    return result['integrity_check'] == ['ok'] and not result.get('foreign_key_total', len(result['foreign_key_check'])) and \
        result.get('catalogue_integrity_check', ['ok']) == ['ok'] and all(c['ok'] for c in result.get('cross_checks', ()))


def last_check(db):
    """The stored result of the last explicit database check, or None. Never runs a check."""
    raw = setting(db, CHECK_KEY)
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        return None
    return value if isinstance(value, dict) and 'integrity_check' in value else None


def run_check(db):
    """Run the full check, keep its result with a date (`setting` `maintenance:database_check`), and audit the run (one transaction, not undoable)."""
    result = check_all(db)
    result['foreign_key_total'] = len(result['foreign_key_check'])
    result['foreign_key_check'] = result['foreign_key_check'][:CHECK_FINDINGS_STORED]
    result['checked_at'] = store4_now()
    with transaction(db):
        db.execute('INSERT OR REPLACE INTO main.setting(key,value) VALUES(?,?)', (CHECK_KEY, json.dumps(result)))
        audit(db, 'database', 'check', new='ok' if check_ok(result) else 'needs attention')
    return result


# ---------- instruction files (M.8i) ----------

def instruction_rename(db, identifier, label, *, undoable=False):
    if not label or len(label) > 120:
        raise ValueError('Enter a label of up to 120 characters')
    with transaction(db):
        from .collection import receipt, snapshot
        old = snapshot(db, 'instruction_file', [identifier])
        if not old:
            raise ValueError('Instruction file no longer exists')
        db.execute('UPDATE main.instruction_file SET label=? WHERE id=?', (label, identifier))
        if undoable:
            return receipt(db, [('instruction_file', old, snapshot(db, 'instruction_file', [identifier]))], 'save')
        audit(db, 'instruction_file:' + str(identifier), 'label', old[0]['label'], label)


def instruction_target(db, kind, number):
    """The set a PDF is attached to, from a BrickLink type letter and a number typed in the form. A PDF belongs to a set (the store allows
    no other item); a booklet (type I) shares the files of the set with its number, so it names that set."""
    from . import errors, items
    try:
        kind = items.kind_of_type(kind)
    except errors.ValidationFailed:
        raise ValueError('Choose an existing item') from None
    if kind not in ('set', 'instructions'):
        raise ValueError('A PDF belongs to a set · choose a set or a booklet')
    found = items.find(db, 'set', number, custom=True)
    if not found:
        raise ValueError('Choose an existing set' if kind == 'set' else 'A booklet\'s PDF belongs to the set with its number · add that set first')
    if len(found) > 1 and found[0]['matched_by'] != 'born':
        raise ValueError('Several sets match that number · type the Rebrickable number')
    return found[0]['item_id']


def instruction_upload(db, root, kind, number, label, content, *, undoable=False):
    """Install immutable, content-addressed booklets; roll back a new file on failure. A custom set has one PDF: a new one replaces it."""
    if not content.startswith(b'%PDF-') or len(content) > 20 * 1024 * 1024:
        raise ValueError('Choose a PDF up to 20 MB')
    if not label or len(label) > 120:
        raise ValueError('Enter a label of up to 120 characters')
    from . import custom_items
    target = instruction_target(db, kind, number)
    if custom_items.is_custom(db, target):
        via, actor = origin()
        return custom_items.write_instructions(db, target, content, label=label, via=via, actor=actor)[0]
    return attach_instruction(db, root, target, label, content, undoable=undoable)


def instruction_set_of(db, item_id):
    """The set a PDF is attached to, from an item id (API v2): a set is its own target, a booklet names the set with its number (as
    `instruction_target`); anything else cannot hold a PDF."""
    row = db.execute('SELECT kind, born_key FROM main.item WHERE id=? AND merged_into IS NULL', (item_id,)).fetchone()
    if row is None:
        raise ValueError('Choose an existing item')
    if row['kind'] == 'set':
        return item_id
    if row['kind'] == 'instructions' and row['born_key']:
        return instruction_target(db, 'I', row['born_key'])
    raise ValueError('A PDF belongs to a set · choose a set or a booklet')


def _place(partial, target):
    """Move a finished `partial` to `target` unless that exists; true when this call placed it. A hard link decides that in one step; a file
    system without hard links (some network shares) gets a rename."""
    try:
        os.link(partial, target)
    except FileExistsError:
        return False
    except OSError:
        if target.exists():
            return False
        os.replace(partial, target)
    return True


INSTRUCTION_LIMIT = 20 * 1024 * 1024                             # the default size limit of a stored PDF


def check_instruction_file(head, size, limit=INSTRUCTION_LIMIT):
    """Refuse a file that does not start as a PDF (`head` is its first four bytes) or whose `size` is over `limit` (ValueError)."""
    if head != b'%PDF' or size > limit:
        raise ValueError('Choose a PDF within the download limit')


def store_instruction_file(root, label, content, *, limit=INSTRUCTION_LIMIT):
    """Hash and write a booklet into the content-addressed store: no database, so no write lock is held while a large file is read and copied.

    `content` is bytes (an upload) or a seekable binary file (a download), hashed and copied in chunks, never held in memory.
    The file is written to a `.part` file in the same folder and linked into place, so a partial file never shows under its own name.
    Returns `(relative path, created)`; `created` is true when this call wrote the file.
    """
    from hashlib import sha256
    if isinstance(content, (bytes, bytearray)):
        head, size, digest = content[:4], len(content), sha256(content)
    else:
        content.seek(0)
        head, digest, size = content.read(4), sha256(), 0
        content.seek(0)
        while chunk := content.read(65536):
            size += len(chunk)
            digest.update(chunk)
    check_instruction_file(head, size, limit)
    if not label or len(label) > 120:
        raise ValueError('Enter a label of up to 120 characters')
    relative = Path('data/instructions') / (digest.hexdigest() + '.pdf')
    target = Path(root) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():      # stored before: nothing to write, also on a full disk
        return relative.as_posix(), False
    partial = target.with_name(f'{target.name}.{uuid.uuid4().hex}.part')      # its own name: two writers of one booklet never share it
    created = False
    try:
        with partial.open('wb') as output:
            if isinstance(content, (bytes, bytearray)):
                output.write(content)
            else:
                content.seek(0)
                shutil.copyfileobj(content, output, 65536)
        created = _place(partial, target)
    finally:
        with suppress(OSError):      # a locked part file does not undo a booklet already in place
            partial.unlink(missing_ok=True)
    return relative.as_posix(), created


def sweep_instruction_parts(root):
    """Remove `.part` files older than an hour left in `data/instructions` by a killed write."""
    import stat
    import time
    cutoff = time.time() - 3600
    folder = Path(root) / 'data/instructions'
    try:
        entries = list(folder.glob('*.part'))
    except OSError:
        return 0
    removed = 0
    for path in entries:
        try:
            info = path.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed


def discard_instruction_file(db, root, relative, created):
    """Remove a file this call wrote, unless a row references it (another attach of the same bytes may have recorded it meanwhile).

    Asked and removed under the write lock, so no other write records the file in between. When the database stays locked the file is
    kept: a file without a row does no harm, a row without its file does."""
    if not created:
        return
    with suppress(sqlite3.OperationalError), transaction(db):
        if not db.execute('SELECT 1 FROM main.instruction_file WHERE path=?', (relative,)).fetchone():
            (Path(root) / relative).unlink(missing_ok=True)


def insert_instruction(db, root, item_id, label, relative, created, content):
    """The `instruction_file` row of a stored booklet and its thumbnail job, without an event. Needs a managed transaction: a rollback
    discards a new file. Returns the row id.

    Another upload of the same bytes may have failed since `store_instruction_file` ran and taken the file away: then it is stored again from
    `content`. Under the write lock nothing else removes it, and a file that is there is not read again."""
    from .transaction import on_rollback
    if not (Path(root) / relative).exists():
        created = store_instruction_file(root, label, content, limit=float('inf'))[1] or created      # its size was checked the first time
    if created: on_rollback(db, lambda: discard_instruction_file(db, root, relative, created))
    from . import items
    items.ensure(db, item_id)
    identifier = db.execute('INSERT INTO main.instruction_file(item_id,path,label,added_at) VALUES(?,?,?,?)',
        (item_id, relative, label, store4_now())).lastrowid
    from .instruction_thumbnails import queue
    queue(db, identifier)
    return identifier


def record_instruction(db, root, item_id, label, relative, created, content, *, undoable=False):
    """Insert the `instruction_file` row for a stored booklet, inside the caller's or its own transaction (a rollback discards a new file)."""
    try:
        with transaction(db):
            identifier = insert_instruction(db, root, item_id, label, relative, created, content)
            from .collection import receipt, snapshot
            if undoable:
                receipt(db, [('instruction_file', [], snapshot(db, 'instruction_file', [identifier]))], 'save')
            else:
                audit(db, 'instruction_file:' + str(identifier), 'attach', new={'item_id': item_id, 'path': relative, 'label': label})
        return identifier
    except BaseException:
        discard_instruction_file(db, root, relative, created)
        raise


def attach_instruction(db, root, item_id, label, content, *, undoable=False, limit=INSTRUCTION_LIMIT):
    """`instruction_upload` for a set already named by its id (the form names it by a typed number): store the file, then record the row."""
    relative, created = store_instruction_file(root, label, content, limit=limit)
    return record_instruction(db, root, item_id, label, relative, created, content, undoable=undoable)


def instruction_overview(db):
    """The Instruction files page: one row per booklet item with the PDFs of the set that has its number (a PDF belongs to a set), its picture,
    and the PDFs of sets that no booklet item names. Counts canonical booklet identities only: a set-level PDF does not say how many booklets
    the set has."""
    from . import items
    from .custom_items import numbers
    files = [dict(r) for r in db.execute('''SELECT f.*,i.name,i.kind,i.born_key FROM main.instruction_file f JOIN main.item i ON i.id=f.item_id
                                            WHERE f.archived_at IS NULL ORDER BY i.born_key,f.id''')]
    images = {}
    for item_id, identifier in db.execute("""SELECT p.item_id,p.id FROM main.picture p JOIN main.item i ON i.id=p.item_id
                                             WHERE i.kind='instructions' ORDER BY p.fetched_at,p.id"""):
        images[item_id] = identifier
    by_number = {}
    for row in files:
        by_number.setdefault(row['born_key'], []).append(row)
    rows = db.execute("SELECT id,born_key,name FROM main.item WHERE kind='instructions' AND merged_into IS NULL ORDER BY born_key,id").fetchall()
    shown = {r['born_key'] for r in rows if r['born_key'] is not None}
    ids = sorted({r['id'] for r in rows if r['born_key'] is None} | {r['item_id'] for r in files if r['born_key'] is None})
    custom = numbers(db, ids) if ids else {}
    booklets = [dict(item_id=r['id'], number=custom.get(r['id']) or r['born_key'] or str(r['id']), name=r['name'], image=images.get(r['id']),
                     files=by_number.get(r['born_key'], []) if r['born_key'] is not None else []) for r in rows]
    others = [dict(r, set_no=custom.get(r['item_id']) or r['born_key'] or str(r['item_id']), item_type=items.type_of_kind(r['kind']))
              for r in files if r['born_key'] not in shown]
    return dict(files=others, booklets=booklets, coverage=dict(total=len(booklets), covered=sum(1 for b in booklets if b['files'])))


def display(value, secrets=None):
    """Redact strings before serialization, including quoted credential values.

    The secret list is read once per call and shared by every nested string.
    """
    if secrets is None:
        from .secrets import secret_values
        secrets = secret_values()
    if isinstance(value, str):
        text = redact(value, secrets).replace('LEGO', '')
        return type(value)(text) if hasattr(value, '__html__') else text      # a time element stays one (#1806)
    if isinstance(value, dict):
        return {k: display(v, secrets) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [display(v, secrets) for v in value]
    return value


def _candidate_list(raw):
    """The candidate dicts of a stored `candidates` value (a list, or a dict with `items` / `candidates`; anything else is none); single place, use it rather than writing a copy."""
    try:
        raw = json.loads(raw or '[]')
    except ValueError:
        raw = []
    if isinstance(raw, dict):
        raw = raw.get('items', raw.get('candidates', []))
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _choice(candidate, labels, images, types):
    """One candidate as the history shows it, or None when it has no usable number; single place, use it rather than writing a copy."""
    item_id = candidate.get('item_id') if isinstance(candidate.get('item_id'), int) else None
    label = labels.get((item_id, None)) if item_id is not None else None
    number = (label.number if label and label.number else None) or candidate.get('number') or candidate.get('id') or candidate.get('part_num') \
        or candidate.get('part') or candidate.get('item_no')
    if not isinstance(number, (str, int)):
        return None
    return dict(item_id=item_id, item_no=str(number), item_type=types.get(candidate.get('type'), label.kind if label else 'part'),
                name=candidate.get('name') or (label.name if label and label.name else 'Name not recorded'),
                score=candidate.get('score', candidate.get('confidence')), image=images.get(item_id))


def history(db):
    """Saved identifications (newest first) with the candidates each offered, for Identify history. A candidate names its item when it
    has one (`item_id`: the number shown is the item's, the picture its cached one); older or foreign rows are read as they are."""
    # new branches go into the helpers, not into this body
    from . import items
    result = []
    types = {'part': 'part', 'minifig': 'minifigure', 'minifigure': 'minifigure', 'set': 'set'}
    rows = [dict(r) for r in db.execute('SELECT * FROM main.identification WHERE archived_at IS NULL ORDER BY created_at DESC,id')]
    parsed = {entry['id']: _candidate_list(entry['candidates']) for entry in rows}
    wanted = {c['item_id'] for found in parsed.values() for c in found if isinstance(c.get('item_id'), int)}
    labels = items.labels(db, {(i, None) for i in wanted}) if wanted else {}
    images = {}
    if wanted:
        for item_id, identifier in db.execute('SELECT item_id,id FROM main.picture WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY fetched_at,id',
                                              (json.dumps(sorted(wanted)),)):
            images[item_id] = identifier
    for entry in rows:
        choices = (_choice(candidate, labels, images, types) for candidate in parsed[entry['id']])
        entry['candidates'] = [choice for choice in choices if choice is not None]
        result.append(entry)
    return result


def instruction_archive(db, identifier):
    from .collection import receipt, snapshot
    with transaction(db):
        old = snapshot(db, 'instruction_file', [identifier])
        if not old or old[0]['archived_at']: raise ValueError('Instruction file is unavailable')
        db.execute('UPDATE main.instruction_file SET archived_at=? WHERE id=?', (store4_now(), identifier))
        return receipt(db, [('instruction_file', old, snapshot(db, 'instruction_file', [identifier]))], 'archive')


def database_snapshot(db):
    """The collection as one consistent SQLite file, its stored source keys and API tokens stripped: the single place both database exports build it
    (the Tools page download and `GET /api/v2/database/export`), reuse it. Refuses (Conflict) when credential material is still in it."""
    import sqlite3
    from contextlib import closing
    from . import errors, keys
    from .known_secrets import known_secrets
    with closing(sqlite3.connect(':memory:')) as snapshot:
        db.backup(snapshot)
        known = known_secrets(snapshot)
        keys.strip(snapshot)                                  # stored source keys (not even encrypted) and API tokens never leave the app
        snapshot.execute('PRAGMA journal_mode=DELETE')
        content = bytearray(snapshot.serialize())
    content[18:20] = bytes((1, 1))                            # a serialised WAL header cannot be opened without its sidecar
    if any(value.encode() in content for value in known):
        raise errors.Conflict('Export contains credential material')
    return bytes(content)


from . import undo as undoing  # noqa: E402  (the module imports admin through the pieces it registers; admin is complete by here)

undoing.register('settings', 'save', _undo_settings, admin=True)

