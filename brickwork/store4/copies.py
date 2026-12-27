"""Materialising a copy (design 4.3, 4.5; issue #108, M.6a): the Add picker's choices and the one transaction that writes a copy,
its figure lines and its part lines under one receipt.

`part_list_choices` is read-only. `build_target` turns a choice into the line set the copy should carry, with no write at all; it
is the first step of § 4.4 too, so the in-place switch (M.6b) builds its target with the same function. `create_copy` writes.

`switch_part_list` is § 4.4, the in-place switch under one receipt; `preview_switch` computes the same plan without writing;
`undo_switch` restores a switch from its receipt. `part_list_changes` (M.6d) reads which live copies and figure lines carry a list
that is no longer the catalogue's (or the newest fetched one); it writes nothing and switches nothing.

A choice is a dict: `{'source': 'rebrickable', 'version': n}` (`version` None = the catalogue's latest), `{'source': 'bricklink'}`
(the latest fetched BrickLink list) or `{'source': 'rebrickable_api'}` (the latest fetched Rebrickable list, for a set newer than
the catalogue). Nothing here touches the network."""
from dataclasses import dataclass, field
import json
import uuid

from . import identity, jobs, merge, origins
from .connect import check_compatible
from .audit import Events, need_catalogue, need_transaction, transaction
from .connect import has_catalogue, now
from .custom_items import REFUSED, has_version, is_custom, latest_lines, version_lines
from .errors import Store4Error

SOURCES = ('rebrickable', 'bricklink', 'rebrickable_api')
CHECKED_FLAG = 'Set is checked'      # single place for the name of the checked flag, use it rather than writing a copy
# Single place for the SQL of "the copies that carry the live status flag Set is checked" (a subquery of `copy_id`), use it rather than writing a copy.
CHECKED_FLAG_COPIES = f"""(SELECT DISTINCT cf.copy_id FROM main.copy_flag cf JOIN main.flag f ON f.id=cf.flag_id AND f.archived_at IS NULL
                            WHERE f.kind='status' AND f.name='{CHECKED_FLAG}')"""


def checked_flag_on(column):
    """Single place for "the copy in `column` carries the live status flag Set is checked" for one copy at a time (correlated, so it reads
    `copy_flag` by its key instead of building the whole flagged set per statement), use it rather than writing a copy."""
    return f"""EXISTS(SELECT 1 FROM main.copy_flag cf JOIN main.flag f ON f.id=cf.flag_id AND f.archived_at IS NULL
                   WHERE cf.copy_id={column} AND f.kind='status' AND f.name='{CHECKED_FLAG}')"""


class NoPartList(Store4Error):
    """The set has no part list to build a copy from."""


class BrickLinkPending(Store4Error):
    """BrickLink's list was chosen but none is fetched yet. `build_target` raises it; `create_copy` answers it with decision F's
    pending state (Rebrickable's list now, a queued job), a switch has nothing to switch to and lets it through."""


@dataclass
class FigureTarget:
    """One figure line with its own Rebrickable list (design 4.5): the catalogue's latest, a fetched one, else 'none'."""
    item_id: int
    quantity: int
    source: str                                  # rebrickable | rebrickable_api | none
    version: int | None = None
    fetched_inventory_id: int | None = None
    digest: str | None = None
    parts: dict = field(default_factory=dict)    # (item, colour, spare) -> quantity of ONE figure


@dataclass
class Target:
    """What a copy of a set should carry for a choice: the set list, and each figure line with its list."""
    item_id: int
    source: str
    version: int | None
    fetched_inventory_id: int | None
    digest: str | None
    parts: dict                                  # (item, colour, spare) -> quantity
    figures: list
    custom_version_id: int | None = None         # a custom set's own list: the version the lines come from

    def lines(self):
        """Design 4.4 step 1: `(figure item or None, item, colour, spare) -> quantity`, a figure's lines times its quantity.
        Lines of quantity 0 are not in it."""
        out = {(None, *k): q for k, q in self.parts.items() if q > 0}
        for fig in self.figures:
            for k, q in fig.parts.items():
                if q * fig.quantity > 0:
                    out[(fig.item_id, *k)] = q * fig.quantity
        return out


# ---------- the picker ----------

def _versions(db, item_id):
    if not has_catalogue(db):
        return []
    return [dict(r) for r in db.execute('''SELECT version, ordinal, is_latest, digest FROM catalogue.inventory
                                           WHERE item_id=? AND retired_at IS NULL ORDER BY version''', (item_id,))]


def _latest_fetched(db, item_id, source):
    return db.execute('''SELECT id, seq, provider_version, fetched_at, digest FROM main.fetched_inventory
                         WHERE item_id=? AND source=? AND is_latest=1''', (item_id, source)).fetchone()


# The single place for "the pinned version the catalogue still lists": use it rather than writing the test again.
def _pinned_version(pref, versions):
    """The Rebrickable version the set's preference pins when the catalogue still lists it, else None."""
    if pref and pref['source'] == 'rebrickable' and pref['version'] is not None and any(v['version'] == pref['version'] for v in versions):
        return pref['version']
    return None


# The picker's preselection chain: a new rule goes in here, not into part_list_choices.
def _preselected(db, pref, versions, latest, key, api, bricklink):
    """The choice the Add picker shows first: the first rule that applies, None when the set has no list at all."""
    if pref and pref['source'] == 'bricklink' and key:                                  # 1. the set's own preference
        return {'source': 'bricklink'}
    pinned = _pinned_version(pref, versions)
    if pinned is not None:
        return {'source': 'rebrickable', 'version': pinned}
    if pref and pref['source'] == 'rebrickable' and pref['version'] is None and latest is not None:
        return {'source': 'rebrickable', 'version': latest}
    setting = db.execute("SELECT value FROM main.setting WHERE key='prefer_bricklink_inventory'").fetchone()
    if key and setting and setting['value'] == 'true':                                  # 2. the global switch, only with a key
        return {'source': 'bricklink'}
    if latest is not None:                                                              # 3. the latest Rebrickable version
        return {'source': 'rebrickable', 'version': latest}
    if api:                                                                             # a set newer than the catalogue
        return {'source': 'rebrickable_api'}
    if bricklink and bricklink['fetched_inventory_id'] is not None:                     # BrickLink's list is the only one
        return {'source': 'bricklink'}
    return None


def part_list_choices(db, set_item_id):
    """The Add picker for a set (design 4.3).

    `rebrickable`: the catalogue's versions, each with `label` ("Version 2 of 3, latest"); `rebrickable_api`: the latest fetched
    Rebrickable list (a set newer than the catalogue) or None; `bricklink`: None when no BrickLink key is configured, else
    `{'fetched_inventory_id': id or None}` (None: nothing fetched yet, so choosing it queues a fetch, M.6c);
    `preselected`: the choice to show first, None when the set has no list at all; `needs_choice`: whether the picker is shown.
    A custom set has none of these, whatever the settings, the key or a stored preference say."""
    if is_custom(db, set_item_id):
        return {'set_item_id': set_item_id, 'rebrickable': [], 'rebrickable_api': None, 'bricklink': None, 'preselected': None,
                'needs_choice': False}
    versions = _versions(db, set_item_id)
    total = len(versions)
    rebrickable = [{'version': v['version'], 'ordinal': v['ordinal'], 'of': total, 'is_latest': bool(v['is_latest']),
                    'label': f'Version {v["ordinal"]} of {total}' + (', latest' if v['is_latest'] else '')} for v in versions]
    api = _latest_fetched(db, set_item_id, 'rebrickable_api')
    api = None if api is None else {'fetched_inventory_id': api['id'], 'seq': api['seq'], 'provider_version': api['provider_version'],
                                    'fetched_at': api['fetched_at']}
    key = jobs._configured('bricklink')
    fetched = _latest_fetched(db, set_item_id, 'bricklink')
    bricklink = {'fetched_inventory_id': fetched['id'] if fetched else None} if key else None

    pref = part_list_preference(db, set_item_id)
    latest = next((v['version'] for v in versions if v['is_latest']), versions[-1]['version'] if versions else None)
    choice = _preselected(db, pref, versions, latest, key, api, bricklink)
    return {'set_item_id': set_item_id, 'rebrickable': rebrickable, 'rebrickable_api': api, 'bricklink': bricklink,
            'preselected': choice, 'needs_choice': total + bool(api) + bool(bricklink) > 1}


# ---------- the target line set (also § 4.4 step 1) ----------

def _catalogue_lines(db, item_id, version):
    inv = db.execute('SELECT id, digest, build_id FROM catalogue.inventory WHERE item_id=? AND version=? AND retired_at IS NULL',
                     (item_id, version)).fetchone()
    if inv is None:
        return None
    identity._activated(db, [inv['build_id']], f'the part list of item {item_id} version {version}')   # the activation boundary
    parts = {(r[0], r[1], r[2]): r[3] for r in db.execute(
        'SELECT item_id, color_id, is_spare, quantity FROM catalogue.inventory_part WHERE inventory_id=?', (inv['id'],))}
    figures = {r[0]: r[1] for r in db.execute('SELECT item_id, quantity FROM catalogue.inventory_figure WHERE inventory_id=?', (inv['id'],))}
    return inv['digest'], parts, figures


def _fetched_lines(db, fetched_id):
    row = db.execute('SELECT digest FROM main.fetched_inventory WHERE id=?', (fetched_id,)).fetchone()
    parts = {(r[0], r[1], r[2]): r[3] for r in db.execute(
        'SELECT item_id, color_id, is_spare, quantity FROM main.fetched_inventory_part WHERE fetched_inventory_id=?', (fetched_id,))}
    figures = {r[0]: r[1] for r in db.execute('SELECT item_id, quantity FROM main.fetched_inventory_figure WHERE fetched_inventory_id=?',
                                              (fetched_id,))}
    return row['digest'], parts, figures


def _latest_version(db, item_id):
    """Single place for the catalogue's live latest version row of an item, use it rather than writing a copy."""
    return db.execute('SELECT version FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL',
                      (item_id,)).fetchone()


def _figure_target(db, item_id, quantity):
    """The figure's own Rebrickable list, whatever the set's list is (Q15): catalogue latest, else fetched, else none."""
    latest = _latest_version(db, item_id) if has_catalogue(db) else None
    if latest:
        digest, parts, _ = _catalogue_lines(db, item_id, latest['version'])
        return FigureTarget(item_id, quantity, 'rebrickable', version=latest['version'], digest=digest, parts=parts)
    fetched = _latest_fetched(db, item_id, 'rebrickable_api')
    if fetched:
        digest, parts, _ = _fetched_lines(db, fetched['id'])
        return FigureTarget(item_id, quantity, 'rebrickable_api', fetched_inventory_id=fetched['id'], digest=digest, parts=parts)
    return FigureTarget(item_id, quantity, 'none')


def _custom_lines(db, item_id, choice):
    """`(version id or None, parts, figures)` of a custom set for `choice`: None is the latest version, `{'custom_version': id}` names
    one, and with the id None there is no parts list."""
    if choice is None:
        return latest_lines(db, item_id)
    if not isinstance(choice, dict) or set(choice) != {'custom_version'}:
        raise NoPartList(REFUSED['choice'])
    version_id = choice['custom_version']
    if version_id is None:
        return None, {}, {}
    if not has_version(db, item_id, version_id):
        raise Store4Error(REFUSED['other_set'])
    return (version_id, *version_lines(db, version_id))


def build_target(db, set_item_id, choice):
    """The lines a copy of the set carries for `choice`, read from the catalogue and the fetched lists; writes nothing.

    BrickLink lists already hold required = quantity - extra (M.5b), so quantities are taken as stored.

    A custom set has its own list only: `choice` None gives the matched lines of its latest version (source 'none', `custom_version_id`;
    empty, with no version id, when it has none), `{'custom_version': id or None}` those of that version, or none. Any other choice is
    refused with `NoPartList`."""
    if is_custom(db, set_item_id):
        version_id, parts, figures = _custom_lines(db, set_item_id, choice)
        return Target(set_item_id, 'none', None, None, None, parts, [_figure_target(db, item, q) for item, q in sorted(figures.items())],
                      custom_version_id=version_id)
    source = choice.get('source')
    if source not in SOURCES:
        raise Store4Error(f'unknown part list source {source!r}')
    version = fetched_id = None
    if source == 'rebrickable':
        need_catalogue(db, 'a Rebrickable part list')
        version = choice.get('version')
        if version is None:
            row = _latest_version(db, set_item_id)
            if row is None:
                raise NoPartList(f'the catalogue has no part list for set {set_item_id}')
            version = row['version']
        found = _catalogue_lines(db, set_item_id, version)
        if found is None:
            raise NoPartList(f'the catalogue has no version {version} of set {set_item_id}')
        digest, parts, figures = found
    else:
        if source == 'bricklink' and not jobs._configured('bricklink'):
            raise Store4Error('BrickLink\'s list is not offered without a BrickLink key')
        row = _latest_fetched(db, set_item_id, source)
        if row is None:
            if source == 'bricklink':
                raise BrickLinkPending(f'no BrickLink list is fetched for set {set_item_id}; `create_copy` queues one')
            raise NoPartList(f'no fetched Rebrickable list for set {set_item_id}')
        fetched_id = row['id']
        digest, parts, figures = _fetched_lines(db, fetched_id)
    return Target(set_item_id, source, version, fetched_id, digest, parts,
                  [_figure_target(db, item, q) for item, q in sorted(figures.items())])


# ---------- create ----------

def _project(db, target):
    """Every item and colour the target names is in the collection before a row refers to it (design 6.3)."""
    for item in sorted({target.item_id} | {k[0] for k in target.parts} | {f.item_id for f in target.figures}
                       | {k[0] for f in target.figures for k in f.parts}):
        identity.project(db, item)
    for colour in sorted({k[1] for k in target.parts} | {k[1] for f in target.figures for k in f.parts}):
        identity.project_color(db, colour)


PART_COLUMNS = ['id', 'copy_figure_id', 'item_id', 'color_id', 'is_spare', 'quantity']


def _pending_base(db, set_item_id):
    """The Rebrickable list a copy gets while BrickLink's is pending (design 4.3, decision F): the set's pinned version when its
    preference names one the catalogue has, else the catalogue's latest. Pending sits on a catalogue version only (CHECK)."""
    if not has_catalogue(db):
        raise NoPartList(f'set {set_item_id} has no Rebrickable list to use while BrickLink\'s is pending: the catalogue is not attached')
    versions = _versions(db, set_item_id)
    pinned = _pinned_version(part_list_preference(db, set_item_id), versions)
    if pinned is not None:
        return {'source': 'rebrickable', 'version': pinned}
    if not any(v['is_latest'] for v in versions):
        raise NoPartList(f'set {set_item_id} has no Rebrickable list in the catalogue to use while BrickLink\'s is pending')
    return {'source': 'rebrickable'}


def create_copy(db, set_item_id, choice, *, via, actor=None, condition=None, completeness=None, note=None):
    """Add one copy of a set: the copy, its figure lines and its part lines, in one transaction under ONE receipt event
    (`copy`, the new id, field `add`, `new_value` = the rows written). Returns the receipt, with the copy's `id`.

    The copy id is a uuid (design 3.1: collection rows keep uuid text ids). The copy's digest, and each figure line's, is the
    source list's own.

    BrickLink chosen with no list fetched (decision F): the copy gets Rebrickable's list at once (`_pending_base`) with
    `inventory_pending='bricklink'`, and `pending_job_id` is a `bricklink_subsets` job queued in this same transaction
    (`jobs.queue_in`; an open job for the set is reused, not doubled). The receipt then carries `pending` = `{'source',
    'job_id', 'job_reused'}`. `pending.settle_pending` takes it from there."""
    with transaction(db, 'adding a copy'):
        return create_copy_in(db, set_item_id, choice, via=via, actor=actor, condition=condition, completeness=completeness, note=note)


def create_copy_in(db, set_item_id, choice, *, via, actor=None, condition=None, completeness=None, note=None):
    """Add one copy of a set: the copy, its figure lines and its part lines, in one transaction under ONE receipt event
    (`copy`, the new id, field `add`, `new_value` = the rows written). Returns the receipt, with the copy's `id`.

    The copy id is a uuid (design 3.1: collection rows keep uuid text ids). The copy's digest, and each figure line's, is the
    source list's own.

    BrickLink chosen with no list fetched (decision F): the copy gets Rebrickable's list at once (`_pending_base`) with
    `inventory_pending='bricklink'`, and `pending_job_id` is a `bricklink_subsets` job queued in this same transaction
    (`jobs.queue_in`; an open job for the set is reused, not doubled). The receipt then carries `pending` = `{'source',
    'job_id', 'job_reused'}`. `pending.settle_pending` takes it from there.

    `create_copy` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'create_copy_in', 'create_copy()')
    if has_catalogue(db):
        check_compatible(db)                            # a connection opened before a rebuild keeps the old file
    pending = None
    try:
        target = build_target(db, set_item_id, choice)
    except BrickLinkPending:
        target = build_target(db, set_item_id, _pending_base(db, set_item_id))
        pending = True
    stamp = now()
    if pending:
        _project(db, target)                            # the job and the set's number need the set in the collection
        number = db.execute('SELECT born_key FROM main.item WHERE id=?', (set_item_id,)).fetchone()['born_key']
        job, created = jobs.queue_in(db, 'bricklink_subsets', item_id=set_item_id, payload=number, via=via, actor=actor)
        pending = {'source': 'bricklink', 'job_id': job, 'job_reused': not created}
    receipt = write_copy(db, target, condition=condition, completeness=completeness, note=note, pending=pending, stamp=stamp)
    events = Events(db, via, actor)
    events.write('copy', receipt['copy']['id'], 'add', new=receipt)
    return receipt


def write_copy(db, target, *, condition, completeness, note, pending=None, stamp=None):
    """The single place for writing a new copy's rows from a target (the copy, its figure lines and its part lines): use it rather than
    writing a copy. Runs inside the caller's open write transaction, writes NO event and returns the receipt dict for the caller's one.
    `pending` is the queued BrickLink job `{'source', 'job_id', 'job_reused'}`. A custom set's copy has no digest and no `materialised_at`."""
    need_transaction(db, 'write_copy', 'create_copy()')
    _project(db, target)
    stamp, copy_id = stamp or now(), str(uuid.uuid4())
    custom = target.source == 'none'                    # only a custom set's target has no source list
    materialised = None if custom else stamp
    db.execute('''INSERT INTO main.copy(id, item_id, inventory_source, inventory_version, fetched_inventory_id, inventory_digest,
                  materialised_at, inventory_pending, pending_job_id, condition, completeness, completeness_source, note,
                  created_at, updated_at, added_via, custom_version_id) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
               (copy_id, target.item_id, target.source, target.version, target.fetched_inventory_id, target.digest, materialised,
                pending and 'bricklink', pending and pending['job_id'], condition,
                completeness, 'manual' if completeness else None, note, stamp, stamp, origins.current(), target.custom_version_id))
    figure_rows = []
    figure_ids = {}
    for fig in target.figures:
        row = {'id': None, 'item_id': fig.item_id, 'inventory_source': fig.source, 'inventory_version': fig.version,
               'fetched_inventory_id': fig.fetched_inventory_id, 'inventory_digest': fig.digest, 'quantity': fig.quantity}
        row['id'] = figure_ids[fig.item_id] = _insert_figure(db, copy_id, {**row, 'updated_at': stamp})
        figure_rows.append(row)
    part_rows = []
    for (figure, item, colour, spare), quantity in sorted(target.lines().items(), key=lambda kv: _order(kv[0])):
        figure_id = None if figure is None else figure_ids[figure]
        part_rows.append([_insert_part(db, copy_id, figure_id, item, colour, spare, quantity), figure_id, item, colour, spare, quantity])
    receipt = {'copy': {'id': copy_id, 'item_id': target.item_id, 'inventory_source': target.source, 'inventory_version': target.version,
                        'fetched_inventory_id': target.fetched_inventory_id, 'inventory_digest': target.digest,
                        'materialised_at': materialised, 'condition': condition, 'completeness': completeness, 'note': note},
               'figures': figure_rows, 'parts': {'columns': PART_COLUMNS, 'rows': part_rows}}
    if custom:
        receipt['copy']['custom_version_id'] = target.custom_version_id
    if pending:
        receipt['copy'].update(inventory_pending='bricklink', pending_job_id=pending['job_id'])
        receipt['pending'] = pending
    return receipt


# ---------- the in-place switch (design 4.4; issue #108, M.6b) ----------

class CopyMarked(Store4Error):
    """An automatic switch found the copy checked or marked (decision F as amended): it is left for the user."""


class PendingChanged(Store4Error):
    """A switch for a pending copy found it no longer waiting on that job (cancelled or settled meanwhile)."""


class NothingToSwitch(Store4Error):
    """The copy already carries the chosen list exactly: no line, figure or copy column would change. Also a copy with open lendings,
    whose list stays as it is (`refuse_lent`)."""


class SwitchUndoRefused(Store4Error):
    """The switch cannot be undone: it was undone already, or a row it touched has changed since."""


FIGURE_COLUMNS = ['id', 'item_id', 'inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest', 'quantity',
                  'missing', 'retired_at', 'updated_at']
LINE_COLUMNS = ['id', 'copy_figure_id', 'item_id', 'color_id', 'is_spare', 'quantity', 'missing', 'damaged', 'checked', 'retired_at']
COPY_COLUMNS = ['inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest', 'materialised_at',
                'inventory_pending', 'pending_job_id', 'completeness', 'completeness_source', 'checked_by', 'updated_at']
                                                 # completeness_source: a manual choice made after the switch refuses its undo
FIELD, UNDO_FIELD = 'part_list_switch', 'part_list_switch_undo'


def _row(row, columns):
    return [row[c] for c in columns]


def _order(key):
    return tuple(-1 if x is None else x for x in key)


def _plan(db, copy, target, stamp):
    """Steps 2-5 and 7 of § 4.4 as data, reading only: the figure and line operations the switch needs and the lines whose
    state does not carry over. `preview_switch` and `switch_part_list` both run this, so they cannot disagree.

    An operation is `{'op': 'update'|'insert'|'retire', 'before': dict|None, 'after': dict}`; an insert's `after` has no id yet.

    New branches go into its helpers, not back into the body."""
    copy_id = copy['id']
    have_figs = {r['item_id']: r for r in db.execute('SELECT * FROM main.copy_figure WHERE copy_id=?', (copy_id,))}
    have_lines = {(r['fig_item'], r['item_id'], r['color_id'], r['is_spare']): r for r in db.execute(
        '''SELECT p.*, f.item_id AS fig_item FROM main.copy_part p LEFT JOIN main.copy_figure f ON f.id=p.copy_figure_id
           WHERE p.copy_id=?''', (copy_id,))}
    figures, f_retired, f_capped = _plan_figures(have_figs, {f.item_id: f for f in target.figures}, stamp)
    lines, l_retired, l_capped = _plan_lines(have_lines, target.lines(), stamp)
    return {'figures': figures, 'lines': lines,
            'not_carried_over': {'retired': f_retired + l_retired, 'capped': f_capped + l_capped}}


def _detail(kind, key, before, after):
    """Single place for a not-carried-over entry, use it rather than writing a copy."""
    figure, item, colour, spare = key
    return {'kind': kind, 'id': before['id'], 'figure_item': figure, 'item_id': item, 'color_id': colour, 'is_spare': spare,
            'quantity': [before['quantity'], after['quantity']], 'missing': [before['missing'], after['missing']],
            'damaged': [before['damaged'], after['damaged']] if kind == 'part' else None,
            'checked': before['checked'] if kind == 'part' else None}


def _plan_figures(have_figs, wanted_figs, stamp):
    """The figure operations, the retired and the capped figure lines; pure."""
    figures, retired, capped = [], [], []
    for item, fig in sorted(wanted_figs.items()):
        new = {'item_id': item, 'inventory_source': fig.source, 'inventory_version': fig.version,
               'fetched_inventory_id': fig.fetched_inventory_id, 'inventory_digest': fig.digest, 'quantity': fig.quantity,
               'retired_at': None}
        old = have_figs.get(item)
        if old is None:
            figures.append({'op': 'insert', 'before': None, 'after': {**new, 'missing': 0, 'updated_at': stamp}})
            continue
        after = {**dict(old), **new, 'missing': min(old['missing'], fig.quantity)}
        if any(after[c] != old[c] for c in FIGURE_COLUMNS if c != 'updated_at'):
            figures.append({'op': 'update', 'before': dict(old), 'after': {**after, 'updated_at': stamp}})
            if after['missing'] < old['missing']:
                capped.append(_detail('figure', (item, None, None, None), old, after))
    for item, old in sorted(have_figs.items()):
        if item not in wanted_figs and old['retired_at'] is None:
            figures.append({'op': 'retire', 'before': dict(old), 'after': {**dict(old), 'retired_at': stamp, 'updated_at': stamp}})
            if old['missing']:
                retired.append(_detail('figure', (item, None, None, None), old, old))
    return figures, retired, capped


def _plan_lines(have_lines, wanted, stamp):
    """The line operations, the retired and the capped lines; pure."""
    lines, retired, capped = [], [], []
    for key in sorted(wanted, key=_order):
        old, quantity = have_lines.get(key), wanted[key]
        if old is None:
            lines.append({'op': 'insert', 'before': None, 'key': key, 'after': {
                'copy_figure_id': None, 'item_id': key[1], 'color_id': key[2], 'is_spare': key[3], 'quantity': quantity,
                'missing': 0, 'damaged': 0, 'checked': 0, 'retired_at': None}})
            continue
        after = {**dict(old), 'quantity': quantity, 'missing': min(old['missing'], quantity), 'damaged': min(old['damaged'], quantity),
                 'retired_at': None}
        if any(after[c] != old[c] for c in LINE_COLUMNS):
            lines.append({'op': 'update', 'before': dict(old), 'after': after, 'key': key})
            if after['missing'] < old['missing'] or after['damaged'] < old['damaged']:
                capped.append(_detail('part', key, old, after))
    for key, old in sorted(have_lines.items(), key=lambda kv: _order(kv[0])):
        if key not in wanted and old['retired_at'] is None:
            lines.append({'op': 'retire', 'before': dict(old), 'after': {**dict(old), 'retired_at': stamp}, 'key': key})
            if old['missing'] or old['damaged'] or old['checked']:
                retired.append(_detail('part', key, old, old))
    return lines, retired, capped


# ---------- the writers a switch, its undo and a create share ----------

def _put_figure(db, row):
    """Single place for the copy_figure UPDATE, use it rather than writing a copy."""
    db.execute('''UPDATE main.copy_figure SET inventory_source=?, inventory_version=?, fetched_inventory_id=?,
                  inventory_digest=?, quantity=?, missing=?, retired_at=?, updated_at=? WHERE id=?''',
               (row['inventory_source'], row['inventory_version'], row['fetched_inventory_id'], row['inventory_digest'],
                row['quantity'], row['missing'], row['retired_at'], row['updated_at'], row['id']))


def _put_line(db, row):
    """Single place for the copy_part UPDATE, use it rather than writing a copy."""
    db.execute('UPDATE main.copy_part SET quantity=?, missing=?, damaged=?, checked=?, retired_at=? WHERE id=?',
               (row['quantity'], row['missing'], row['damaged'], row['checked'], row['retired_at'], row['id']))


def _insert_figure(db, copy_id, row):
    """Single place for the copy_figure INSERT (missing takes its default 0), use it rather than writing a copy."""
    return db.execute('''INSERT INTO main.copy_figure(copy_id, item_id, inventory_source, inventory_version, fetched_inventory_id,
                         inventory_digest, quantity, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)''',
                      (copy_id, row['item_id'], row['inventory_source'], row['inventory_version'], row['fetched_inventory_id'],
                       row['inventory_digest'], row['quantity'], row['updated_at'])).lastrowid


def _insert_part(db, copy_id, figure_id, item, colour, spare, quantity):
    """Single place for the copy_part INSERT, use it rather than writing a copy."""
    return db.execute('''INSERT INTO main.copy_part(copy_id, copy_figure_id, item_id, color_id, is_spare, quantity)
                         VALUES(?, ?, ?, ?, ?, ?)''', (copy_id, figure_id, item, colour, spare, quantity)).lastrowid


def _apply_figures(db, copy_id, plan):
    """Write the plan's figure operations; returns the figure ids by item and the receipt's figure ops."""
    figure_ids = {r['item_id']: r['id'] for r in db.execute('SELECT id, item_id FROM main.copy_figure WHERE copy_id=?', (copy_id,))}
    figure_ops = []
    for op in plan['figures']:
        after = op['after']
        if op['op'] == 'insert':
            after['id'] = figure_ids[after['item_id']] = _insert_figure(db, copy_id, after)
        else:
            _put_figure(db, after)
        figure_ops.append([op['op'], None if op['before'] is None else _row(op['before'], FIGURE_COLUMNS), _row(after, FIGURE_COLUMNS)])
    return figure_ids, figure_ops


def _apply_lines(db, copy_id, plan, figure_ids):
    """Write the plan's line operations; returns the receipt's line ops."""
    line_ops = []
    for op in plan['lines']:
        after = op['after']
        if op['op'] == 'insert':
            figure = op['key'][0]
            after['copy_figure_id'] = None if figure is None else figure_ids[figure]
            after['id'] = _insert_part(db, copy_id, after['copy_figure_id'], after['item_id'], after['color_id'], after['is_spare'],
                                       after['quantity'])
        else:
            _put_line(db, after)
        line_ops.append([op['op'], None if op['before'] is None else _row(op['before'], LINE_COLUMNS), _row(after, LINE_COLUMNS)])
    return line_ops


# ---------- stand-ins a switch gives back, and their undo (ADR 0051; #1697) ----------

def _stock_row(db, stock_id):
    row = db.execute('SELECT * FROM main.stock WHERE id=?', (stock_id,)).fetchone()
    return None if row is None else dict(row)


def _give_back_stand_ins(db, plan):
    """A retired line gives back all its stand-ins, a line whose missing count was capped those above its new count.
    Returns the receipt's `stand_ins` entry."""
    from .stock import remove_stand_in
    columns = [r[1] for r in db.execute('PRAGMA main.table_info(copy_part_substitute)')]
    ops = []
    for line in plan['lines']:
        if line['op'] == 'retire':
            keep = 0
        elif line['op'] == 'update' and line['after']['missing'] < line['before']['missing']:
            keep = line['after']['missing']
        else:
            continue
        rows = [dict(r) for r in db.execute('SELECT * FROM main.copy_part_substitute WHERE copy_part_id=? ORDER BY id DESC',
                                            (line['after']['id'],))]
        left = sum(r['quantity'] for r in rows) - keep
        for row in rows:
            if left <= 0:
                break
            amount = min(row['quantity'], left)
            if amount == row['quantity']:
                op, after = 'delete', None
            else:
                op, after = 'update', {**row, 'quantity': row['quantity'] - amount}
            change = remove_stand_in(db, row, amount)
            stock_before = None if change['created'] else change['before']
            stock_after = change['after']
            ops.append([op, _row(row, columns), None if after is None else _row(after, columns), stock_before, stock_after])
            left -= amount
    return {'columns': columns, 'ops': ops}


def _without_stamp(row):
    return {c: v for c, v in row.items() if c != 'updated_at'}


def _check_stand_ins(db, record):
    """Refuse the undo when a stand-in row or a stock row the switch gave back to has changed since; writes nothing."""
    from .stock import dependents
    stock_after = {}
    created = set()
    for op, before, after, stock_before, stock in record['ops']:
        stock_after[stock['id']] = stock                       # several stand-ins may share a stock row: the last state counts
        if stock_before is None:
            created.add(stock['id'])
        old = dict(zip(record['columns'], before))
        row = db.execute('SELECT * FROM main.copy_part_substitute WHERE id=?', (old['id'],)).fetchone()
        if op == 'delete':
            changed = row is not None
        else:
            changed = row is None or any(row[c] != v for c, v in zip(record['columns'], after) if c != 'updated_at' and c in row.keys())
        if changed:
            raise SwitchUndoRefused(f'copy_part_substitute row {old["id"]} changed after the switch')
    for stock_id, after in stock_after.items():
        row = _stock_row(db, stock_id)
        if row is None or any(row[c] != v for c, v in _without_stamp(after).items() if c in row):
            raise SwitchUndoRefused(f'stock row {stock_id} changed after the switch')
        if stock_id in created and dependents(db, stock_id):
            raise SwitchUndoRefused(f'stock row {stock_id} was used after the switch (a Take, a give or an allocation)')


def _restore_stand_ins(db, record):
    """Put the stock rows back, then the stand-in rows under their old ids; the last operation is undone first."""
    columns = record['columns']
    present = {r[1] for r in db.execute('PRAGMA main.table_info(copy_part_substitute)')}
    for op, before, _, stock_before, stock_after in reversed(record['ops']):
        if stock_before is None:                               # the loose row the switch created
            # archived, not deleted, so photos and flags keep a valid reference (as core.stock.undo_added does)
            stamp = now()
            db.execute('UPDATE main.stock SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, stock_after['id']))
        else:
            changed = [c for c in stock_before if stock_before[c] != stock_after[c]]
            if changed:
                db.execute(f'UPDATE main.stock SET {", ".join(f"{c}=?" for c in changed)} WHERE id=?',
                           (*(stock_before[c] for c in changed), stock_after['id']))
        old = {c: v for c, v in zip(columns, before) if c in present}
        if op == 'delete':
            db.execute(f'INSERT INTO main.copy_part_substitute({", ".join(old)}) VALUES({", ".join("?" * len(old))})', tuple(old.values()))
        else:
            db.execute('UPDATE main.copy_part_substitute SET quantity=? WHERE id=?', (old['quantity'], old['id']))


def _same_list(copy, target):
    return (copy['inventory_source'], copy['inventory_version'], copy['fetched_inventory_id'], copy['inventory_digest']) == \
           (target.source, target.version, target.fetched_inventory_id, target.digest) and copy['inventory_pending'] is None


def _counts(plan):
    return {f'{what}_{op}': sum(1 for o in plan[what] if o['op'] == op)
            for what in ('figures', 'lines') for op in ('update', 'insert', 'retire')}


def _copy_row(db, copy_id):
    copy = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if copy is None:
        raise Store4Error(f'no copy {copy_id}')
    return copy


def preview_switch(db, copy_id, choice):
    """What a switch to `choice` would do, without writing: `{'same_list': bool, 'counts': {...}, 'not_carried_over':
    {'retired': [...], 'capped': [...]}}`, the very lists the real receipt will hold. M.6c's "switch now?" offer reads it.
    `same_list` is True when `switch_part_list` would refuse with `NothingToSwitch`."""
    if has_catalogue(db):
        check_compatible(db)
    copy = _copy_row(db, copy_id)
    target = build_target(db, copy['item_id'], choice)
    plan = _plan(db, copy, target, now())
    return {'same_list': not plan['figures'] and not plan['lines'] and _same_list(copy, target),
            'counts': _counts(plan), 'not_carried_over': plan['not_carried_over']}


def is_checked(db, copy_id):
    """The single place for "this copy is checked" (the status flag `Set is checked` or a pull's `checked_by`, #489), use it rather than writing a copy."""
    return db.execute(f'SELECT 1 FROM main.copy c WHERE c.id=? AND (c.checked_by IS NOT NULL OR {checked_flag_on("c.id")})', (copy_id,)).fetchone() is not None


def checked_ids(db, ids):
    """The single place for "which of these copies are checked" in one read (flag or `checked_by`, as `is_checked`), use it rather than writing a copy."""
    return {r[0] for r in db.execute(f'SELECT id FROM main.copy WHERE id IN (SELECT value FROM json_each(?)) AND (checked_by IS NOT NULL OR id IN {CHECKED_FLAG_COPIES})',
                                     (json.dumps(list(ids)),))}


def derived_completeness(db, copy_id):
    """The 3.3 rule (`core/completeness.py`) on 4.0 tables: 'complete' when the copy has the status flag "Set is checked" (or was checked by a
    Rebrickable pull, `checked_by`, #489) and no
    live, non-spare, non-figure line is missing or damaged and no live figure line is missing, else 'incomplete'. Retired rows
    are not lines of the copy. None unless the copy's completeness is derived."""
    copy = _copy_row(db, copy_id)
    if copy['completeness_source'] != 'derived':
        return None
    checked = is_checked(db, copy_id)
    defects = db.execute('''SELECT 1 FROM main.copy_part WHERE copy_id=? AND retired_at IS NULL AND is_spare=0 AND copy_figure_id IS NULL
                            AND (missing>0 OR damaged>0)
                            UNION ALL SELECT 1 FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL AND missing>0''',
                         (copy_id, copy_id)).fetchone()
    return 'complete' if checked and not defects else 'incomplete'


def store_derived_completeness(db, copy_id):
    """The single place that recomputes and stores a copy's derived completeness (no-op unless derived); use it rather than writing a copy."""
    completeness = derived_completeness(db, copy_id)
    if completeness is not None:
        db.execute('UPDATE main.copy SET completeness=? WHERE id=?', (completeness, copy_id))


def has_marks(db, copy_id):
    """Anything on the copy checked or marked: a live line with `checked`, `missing` or `damaged` above 0, a live figure line
    with `missing` above 0, or a pull's label on the copy (`checked_by`, #489: it counts the whole list as checked). Decision F as
    amended: such a copy is never switched without the user."""
    return db.execute(
        '''SELECT 1 FROM main.copy_part WHERE copy_id=? AND retired_at IS NULL AND (checked>0 OR missing>0 OR damaged>0)
           UNION ALL SELECT 1 FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL AND missing>0
           UNION ALL SELECT 1 FROM main.copy WHERE id=? AND checked_by IS NOT NULL''',
        (copy_id, copy_id, copy_id)).fetchone() is not None


def refuse_lent(db, copy_id, refusal):
    """Raise `refusal` when the copy has open lendings, as donor or as borrower (#1822): its part list stays as it is. The single place in store4
    that asks it (store4 does not import core/lending.py, which asks the same for core), use it rather than writing a copy."""
    for column, message in (('copy_part_id', 'Parts of this copy are lent · return them first'),
                            ('to_copy_part_id', 'This copy has parts lent to it · return them first')):
        if db.execute(f'''SELECT 1 FROM main.copy_lending l JOIN main.copy_part p ON p.id=l.{column}
                          WHERE p.copy_id=? AND p.retired_at IS NULL AND l.ended_at IS NULL LIMIT 1''', (copy_id,)).fetchone():
            raise refusal(message)


def switch_part_list(db, copy_id, choice, *, via, actor=None, trigger=None, unless_marked=False, while_pending_on=None, remember=False, carry_preference=None):
    """Design 4.4: move a copy to another part list in place, in one transaction under ONE receipt event (`copy`, the copy id,
    field `part_list_switch`, `new_value` = the receipt). Nothing is deleted: rows of lines that left the list get `retired_at`,
    rows of lines that came back are re-activated under the same id, so Take/Give, allocation and check-session references stay
    valid. Returns the receipt, with `event_id`.

    `trigger` (M.6c) says why, kept in the receipt as `trigger` when given: `{'automatic': True, 'job_id': n}` for the switch a
    finished pending job makes by itself, `{'accepted': True, 'job_id': n}` for the user accepting the offer; a plain switch has none.

    A switch to the list the copy already carries (same source, version or fetched list, digest, no pending) that would change
    no row is refused with `NothingToSwitch`: an empty receipt could not be told from an error. `unless_marked` (the automatic
    switch) refuses with `CopyMarked` when the copy has marks, checked inside this transaction so a mark made meanwhile counts.
    `while_pending_on` (a job id: the automatic switch and the accepted offer) refuses with `PendingChanged` unless the copy still
    waits on that job, so a cancel committed meanwhile is not overridden."""
    with transaction(db, 'switching a part list'):
        return switch_part_list_in(db, copy_id, choice, via=via, actor=actor, trigger=trigger, unless_marked=unless_marked, while_pending_on=while_pending_on,
                                   remember=remember, carry_preference=carry_preference)


def switch_part_list_in(db, copy_id, choice, *, via, actor=None, trigger=None, unless_marked=False, while_pending_on=None, remember=False,
                        carry_preference=None):
    """Design 4.4: move a copy to another part list in place, in one transaction under ONE receipt event (`copy`, the copy id,
    field `part_list_switch`, `new_value` = the receipt). Nothing is deleted: rows of lines that left the list get `retired_at`,
    rows of lines that came back are re-activated under the same id, so Take/Give, allocation and check-session references stay
    valid. Returns the receipt, with `event_id`.

    `trigger` (M.6c) says why, kept in the receipt as `trigger` when given: `{'automatic': True, 'job_id': n}` for the switch a
    finished pending job makes by itself, `{'accepted': True, 'job_id': n}` for the user accepting the offer; a plain switch has none.

    A switch to the list the copy already carries (same source, version or fetched list, digest, no pending) that would change
    no row is refused with `NothingToSwitch`: an empty receipt could not be told from an error. `unless_marked` (the automatic
    switch) refuses with `CopyMarked` when the copy has marks, checked inside this transaction so a mark made meanwhile counts.
    `while_pending_on` (a job id: the automatic switch and the accepted offer) refuses with `PendingChanged` unless the copy still
    waits on that job, so a cancel committed meanwhile is not overridden. `remember` also makes this list the set's `set_preference`
    ("use this for new copies of this set") in the same transaction; a list the preference cannot hold is refused before anything is
    written, and the receipt carries the old and new preference so Undo puts it back with the switch. `carry_preference` (the settling
    switch of a pending request that remembered BrickLink) puts that already written `{'old', 'new'}` in the receipt without writing again.

    `switch_part_list` inside the caller's open write transaction (it opens none and commits nothing).

    Stand-ins of a retired line, and those above a capped line's new missing count, go back to their source stock (ADR 0051).

    New branches go into its helpers, not back into the body."""
    need_transaction(db, 'switch_part_list_in', 'switch_part_list()')
    if has_catalogue(db):
        check_compatible(db)
    copy = _copy_row(db, copy_id)
    if is_custom(db, copy['item_id']):
        raise Store4Error(REFUSED['choice'])
    wanted_preference = remembered_choice(db, copy['item_id'], choice) if remember else None            # refused here, before any write
    if while_pending_on is not None and (copy['inventory_pending'] != 'bricklink' or copy['pending_job_id'] != while_pending_on):
        raise PendingChanged(f'copy {copy_id} no longer waits for job {while_pending_on}')
    if unless_marked and has_marks(db, copy_id):
        raise CopyMarked(f'copy {copy_id} is checked or marked; it switches only when the user says so')
    refuse_lent(db, copy_id, NothingToSwitch)
    target = build_target(db, copy['item_id'], choice)
    stamp = now()
    plan = _plan(db, copy, target, stamp)
    if not plan['figures'] and not plan['lines'] and _same_list(copy, target):
        raise NothingToSwitch(f'copy {copy_id} already carries this part list')
    _project(db, target)
    figure_ids, figure_ops = _apply_figures(db, copy_id, plan)
    line_ops = _apply_lines(db, copy_id, plan, figure_ids)
    given_back = _give_back_stand_ins(db, plan)
    # A pull's label covered the old list only: the new list's lines are not checked (#489; Argon review, 23.11.). Undo puts it back.
    db.execute('''UPDATE main.copy SET inventory_source=?, inventory_version=?, fetched_inventory_id=?, inventory_digest=?,
                  materialised_at=?, inventory_pending=NULL, pending_job_id=NULL, checked_by=NULL, updated_at=? WHERE id=?''',
               (target.source, target.version, target.fetched_inventory_id, target.digest, stamp, stamp, copy_id))
    store_derived_completeness(db, copy_id)
    receipt = {'choice': choice, 'counts': _counts(plan),
               'copy': {'columns': COPY_COLUMNS, 'before': _row(copy, COPY_COLUMNS),
                        'after': _row(_copy_row(db, copy_id), COPY_COLUMNS)},
               'figures': {'columns': FIGURE_COLUMNS, 'ops': figure_ops},
               'parts': {'columns': LINE_COLUMNS, 'ops': line_ops},
               'stand_ins': given_back,
               'not_carried_over': plan['not_carried_over']}
    if remember:
        receipt['preference'] = remember_part_list_preference_in(db, copy['item_id'], wanted_preference, via=via, actor=actor)
    elif carry_preference:
        receipt['preference'] = carry_preference
    if trigger:
        receipt['trigger'] = trigger
    receipt['event_id'] = Events(db, via, actor).write('copy', copy_id, FIELD, new=receipt)
    return receipt


def undo_switch(db, event_id, *, via, actor=None):
    """Restore what the switch of `event_id` changed, from its receipt, in one transaction; writes its own event (field
    `part_list_switch_undo`) and the `event_undo` row.

    "Exactly" holds as follows. Every row the switch updated or retired is put back column for column (quantity, missing, damaged,
    checked, retired_at, the figure's list columns), so the copy's live line set and figure set, their counts and flags, and the
    copy's source, version, fetched list, digest, pending job and completeness are the old ones, under the old row ids; a derived
    completeness is recomputed instead, since lines the switch did not touch may have been marked since. Rows the
    switch INSERTED cannot be deleted (a Take, allocation or check session may refer to them since); they are retired, so they are
    absent from every live read and a later switch back to that list re-activates them under the same id. `copy.updated_at` and
    `copy_figure.updated_at` are set to the undo's time, not restored.

    Refused (`SwitchUndoRefused`) when the event is not a switch, was undone already, or any row it touched differs from the
    receipt's after-state (any other change since: a Take, a check mark, a later switch not yet undone)."""
    with transaction(db, 'undoing a part list switch'):
        return undo_switch_in(db, event_id, via=via, actor=actor)


def undo_switch_in(db, event_id, *, via, actor=None):
    """Restore what the switch of `event_id` changed, from its receipt, in one transaction; writes its own event (field
    `part_list_switch_undo`) and the `event_undo` row.

    "Exactly" holds as follows. Every row the switch updated or retired is put back column for column (quantity, missing, damaged,
    checked, retired_at, the figure's list columns), so the copy's live line set and figure set, their counts and flags, and the
    copy's source, version, fetched list, digest, pending job and completeness are the old ones, under the old row ids; a derived
    completeness is recomputed instead, since lines the switch did not touch may have been marked since. Rows the
    switch INSERTED cannot be deleted (a Take, allocation or check session may refer to them since); they are retired, so they are
    absent from every live read and a later switch back to that list re-activates them under the same id. `copy.updated_at` and
    `copy_figure.updated_at` are set to the undo's time, not restored.

    Refused (`SwitchUndoRefused`) when the event is not a switch, was undone already, or any row it touched differs from the
    receipt's after-state (any other change since: a Take, a check mark, a later switch not yet undone).

    Stand-ins the switch gave back return under their old ids and their stock rows are restored; a changed one refuses the undo.
    A loose row the switch created is archived; the undo is refused when a Take, a give or an allocation has used it since.

    `undo_switch` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'undo_switch_in', 'undo_switch()')
    event, receipt = merge._load_undoable(db, event_id, 'copy', FIELD, 'a part list switch', SwitchUndoRefused)
    copy_id, stamp = event['entity_id'], now()
    copy = _copy_row(db, copy_id)
    refuse_lent(db, copy_id, SwitchUndoRefused)

    def without_stamp(columns, row):
        return [v for c, v in zip(columns, row) if c != 'updated_at']

    c_cols = receipt['copy']['columns']
    if without_stamp(c_cols, _row(copy, c_cols)) != without_stamp(c_cols, receipt['copy']['after']):
        raise SwitchUndoRefused(f'copy {copy_id} changed after the switch')
    for table, key in (('copy_figure', 'figures'), ('copy_part', 'parts')):
        columns = receipt[key]['columns']
        for op, before, after in receipt[key]['ops']:
            row = db.execute(f'SELECT {", ".join(columns)} FROM main.{table} WHERE id=?', (after[0],)).fetchone()
            if row is None or without_stamp(columns, list(row)) != without_stamp(columns, after):
                raise SwitchUndoRefused(f'{table} row {after[0]} changed after the switch')
    given_back = receipt.get('stand_ins', {'columns': [], 'ops': []})      # a receipt from before #1697 has none
    _check_stand_ins(db, given_back)
    for op, before, after in receipt['figures']['ops']:
        if op == 'insert':
            db.execute('UPDATE main.copy_figure SET retired_at=?, updated_at=? WHERE id=?', (stamp, stamp, after[0]))
        else:
            _put_figure(db, {**dict(zip(receipt['figures']['columns'], before)), 'updated_at': stamp})
    for op, before, after in receipt['parts']['ops']:
        if op == 'insert':
            db.execute('UPDATE main.copy_part SET retired_at=? WHERE id=?', (stamp, after[0]))
        else:
            _put_line(db, dict(zip(receipt['parts']['columns'], before)))
    _restore_stand_ins(db, given_back)
    old = dict(zip(c_cols, receipt['copy']['before']))
    db.execute('''UPDATE main.copy SET inventory_source=?, inventory_version=?, fetched_inventory_id=?, inventory_digest=?,
                  materialised_at=?, inventory_pending=?, pending_job_id=?, completeness=?, updated_at=? WHERE id=?''',
               (old['inventory_source'], old['inventory_version'], old['fetched_inventory_id'], old['inventory_digest'],
                old['materialised_at'], old['inventory_pending'], old['pending_job_id'], old['completeness'], stamp, copy_id))
    if 'checked_by' in old:                             # a receipt from before the switch cleared the label has none
        db.execute('UPDATE main.copy SET checked_by=? WHERE id=?', (old['checked_by'], copy_id))
    store_derived_completeness(db, copy_id)             # lines the switch did not touch may have changed since: recompute
    remembered = receipt.get('preference')
    if remembered and remembered['old'] != remembered['new'] and preference_still_ours(db, copy['item_id'], remembered):
        restore_part_list_preference_in(db, copy['item_id'], remembered['old'], via=via, actor=actor)             # the switch's preference goes with it
    undo_id = Events(db, via, actor).write('copy', copy_id, UNDO_FIELD, new={'undoes': event_id, 'counts': receipt['counts']})
    db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event_id, undo_id))
    return {'event_id': undo_id, 'undoes': event_id, 'counts': receipt['counts']}


# ---------- preferences (design 4.3; issue #108, M.6c) ----------

class BadPreference(Store4Error):
    """The preference asked for is not one the schema or the catalogue allows."""


def remembered_choice(db, set_item_id, choice):
    """The `set_preference` a switch or Add to `choice` would remember: a Rebrickable version (None for the latest) or BrickLink. A fetched
    Rebrickable list (a set newer than the catalogue) cannot be remembered: `BadPreference`."""
    if choice.get('source') == 'bricklink':
        return {'source': 'bricklink', 'version': None}
    if choice.get('source') == 'rebrickable':
        newest = any(v['is_latest'] and v['version'] == choice.get('version') for v in _versions(db, set_item_id))
        return {'source': 'rebrickable', 'version': None if newest else choice.get('version')}
    raise BadPreference('this list cannot be remembered for new copies of the set')


def last_preference_event(db, set_item_id):
    """The id of the latest `set_preference` event of the set, None when it has none."""
    row = db.execute("SELECT max(id) FROM main.event WHERE entity_kind='set_preference' AND entity_id=?", (str(set_item_id),)).fetchone()
    return row[0]


def remember_part_list_preference_in(db, set_item_id, choice, *, via, actor=None):
    """`set_part_list_preference_in` that returns the record Undo and Cancel decide by: `{'old', 'new', 'event_id'}`, `event_id` the
    `set_preference` event it wrote (None when it was already that and wrote nothing)."""
    old, before = part_list_preference(db, set_item_id), last_preference_event(db, set_item_id)
    new = set_part_list_preference_in(db, set_item_id, choice, via=via, actor=actor, explicit=True)
    after = last_preference_event(db, set_item_id)
    return {'old': old, 'new': new, 'event_id': after if after != before else None}


def preference_still_ours(db, set_item_id, record):
    """Whether nobody has decided the set's preference since `record` (from `remember_part_list_preference_in`): the latest event is the
    one it wrote. A record from before the event id was kept falls back to comparing the value."""
    if 'event_id' in record:
        return record['event_id'] is not None and last_preference_event(db, set_item_id) == record['event_id']
    return part_list_preference(db, set_item_id) == record['new']


def restore_part_list_preference_in(db, set_item_id, stored, *, via, actor=None):
    """Put a stored preference (`{'source', 'version'}` or None) back as it was, for Undo and Cancel: it is not checked against today's
    catalogue (a version may have left it since), one `set_preference` event. Writes nothing when it already is that."""
    need_transaction(db, 'restore_part_list_preference_in')
    current = part_list_preference(db, set_item_id)
    if current == stored:
        return
    if stored is None:
        db.execute('DELETE FROM main.set_preference WHERE item_id=?', (set_item_id,))
    else:
        db.execute('INSERT OR REPLACE INTO main.set_preference(item_id, inventory_source, inventory_version, decided_at) VALUES(?, ?, ?, ?)',
                   (set_item_id, stored['source'], stored['version'], now()))
    Events(db, via, actor).write('set_preference', set_item_id, 'preference', old=current, new=stored)


# The single reader of a set's part-list preference (crosscheck reads the table only for integrity): use it rather than selecting the row again.
def part_list_preference(db, set_item_id):
    """The set's own preference as `{'source', 'version'}`, None when it has none."""
    row = db.execute('SELECT inventory_source, inventory_version FROM main.set_preference WHERE item_id=?', (set_item_id,)).fetchone()
    return None if row is None else {'source': row['inventory_source'], 'version': row['inventory_version']}


def set_part_list_preference(db, set_item_id, choice, *, via, actor=None, explicit=False):
    """"Use this part list for new copies of this set": write (or, with `choice` None, clear) the set's `set_preference` in one
    transaction with one event (`set_preference`, the item id, field `preference`, old and new as `{'source', 'version'}`).
    `choice` is `{'source': 'bricklink'}` or `{'source': 'rebrickable', 'version': n or None}` (None = always the latest); a
    version the catalogue does not hold is refused. Setting what is already set writes nothing. Returns the new preference
    (None when cleared). The Add picker's preselection (`part_list_choices`) reads exactly this row."""
    with transaction(db, 'setting a part list preference'):
        return set_part_list_preference_in(db, set_item_id, choice, via=via, actor=actor, explicit=explicit)


def set_part_list_preference_in(db, set_item_id, choice, *, via, actor=None, explicit=False):
    """"Use this part list for new copies of this set": write (or, with `choice` None, clear) the set's `set_preference` in one
    transaction with one event (`set_preference`, the item id, field `preference`, old and new as `{'source', 'version'}`).
    `choice` is `{'source': 'bricklink'}` or `{'source': 'rebrickable', 'version': n or None}` (None = always the latest); a
    version the catalogue does not hold is refused. Setting what is already set writes nothing. Returns the new preference
    (None when cleared). The Add picker's preselection (`part_list_choices`) reads exactly this row. `explicit` is a person's own decision
    (the sheet, Add, the command): it is always recorded, an event with old == new when the value did not change, so a later Undo or Cancel
    can tell it was decided again.

    `set_part_list_preference` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'set_part_list_preference_in', 'set_part_list_preference()')
    if choice is not None:
        if is_custom(db, set_item_id):
            raise BadPreference(REFUSED['choice'])
        source, version = choice.get('source'), choice.get('version')
        if source not in ('rebrickable', 'bricklink') or (source == 'bricklink' and version is not None):
            raise BadPreference(f'{choice!r} is not a part list preference: a Rebrickable version (or the latest) or BrickLink')
        if source == 'rebrickable' and version is not None and (isinstance(version, bool) or not isinstance(version, int)
                                                                or not any(v['version'] == version for v in _versions(db, set_item_id))):
            raise BadPreference(f'the catalogue has no version {version!r} of set {set_item_id}')
        new = {'source': source, 'version': version}
    else:
        new = None

    identity.project(db, set_item_id)
    kind = db.execute('SELECT kind FROM main.item WHERE id=?', (set_item_id,)).fetchone()['kind']
    if kind != 'set':
        raise BadPreference(f'item {set_item_id} is not a set')
    old = part_list_preference(db, set_item_id)
    if old == new and not explicit:
        return new
    if new is None:
        db.execute('DELETE FROM main.set_preference WHERE item_id=?', (set_item_id,))
    else:
        db.execute('INSERT OR REPLACE INTO main.set_preference(item_id, inventory_source, inventory_version, decided_at) VALUES(?, ?, ?, ?)',
                   (set_item_id, new['source'], new['version'], now()))
    Events(db, via, actor).write('set_preference', set_item_id, 'preference', old=old, new=new)
    return new


def set_prefer_bricklink(db, enabled, *, via, actor=None):
    """The global switch `setting prefer_bricklink_inventory` (Q13): `'true'` when enabled, no row when not. One event (`setting`,
    the key, field `value`). It only takes effect with a BrickLink key, as the picker applies it. Returns whether it is on."""
    with transaction(db, 'setting the BrickLink preference'):
        return set_prefer_bricklink_in(db, enabled, via=via, actor=actor)


def set_prefer_bricklink_in(db, enabled, *, via, actor=None):
    """The global switch `setting prefer_bricklink_inventory` (Q13): `'true'` when enabled, no row when not. One event (`setting`,
    the key, field `value`). It only takes effect with a BrickLink key, as the picker applies it. Returns whether it is on.

    `set_prefer_bricklink` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'set_prefer_bricklink_in', 'set_prefer_bricklink()')
    key, new = 'prefer_bricklink_inventory', 'true' if enabled else None

    row = db.execute('SELECT value FROM main.setting WHERE key=?', (key,)).fetchone()
    old = row['value'] if row else None
    if old == new:
        return bool(enabled)
    if new is None:
        db.execute('DELETE FROM main.setting WHERE key=?', (key,))
    else:
        db.execute('INSERT OR REPLACE INTO main.setting(key, value) VALUES(?, ?)', (key, new))
    Events(db, via, actor).write('setting', key, 'value', old=old, new=new)
    return bool(enabled)


# ---------- "part list changed" (design 4.4 last paragraph, 4.2; issue #108, M.6d) ----------

CHANGED, GONE, OFFERED, NEWER = 'changed', 'gone', 'offered', 'newer_list'


def _current_choice(source, version):
    """The choice that re-takes the copy's own list (and every figure's list, `build_target` reads them afresh)."""
    if source == 'rebrickable':
        return {'source': 'rebrickable', 'version': version}
    return {'source': source} if source in ('bricklink', 'rebrickable_api') else None


def _adopted_join(owner, fetched):
    """The catalogue list an acquired Rebrickable list is compared with: the version the reply named when the catalogue has it
    live, else the catalogue's latest. `owner` is the alias of the row holding the item id, `fetched` that of fetched_inventory."""
    return (f'JOIN catalogue.inventory i ON i.id = COALESCE('
            f'(SELECT id FROM catalogue.inventory WHERE item_id={owner}.item_id AND version={fetched}.provider_version AND retired_at IS NULL), '
            f'(SELECT id FROM catalogue.inventory WHERE item_id={owner}.item_id AND is_latest=1 AND retired_at IS NULL))')


# The single place for "a live rebrickable copy whose list differs from the catalogue" (aliases c = main.copy, i = catalogue.inventory;
# reconcile._inventory_report is the third reader, per row and over three tables): use these rather than writing a copy.
SAME_LIST_VERSION = 'i.item_id=c.item_id AND i.version=c.inventory_version'
LIVE_REBRICKABLE_COPY = "c.archived_at IS NULL AND c.inventory_source='rebrickable'"
LIST_DIGEST_DIFFERS = 'i.digest IS NOT c.inventory_digest'
# A custom set's list is its own: its copies, figure lines included, are never "changed".
NOT_A_CUSTOM_COPY = 'NOT EXISTS(SELECT 1 FROM main.custom_item cu WHERE cu.item_id=c.item_id)'


def part_list_changes(db, copy_id=None):
    """Which live copies, and which figure lines of them, carry a part list that no longer matches (read-only; nothing switches,
    design 4.4: "Nothing switches without the user"). One SQL pass per case, joined to the catalogue, so it is cheap after a
    re-download whatever the number of copies; `copy_id` narrows it to one copy.

    Returns a list of entries (ordered by copy, set line before figure lines), each a dict:
    `copy_id`, `item_id` (the set), `figure_item_id`/`figure_id` (None for the set's own list), `kind`, `source`, `version`,
    `fetched_inventory_id` (what the line carries now), `current_digest`, `catalogue_digest` (the list it would move to; None for
    `gone`), `choice` (pass it to `preview_switch` / `switch_part_list`; None when no automatic choice exists) and `pending`.

    - `changed`: a `rebrickable` copy whose digest differs from the catalogue's for the same `(set, version)`; a figure line
      whose figure's latest catalogue list is another version or digest, or a `none` figure line whose figure now has a list.
      Choice: the copy's own list again, which re-takes the figure lists too.
    - `gone`: that version is no longer in the catalogue (missing or retired). `choice` is None: a screen shows "this part list
      is no longer available" and sends the user to the picker (`part_list_choices`), a switch that carries the checks over.
    - `offered` (4.2): a `rebrickable_api` copy or figure line whose item the catalogue now has (a dump adopted it) with a
      different digest. Choice: the catalogue's version of the set (a figure line: the copy's own choice, which takes the
      figure's catalogue list). The same digest is not reported: the copy simply keeps its fetched list.
    - `newer_list`: a `bricklink` copy whose set has a newer fetched BrickLink list (`is_latest` moved) with another digest.
      Choice: BrickLink again, i.e. the latest fetched list; `newer_fetched_inventory_id` names it. Needs no catalogue.

    A figure line's `choice` is the copy's current choice; it is None when the copy's own list is `gone` (the picker first), or
    the copy is `migrated`/`none`."""
    out = []
    where = 'AND c.id=?' if copy_id else ''
    args = (copy_id,) if copy_id else ()

    def add(row, kind, source, choice, catalogue_digest, version=None, fetched=None, figure=False):
        out.append({'copy_id': row['copy_id'], 'item_id': row['set_item'], 'figure_item_id': row['item_id'] if figure else None,
                    'figure_id': row['id'] if figure else None, 'kind': kind, 'source': source, 'version': version,
                    'fetched_inventory_id': fetched, 'current_digest': row['digest'], 'catalogue_digest': catalogue_digest,
                    'choice': choice, 'pending': row['pending']})

    if has_catalogue(db):
        cols = 'c.id AS copy_id, c.item_id AS set_item, c.inventory_pending AS pending'
        for r in db.execute(f"""SELECT {cols}, c.item_id AS item_id, c.id AS id, c.inventory_version AS version,
                                c.inventory_digest AS digest, i.digest AS cat, i.id IS NULL OR i.retired_at IS NOT NULL AS gone
                                FROM main.copy c LEFT JOIN catalogue.inventory i ON {SAME_LIST_VERSION}
                                WHERE {LIVE_REBRICKABLE_COPY} {where}
                                AND (i.id IS NULL OR i.retired_at IS NOT NULL OR {LIST_DIGEST_DIFFERS})""", args):
            if r['gone']:
                add(r, GONE, 'rebrickable', None, None, version=r['version'])
            else:
                add(r, CHANGED, 'rebrickable', _current_choice('rebrickable', r['version']), r['cat'], version=r['version'])
        for r in db.execute(f"""SELECT {cols}, c.item_id AS item_id, c.id AS id, c.fetched_inventory_id AS fetched,
                                c.inventory_digest AS digest, i.digest AS cat, i.version AS cat_version
                                FROM main.copy c JOIN main.fetched_inventory f ON f.id=c.fetched_inventory_id
                                {_adopted_join('c', 'f')}
                                WHERE c.archived_at IS NULL AND c.inventory_source='rebrickable_api' {where}
                                AND i.digest IS NOT c.inventory_digest""", args):
            add(r, OFFERED, 'rebrickable_api', {'source': 'rebrickable', 'version': r['cat_version']}, r['cat'], fetched=r['fetched'])
        figure_cols = 'c.id AS copy_id, c.item_id AS set_item, c.inventory_pending AS pending, cf.item_id AS item_id, cf.id AS id'
        # A figure line always carries its figure's LATEST catalogue list (4.5), so it is compared with that one: a new version,
        # a changed digest, or a figure that had no list ('none') and now has one are all "changed".
        for r in db.execute(f"""SELECT {figure_cols}, cf.inventory_version AS version, cf.inventory_digest AS digest, i.digest AS cat,
                                i.id IS NULL AS gone, c.inventory_source AS cs, c.inventory_version AS cv
                                FROM main.copy_figure cf JOIN main.copy c ON c.id=cf.copy_id
                                LEFT JOIN catalogue.inventory i ON i.item_id=cf.item_id AND i.is_latest=1 AND i.retired_at IS NULL
                                WHERE c.archived_at IS NULL AND cf.retired_at IS NULL AND {NOT_A_CUSTOM_COPY} {where}
                                AND ((cf.inventory_source='rebrickable' AND (i.id IS NULL OR i.version IS NOT cf.inventory_version
                                                                             OR i.digest IS NOT cf.inventory_digest))
                                     OR (cf.inventory_source='none' AND i.id IS NOT NULL))""", args):
            choice = _current_choice(r['cs'], r['cv'])
            if r['gone']:
                add(r, GONE, 'rebrickable', choice, None, version=r['version'], figure=True)
            else:
                add(r, CHANGED, 'rebrickable', choice, r['cat'], version=r['version'], figure=True)
        for r in db.execute(f"""SELECT {figure_cols}, cf.fetched_inventory_id AS fetched, cf.inventory_digest AS digest, i.digest AS cat,
                                c.inventory_source AS cs, c.inventory_version AS cv
                                FROM main.copy_figure cf JOIN main.copy c ON c.id=cf.copy_id
                                JOIN catalogue.inventory i ON i.item_id=cf.item_id AND i.is_latest=1 AND i.retired_at IS NULL
                                                                     -- a figure takes its latest list (4.5), not the reply's version
                                WHERE c.archived_at IS NULL AND cf.retired_at IS NULL AND cf.inventory_source='rebrickable_api'
                                AND {NOT_A_CUSTOM_COPY} {where}
                                AND i.digest IS NOT cf.inventory_digest""", args):
            add(r, OFFERED, 'rebrickable_api', _current_choice(r['cs'], r['cv']), r['cat'], fetched=r['fetched'], figure=True)
    for r in db.execute(f"""SELECT c.id AS copy_id, c.item_id AS set_item, c.item_id AS item_id, c.id AS id, c.inventory_pending AS pending,
                            c.inventory_digest AS digest, c.fetched_inventory_id AS fetched, l.id AS newer, l.digest AS cat
                            FROM main.copy c JOIN main.fetched_inventory l ON l.item_id=c.item_id AND l.source='bricklink' AND l.is_latest=1
                            WHERE c.archived_at IS NULL AND c.inventory_source='bricklink' AND l.id != c.fetched_inventory_id
                            AND l.digest != c.inventory_digest {where}""", args):
        add(r, NEWER, 'bricklink', {'source': 'bricklink'}, r['cat'], fetched=r['fetched'])
        out[-1]['newer_fetched_inventory_id'] = r['newer']
    gone = {e['copy_id'] for e in out if e['kind'] == GONE and e['figure_id'] is None}
    for e in out:
        if e['figure_id'] is not None and e['copy_id'] in gone:
            e['choice'] = None
    out.sort(key=lambda e: (e['copy_id'], e['figure_id'] is not None, e['figure_item_id'] or 0))
    return out


def summarise_changes(changes):
    """`{'copies': n, 'entries': n, 'gone': copies whose list is gone, 'by_kind': {...}}` for a status line."""
    kinds = {}
    for e in changes:
        kinds[e['kind']] = kinds.get(e['kind'], 0) + 1
    return {'copies': len({e['copy_id'] for e in changes}), 'entries': len(changes),
            'gone': len({e['copy_id'] for e in changes if e['kind'] == GONE}), 'by_kind': kinds}
