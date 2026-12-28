"""One Rebrickable, Brickset or Brick Owl run (#519, #520, #522): the choices of step 2, the plans a run reads, the merged preview and the stages it applies.

A run is not new sync logic. It reads the plans that already exist (`sync.plan_pull` with its Lost Parts and list-name sections,
`sync.plan_send`, `part_lists.plan`, `lost_parts_send.plan`), merges their rows into one row per set with the choices that row has, and
applies the chosen rows through the same applies, one stage after the other: the pull (sets, wishes, Lost Parts in, list names), the part
lists, the sends, the Lost Parts out. The run record is a plan file (`direction='run'`, 24 hours like every plan); it keeps the ids of the
plans it read, the sets picked, and what each stage did, because `lost_parts_send.apply` keeps no progress of its own.

A run takes its site from its own record (`run['source']`); every other function takes `source`, Rebrickable when left out. Brickset has
owned and wanted sets with counts only: no lists, part lists or Lost Parts, so those stages never run for it. The same holds for Brick Owl,
which links one of its wishlists too (`wishlist_id`) and gets one send per row, not per set number.

Choices are kept without a schema change: the link (`sync.link`), the setting the Lost Parts pull rule already uses, the two settings of the
Lost Parts send (`lost_parts_send.KEY`, `RULE_KEY`) and `DIRECTIONS_KEY` here.
"""
import json
import logging
import re
import sqlite3
from uuid import uuid4

from .. import errors, wishlists
from ..admin import audit
from ..sources.base import KeyRejected, RemoteBudgetExceeded, SourceError, WaitingForBudget, now
from ..transaction import transaction
from .. import sync
from . import adapters, brickowl_lots, brickset_fields, lost_parts, lost_parts_send, part_lists, removal, set_fields
from .brickset_fields import _put_setting, _setting_row

INTERRUPTED_MESSAGE = 'Interrupted: check what was sent and run again.'     # the message of a stage a restart cut off (`run_job`, `retry_send`)
SOURCE = 'rebrickable'
SOURCES = ('rebrickable', 'brickset', 'brickowl')
DIRECTIONS_KEY = 'rebrickable_sync_directions'
DIRECTIONS_KEYS = {'rebrickable': DIRECTIONS_KEY, 'brickset': 'brickset_sync_directions', 'brickowl': 'brickowl_sync_directions'}
SEGMENTS = {'owned': ('into', 'both', 'to', 'off'), 'wishlist': ('into', 'both', 'to', 'off'), 'parts': ('into', 'off'), 'lost': ('into', 'both', 'to', 'off')}
SEGMENT_LABELS = {'into': 'Into Brick Work', 'both': 'Both ways', 'to': 'To Rebrickable', 'off': 'Off', 'check': 'Check only'}
FIGURES = ('check', 'off')       # frame 20 (#798): the minifigures are a check and nothing more; remembered in the directions setting, default on
SEGMENT_LABELS_BY = {'rebrickable': SEGMENT_LABELS, 'brickset': dict(SEGMENT_LABELS, to='To Brickset'), 'brickowl': dict(SEGMENT_LABELS, to='To Brick Owl')}
MODE_LABELS = (('all', 'All linked'), ('list', 'By list'), ('theme', 'By theme'), ('year', 'By year'), ('one', 'One by one'))
MODES = tuple(m for m, _ in MODE_LABELS)
_NO_LISTS = tuple(m for m in MODE_LABELS if m[0] != 'list')      # Brickset and Brick Owl have no set lists to pick by
MODE_LABELS_BY = {'rebrickable': MODE_LABELS, 'brickset': _NO_LISTS, 'brickowl': _NO_LISTS}
def segments():
    """`SEGMENTS` as offered now: without a way out for Lost Parts while their send is locked."""
    return dict(SEGMENTS, lost=('into', 'off')) if lost_parts_send.SEND_LOCKED else SEGMENTS


KINDS_BY = {'rebrickable': tuple(SEGMENTS), 'brickset': ('owned', 'wishlist'), 'brickowl': ('owned', 'wishlist')}       # the kinds of data each site has a direction for
LIST_WORDS = {'rename': 'Rename it', 'keep': 'Keep', 'drop': 'Drop the name', 'skip': 'Skip'}
LOG = logging.getLogger(__name__)
FAILURES = (errors.BrickWorkError, ValueError, SourceError, sqlite3.Error)
MINIFIG_ERROR = 'Minifigures were not read: Brickset did not answer'
MINIFIG_PARTIAL = 'Minifigures were read only in part: Remove and Fewer are not offered this run'
NONE_SENT = 'No Lost Part was sent.'
NOT_AVAILABLE = 'Not sent: sending Lost Parts is not available in this version.'
NOT_LOOKED_UP = dict(budget='the daily budget is used up, so it was not looked up. Start a new run later.',
                     key='Rebrickable rejected the key, so it was not looked up. Check the key and start a new run.',
                     limit='not looked up yet. Start a new run to go on.')


class _NotAsked(Exception):
    """No further page of a set part list is asked for in this run."""


class LookupsPaused(SourceError):
    """A start that ran out of the day's budget while it looked up Brick Owl ids (#522). Not a failure: what it got is kept, and the next Run
    continues. The page shows `str()` of it as a notice. A number Brick Owl did not answer does not raise it: the run goes on without that row."""


# Choices of step 2 ----------------------------------------------------------------------------------------------------

def link_value(db, source=SOURCE):
    return sync._setting(db, source, 'link', {})


def directions(db, source=SOURCE):
    """The direction of each kind of data: owned sets, the wishlist, loose stock, Lost Parts. Lost Parts come from the two switches that
    already exist (the pull's `lost_parts`, the send's setting); the others are remembered here, defaulting to what a plain sync did before
    (sets and wishes both ways) and to Into Brick Work for loose stock once a part list is chosen."""
    try:
        saved = json.loads(_setting_row(db, DIRECTIONS_KEYS[source]) or '{}')
    except ValueError:
        saved = {}
    if source != SOURCE:           # owned and wanted sets only: loose stock and Lost Parts are Rebrickable's
        return dict({kind: saved.get(kind) if saved.get(kind) in SEGMENTS[kind] else 'both' for kind in KINDS_BY[source]}, parts='off', lost='off')
    link = link_value(db)
    out = {}
    for kind, default in (('owned', 'both'), ('wishlist', 'both'), ('parts', 'into' if link.get('part_lists') else 'off')):
        out[kind] = saved.get(kind) if saved.get(kind) in SEGMENTS[kind] else default
    out['figures'] = saved.get('figures') if saved.get('figures') in FIGURES else 'check'
    into, out_ = sync.lost_parts_on(db, SOURCE), lost_parts_send.enabled(db)
    out['lost'] = 'both' if into and out_ else 'into' if into else 'to' if out_ else 'off'
    return out


def save_choices(db, form, source=SOURCE):
    """Save step 2 in one transaction. `form` holds the checked values: `owned_dir`, `wishlist_dir`, `parts_dir`, `lost_dir`, `owned`
    (list ids), `wishlist`, `send_to`, `wish_list`, `part_lists`, `lost_rule`, `send_rule`, `keep_list_names`. A value that does not fit
    raises ValidationFailed and nothing is saved."""
    # new branches go into the helpers, not back into this body
    if source != SOURCE:
        return _save_sets_choices(db, form, source)
    _check_choices(form)
    lost = form['lost_dir']
    with transaction(db):
        before = dict(directions=_setting_row(db, DIRECTIONS_KEY))
        stored = link_value(db)
        stored_names = _saved_names(db)
        names = dict(form.get('names') or {})
        if form.get('keep_set_links'):       # the set lists could not be read, so the form carried none: those links and their names stay
            form.update(owned=stored.get('owned') or [], wishlist=stored.get('wishlist'), send_to=stored.get('send_to'))
            names = _kept_names(names, stored_names, 'set:')
        if form.get('keep_part_links'):      # the same for the part lists
            form.update(part_lists=stored.get('part_lists') or [])
            names = _kept_names(names, stored_names, 'part:')
        form['names'] = names
        sync.link(db, SOURCE, dict(wish_list=form['wish_list'], owned=form['owned'], wishlist=form['wishlist'], send_to=form['send_to'],
                                   part_lists=form['part_lists'], lost_parts=lost in ('into', 'both'), keep_list_names=bool(form['keep_list_names'])))
        from ..admin import patch_settings
        patch_settings(db, {'rebrickable_lost_parts_rule': form['lost_rule'], 'rebrickable_lost_parts_send': lost in ('to', 'both'),
                            'rebrickable_lost_parts_send_rule': form['send_rule']})
        names = {k: v for k, v in (form.get('names') or {}).items() if isinstance(k, str) and isinstance(v, str)}
        figures = form.get('figures_dir') or directions(db)['figures']       # a form without the field (the API's) keeps what was chosen
        if figures not in FIGURES:
            raise errors.ValidationFailed('Choose Check only or Off for minifigures')
        saved = json.dumps(dict({k: form[k + '_dir'] for k in ('owned', 'wishlist', 'parts')}, figures=figures, names=names), sort_keys=True)
        _put_setting(db, DIRECTIONS_KEY, saved)
        audit(db, 'sync:' + SOURCE, 'choices', before, dict(directions=saved, send_rule=form['send_rule'], lost=lost))
    return directions(db)


def _check_choices(form):
    """The checks of step 2 before the transaction opens; single place, use it rather than writing a copy."""
    if lost_parts_send.SEND_LOCKED and form.get('lost_dir') in ('to', 'both'):
        raise errors.ValidationFailed(lost_parts_send.LOCKED_MESSAGE)
    for kind in SEGMENTS:
        if form.get(kind + '_dir') not in segments()[kind]:
            raise errors.ValidationFailed('Choose a direction for ' + kind)
    try:
        lost_parts.valid_rule(form['lost_rule'])
        lost_parts_send.valid_rule(form['send_rule'])
    except ValueError as exc:
        raise errors.ValidationFailed(str(exc)) from None


def _kept_names(names, stored_names, prefix):
    """`names` with the stored names under `prefix` in place of the posted ones; single place, use it rather than writing a copy."""
    return {**{k: v for k, v in names.items() if not k.startswith(prefix)}, **{k: v for k, v in stored_names.items() if k.startswith(prefix)}}


def _brickset_dirs(db, form, parsed):
    """The directions of owned and wanted sets from the posted fields and `sets_dir`; single place, use it rather than writing a copy."""
    stored = directions(db, 'brickset')
    posted, was = form.get('sets_dir'), form.get('sets_dir_was') or ''
    if (posted is not None and posted not in SEGMENTS['owned']) or (was and was not in SEGMENTS['owned']):      # the stored `was` gets the check `posted` gets (#1233)
        raise errors.ValidationFailed('Choose a direction for sets')
    changed = posted is not None and posted != was
    dirs = {}
    for kind, key in (('owned', 'owned'), ('wishlist', 'wanted')):
        if not parsed['fields'][key]:
            dirs[kind] = 'off'                       # unticked: only this kind is off
        elif changed:
            dirs[kind] = posted
        elif stored[kind] != 'off':
            dirs[kind] = stored[kind]                 # untouched: what was stored stays, even when the two kinds differ
        else:                                         # ticked again after being off
            dirs[kind] = posted if posted not in (None, 'off') else was if was not in ('', 'off') else 'both'
    return dirs


def _link_options(source, form):
    """The options sent to the link of a site with owned and wanted sets; single place, use it rather than writing a copy."""
    if source != 'brickowl':
        options = dict(wish_list=form.get('wish_list') or 'default')
    elif 'wishlists' in form:
        options = dict(wishlists=form['wishlists'])
    elif 'wishlist_id' in form:
        options = dict(wish_list=form.get('wish_list') or 'default', wishlist_id=form['wishlist_id'] or None)
    else:
        options = {}
    if source == 'brickowl' and form.get('currency'):      # the chosen price currency, kept on the link even without a wishlist field
        options['currency'] = form['currency']
    if source == 'brickowl' and 'unmatched' in form:      # #522 slice 6: ask about unplaced lots in the preview, or always skip them
        options['unmatched'] = form['unmatched']
    if source == 'brickowl' and 'loose' in form:      # #522 slice 7a: Everything else comes in as loose stock
        options['loose'] = form['loose']      # link() accepts only a bool
    return options


def _sets_dirs(db, form, source, parsed):
    """The directions `_save_sets_choices` stores: from the posted fields, else the stored ones; single place, use it rather than writing a copy."""
    if source == 'brickset' and parsed is not None:
        return _brickset_dirs(db, form, parsed)
    if source == 'brickset' and all(form.get(kind + '_dir') is None for kind in KINDS_BY[source]):
        stored = directions(db, source)
        return {kind: stored[kind] for kind in KINDS_BY[source]}
    for kind in KINDS_BY[source]:
        if form.get(kind + '_dir') not in SEGMENTS[kind]:
            raise errors.ValidationFailed('Choose a direction for ' + kind)
    return {kind: form.get(kind + '_dir') for kind in KINDS_BY[source]}


def _save_sets_choices(db, form, source):
    """Step 2 of a site with owned and wanted sets only: `owned_dir`, `wishlist_dir`, `wish_list` (the Brick Work wishlist that takes the wanted
    sets) and, for Brick Owl, the wishlists there: `wishlists` (the linked pairs `{wish_list, wishlist_id}`, several) or the older `wish_list` with
    `wishlist_id`. Only one of the two forms is sent to the link; with neither the stored link stays (the wishlists could not be read). Brick Owl also
    keeps `unmatched` ('ask' or 'skip'), and Brickset which fields go each way. One transaction."""
    # new branches go into the helpers, not back into this body
    parsed = brickset_fields.parse(form) if source == 'brickset' and 'fields' in form else None
    with transaction(db):      # the stored directions are read here, in the save's own transaction (BEGIN IMMEDIATE): a stale write-back waits and reads the newer value (#1233)
        dirs = _sets_dirs(db, form, source, parsed)
        before = dict(directions=_setting_row(db, DIRECTIONS_KEYS[source]))
        sync.link(db, source, _link_options(source, form))
        if source == 'brickowl' and form.get('wishlist_names'):      # the Brick Owl names of the linked wishlists, kept in the same transaction as the link
            sync.remember_wishlist_names(db, source, form['wishlist_names'])
        saved = json.dumps({k: dirs[k] for k in KINDS_BY[source]}, sort_keys=True)
        _put_setting(db, DIRECTIONS_KEYS[source], saved)
        after = dict(directions=saved)
        if parsed is not None:
            brickset_fields.save(db, parsed)
            after['fields'] = parsed
        audit(db, 'sync:' + source, 'choices', before, after)
    return directions(db, source)


def _saved_names(db):
    try:
        return json.loads(_setting_row(db, DIRECTIONS_KEY) or '{}').get('names') or {}
    except ValueError:
        return {}


def lost_labels(db):
    """The two Lost Parts rules as the page names them: `(pull rule label, send rule label)`."""
    return lost_parts.RULE_LABELS[lost_parts.rule(db)], dict((v, l) for v, l, _ in lost_parts_send.RULES)[lost_parts_send.send_rule(db)]


def _sets_what_syncs(db, source):
    link = link_value(db, source)
    d = directions(db, source)
    labels = SEGMENT_LABELS_BY[source]
    ch = brickset_fields.effective(db) if source == 'brickset' else None
    wish_lists = {w['id']: w['name'] for w in wishlists.listing(db)}
    rows = []
    if d['owned'] != 'off':
        rows.append(dict(what='Owned sets', direction=labels[d['owned']], linked=brickset_fields.owned_linked(ch, d['owned']) if ch is not None else 'Quantity owned'))
    if d['wishlist'] != 'off':
        linked = 'Quantity wanted ↔ wishlist ' + wish_lists.get(link.get('wish_list') or 'default', 'Wanted')
        if source == 'brickowl':
            pairs = sync.pairs(link)
            if not pairs:      # nothing is read or sent without one
                linked = 'No Brick Owl wishlist linked'
            elif len(pairs) > 1:
                linked = f'{len(pairs)} wishlists: ' + ', '.join(wish_lists.get(p['wish_list'], p['wish_list']) for p in pairs)
        elif ch is not None:
            linked = brickset_fields.wanted_linked(ch, wish_lists.get(link.get('wish_list') or 'default', 'Wanted'), d['wishlist'])
        rows.append(dict(what='Wanted sets', direction=labels[d['wishlist']], linked=linked))
    if ch is not None and ch['minifigs'] != 'off':
        rows.append(dict(what='Minifigures', direction=labels[ch['minifigs']], linked=brickset_fields.minifigs_linked(ch)))
    if source == 'brickowl' and d['owned'] != 'off' and brickowl_lots.switch(db):      # #522 slice 7a: the lots other than sets
        rows.append(dict(what='Loose parts, minifigures and minibuilds',
                         direction=labels['into'] if d['owned'] == 'into' else brickowl_lots.PULLED_ONLY, linked='Into one lot, "Brick Owl collection"'))
    return rows


def what_syncs(db, source=SOURCE):
    """The rows of the What syncs table of the page at rest, from what is stored: no call to the site."""
    if source != SOURCE:
        return _sets_what_syncs(db, source)
    from ...store4 import origins
    link = link_value(db)
    d = directions(db)
    recorded = {k: v for k, (v, _) in origins.lists_of(db, SOURCE).items()}       # names a pull recorded come first, then those step 2 showed
    saved = _saved_names(db)
    set_name = lambda i: recorded.get(str(i)) or saved.get('set:' + str(i)) or f'List {i}'     # noqa: E731
    part_name = lambda i: recorded.get('part:' + str(i)) or saved.get('part:' + str(i)) or f'List {i}'     # noqa: E731
    owned = link.get('owned') or []
    wish_lists = {w['id']: w['name'] for w in wishlists.listing(db)}
    into, sent = lost_labels(db)
    rows = []
    if d['owned'] != 'off':
        rows.append(dict(what='Owned sets', direction=SEGMENT_LABELS[d['owned']],
                         linked=(f"{len(owned)} set {'list' if len(owned) == 1 else 'lists'}: " + ', '.join(set_name(i) for i in owned)) if owned
                         else 'Every set list except the wishlist list'))
    if d['wishlist'] != 'off':
        rows.append(dict(what='Wishlist', direction=SEGMENT_LABELS[d['wishlist']],
                         linked=('Rebrickable ' + set_name(link['wishlist']) + ' ↔ wishlist ' + wish_lists.get(link.get('wish_list') or 'default', 'Wanted'))
                         if link.get('wishlist') else 'No wishlist list linked'))
    parts = link.get('part_lists') or []
    if d['parts'] != 'off' and parts:
        rows.append(dict(what='Loose stock', direction=SEGMENT_LABELS['into'],
                         linked=f"{len(parts)} part {'list' if len(parts) == 1 else 'lists'}: " + ', '.join(part_name(i) for i in parts)))
    if d['lost'] != 'off':
        rule = into if d['lost'] == 'into' else sent if d['lost'] == 'to' else f'{into} in, {sent} out'
        rows.append(dict(what='Lost Parts', direction=SEGMENT_LABELS[d['lost']], linked='Rule: ' + rule))
    if d['figures'] != 'off':
        rows.append(dict(what='Minifigures', direction=SEGMENT_LABELS[d['figures']], linked='Compared with your copies of the picked sets'))
    return rows


# Planning -------------------------------------------------------------------------------------------------------------

def _facts(db, item_ids):
    """`{item id: (theme, year)}` from the collection's row, else the catalogue's."""
    selects = dict(main='SELECT id, theme_name AS theme, year FROM main.item WHERE id IN (SELECT value FROM json_each(?))',
                   catalogue='SELECT i.id, t.name AS theme, i.year FROM catalogue.item i LEFT JOIN catalogue.theme t ON t.id=i.theme_id '
                             'WHERE i.id IN (SELECT value FROM json_each(?))')
    return {i: (r['theme'], r['year']) for i, r in sync._item_rows(db, item_ids, selects).items()}


def _over_one_copy(db, rows):
    """A Lost Parts row sums the missing marks of every copy of the set, but the pull side rejects a count above one copy's line. Such a row is
    marked not sent, with the reason (the planner's own check sums the copies' lines too, so it cannot see this)."""
    for row in rows:
        open_row = row.get('tickable') or row.get('reason') == lost_parts_send.UNKNOWN_ID      # an unknown id is looked up only for a row this does not block
        if row['state'] not in ('add', 'change') or not open_row or len(row.get('copies') or ()) < 2:
            continue
        item = sync.translate(db, [row['set_no']]).get(row['set_no'])
        held = lost_parts._copies(db, [item]).get(item, []) if item else []
        key = (row['part_no'], str(row['color_id']), bool(row['is_spare']))
        lines = [max((l['quantity'] for l in lost_parts._lines(db, c['id'])[1].get(key, [])), default=0) for c in held]
        biggest = max(lines, default=0)
        if biggest and row['after'] > biggest:
            row.update(tickable=False, ticked=False,
                       reason=f"The copies together miss {row['after']}, but one copy's line holds {biggest}. Rebrickable takes one copy's count")


def _plan_lost(db, read):
    return lost_parts_send.plan(db, read, sync.translate, rule=lost_parts_send.send_rule(db), on=True)


def _look_up_inv_parts(db, client, read, planned):
    """Read the part list of each set with an add or change that lacks only the inventory part id, once per set, and plan once more with what
    they name. A run asks for at most `lost_parts_send.LOOKUP_CAP` pages, and a used-up budget or a refused key ends the requests too; kept
    pages are still read. The rows still unknown because of it say so."""
    unknown = [r for r in planned['rows'] if r['state'] in ('add', 'change') and r['reason'] == lost_parts_send.UNKNOWN_ID]
    if not unknown:
        return planned
    read['inv_parts'] = dict(read.get('inv_parts') or {})
    sets = sorted({r['set_no'] for r in unknown})
    left, why, asked = set(), None, 0

    def ask():      # runs before each page that is not kept: one request
        nonlocal why, asked
        if why is None and asked >= lost_parts_send.LOOKUP_CAP:
            why = NOT_LOOKED_UP['limit']
        if why:
            raise _NotAsked
        asked += 1
    for set_no in sets:
        try:
            found = lost_parts_send.inv_parts_of(client.set_parts(set_no, before_call=ask))
        except _NotAsked:
            left.add(set_no)
            continue
        except (WaitingForBudget, RemoteBudgetExceeded, KeyRejected) as exc:
            why = NOT_LOOKED_UP['key' if isinstance(exc, KeyRejected) else 'budget']
            left.add(set_no)
            continue
        except (SourceError, ValueError) as exc:
            LOG.warning('A set part list could not be read: %s', type(exc).__name__)
            continue
        read['inv_parts'].update({(set_no, *key): inv_id for key, inv_id in found.items()})
    planned = _plan_lost(db, read)
    _over_one_copy(db, planned['rows'])
    for row in planned['rows']:
        if row['set_no'] in left and row['reason'] == lost_parts_send.UNKNOWN_ID:
            row['reason'] = f'{lost_parts_send.UNKNOWN_ID}: {why}'
    return planned


def _lost_send(db, client):
    if not lost_parts_send.enabled(db):
        return None
    try:
        read = client.lost_parts()
    except SourceError as failure:
        read = sync._why(failure)
    planned = _plan_lost(db, read)
    _over_one_copy(db, planned['rows'])      # before the lookup, so none is spent on a row this blocks
    if isinstance(read, dict):
        planned = _look_up_inv_parts(db, client, read, planned)
    mapping = sync.translate(db, {r['set_no'] for r in planned['rows']})
    names = sync._names(db, [i for i in mapping.values() if i])
    for row in planned['rows']:
        row['item_id'] = mapping.get(row['set_no'])
        number, row['name'] = names.get(row['item_id']) or (None, None)
        row['number'] = number or row['set_no']
    return planned


def _unlisted_minifig_wishes(db, figures, wish_list, listed_items=None):
    """Live minifigure wishes of the linked wishlist whose item Brickset did not list. They go into `minifig_fields.rows` as not wanted and
    loose=0, so each gets an unticked Remove here row; `unlisted` keeps the loose comparison off (no Fewer row for a figure Brickset never
    listed). Being listed is by item and uses every number Brickset sent, not just the figures left after bad counts were dropped: a listed
    item is left to the normal rules, whatever its loose or wanted values were."""
    ids = [r[0] for r in db.execute(
        "SELECT DISTINCT item_id FROM main.wish WHERE kind='minifigure' AND wishlist_id=? AND archived_at IS NULL", (wish_list,))]
    if not ids:
        return {}
    numbers = sync.reverse(db, ids)
    listed = set(figures or ())
    listed_items = set(listed_items or ())
    return {item_id: dict(number=number, name='', loose=0, wanted=False, unlisted=True)
            for item_id, number in numbers.items() if number and number not in listed and item_id not in listed_items}


def _fields_wanted(source, ch, d, fetched, minifigs, minifig_error):
    """Whether a Brickset fields plan is worth building: Brickset only, something fetched or a minifig error, a ticked pull and a direction that comes in."""
    if source != 'brickset':
        return False
    if not minifig_error and ((fetched is None and minifigs is None) or not brickset_fields.any_pull(ch)):
        return False
    owned_in, wish_in = d['owned'] in ('into', 'both'), d['wishlist'] in ('into', 'both')
    return bool((owned_in or wish_in) or minifigs is not None or minifig_error)


def _refresh_flag_labels(db, http):
    """Read the Brickset flag names (the charged call, outside the write lock), store them and return them; None when the read or the storing of the labels failed. Single place, use it rather than writing a copy."""
    try:
        found = adapters.adapter(db, 'brickset', http).flag_labels()
        with transaction(db):
            brickset_fields.store_labels(db, found)
    except FAILURES as exc:
        LOG.warning('The Brickset flag labels could not be read: %s', type(exc).__name__)
        return None
    return found


def _fields_plan(db, source, d, link, fetched, http=None, minifigs=None, minifig_error=None, listed_items=None, minifig_complete=True):
    """Brickset only: the plan of the fields the person ticked (notes, flags, rating, priority) and minifigures read into Brick Work, from the fetches the run already made.
    None when nothing of them is ticked or nothing comes in. The flag labels cost one call, and only when a ticked flag is set on some set. A
    failed minifig read still makes a plan, so the Choose page can say why no minifig rows came in."""
    # New branches go into the helpers (_fields_wanted, _refresh_flag_labels), not back into this body.
    ch = brickset_fields.effective(db)
    if not _fields_wanted(source, ch, d, fetched, minifigs, minifig_error):
        return None
    wish_in = d['wishlist'] in ('into', 'both')
    remote_fields = brickset_fields.filtered(fetched[2].get('fields') or {}, ch, wish_in) if fetched is not None else {}
    labels = brickset_fields.labels(db)
    if any(e.get('flags') for e in remote_fields.values()):
        found = _refresh_flag_labels(db, http)
        if found is not None:
            labels = found
    ticked = set(ch['flags'])
    if minifigs is not None:
        if minifig_complete:
            minifigs = {**minifigs, **_unlisted_minifig_wishes(db, minifigs, link.get('wish_list') or 'default', listed_items)}
        else:
            minifigs = {k: dict(v, partial=True) for k, v in minifigs.items()}
    plan = set_fields.plan(db, remote_fields, {n: l for n, l in (labels or {}).items() if n in ticked}, wish_list=link.get('wish_list') or 'default',
                           minifigs=minifigs, minifig_error=minifig_error,
                           minifig_partial=MINIFIG_PARTIAL if minifigs is not None and not minifig_complete else None)
    return plan if (plan['rows'] or plan.get('minifig_unmatched') or minifig_error or plan.get('minifig_partial')) else None


def read_labels_once(db, http=None):
    """Brickset: read the flag names once when a flag is ticked and none were ever cached (the Choose page's POST, never its GET). Not fatal."""
    if brickset_fields.choices(db)['flags'] and brickset_fields.labels(db) is None:
        _refresh_flag_labels(db, http)


def _read_minifigs(db, source, http, ch):
    """Brickset minifigures when the choices pull them: `(read or None, error text or None, listed item ids)`. Single place, use it rather than writing a copy."""
    if source != 'brickset' or not brickset_fields.minifigs_pulled(ch):
        return None, None, set()
    try:
        read = adapters.adapter(db, source, http).minifig_fetch()
    except (WaitingForBudget, KeyRejected) as exc:
        LOG.warning('The Brickset minifigures could not be read: %s', type(exc).__name__)
        return None, _message(exc, source), set()
    except SourceError as exc:
        LOG.warning('The Brickset minifigures could not be read: %s', type(exc).__name__)
        return None, MINIFIG_ERROR, set()
    listed_items = set()
    if read is not None and read.get('listed_numbers'):
        listed_items = {item_id for item_id in sync.translate(db, read['listed_numbers'], kinds=('minifigure',)).values() if item_id}
    return read, None, listed_items


def start(db, *, http=None, source=SOURCE):
    """Read what the saved choices cover and save the run. Writes nothing to the collection. Raises what a read of the site raises.
    New branches go into its helpers (_read_minifigs, _fields_plan), not back into this body."""
    read_from = now().isoformat()   # before the reads; `created_at` is stamped after them and again when the run job starts
    d = directions(db, source)
    link = link_value(db, source)
    sets_in = d['owned'] in ('into', 'both') or d['wishlist'] in ('into', 'both')
    send_kinds = tuple(k for k, key in (('owned', 'owned'), ('wanted', 'wishlist')) if d[key] in ('to', 'both'))
    lost_in_on = d['lost'] in ('into', 'both')
    want_pull = sets_in or lost_in_on
    want_send = bool(send_kinds)
    ch = brickset_fields.effective(db) if source == 'brickset' else None
    presence = brickset_fields.presence(ch) if source == 'brickset' else ()
    lots_in = source == 'brickowl' and want_pull and brickowl_lots.wanted(db, d)      # #522 slice 7a: the lots read the collection reply the sets read
    brickset_fields_pulled = want_pull and source == 'brickset' and brickset_fields.any_pull(ch)
    if (want_pull and want_send) or lots_in or brickset_fields_pulled:
        fetched = sync._fetch(db, source, http)
    else:
        fetched = None
    minifig_read, minifig_error, listed_items = _read_minifigs(db, source, http, ch)
    if not want_pull:
        pull = None
    elif source == 'rebrickable':
        pull = sync.plan_pull(db, source, http=http, lost_parts_switch=lost_in_on, fetched=fetched)
    else:
        pull = sync.plan_pull(db, source, http=http, fetched=fetched, presence=presence)
    fields = None
    if want_pull or minifig_read is not None or minifig_error:
        minifigs = minifig_read['figures'] if minifig_read is not None else None
        minifig_complete = minifig_read.get('complete', True) if minifig_read is not None else True
        fields = _fields_plan(db, source, d, link, fetched, http=http, minifigs=minifigs, minifig_error=minifig_error,
                              listed_items=listed_items, minifig_complete=minifig_complete)
    send =sync.plan_send(db, source, http=http, kinds=send_kinds, fetched=fetched, presence=presence) if want_send else None
    lookups = ((send or {}).get('state') or {}).get('lookups')
    if lookups and lookups.get('budget', True):      # only the budget stops a start (a plan saved before the key existed was stopped by it); a
        # number Brick Owl did not answer leaves its row unsendable with the reason, so one number that never gets a 200 cannot hold every run
        raise LookupsPaused(f"Looked up {lookups['done']:,} of {lookups['total']:,} sets; the budget resets tomorrow, then Run continues.")
    parts = None
    if d['parts'] == 'into' and link.get('part_lists'):
        parts = part_lists.plan(db, http=http)
    elif lots_in:
        parts = brickowl_lots.plan(db, client=fetched[0], wishlist_in=d['wishlist'] in ('into', 'both'))
    lost_send = _lost_send(db, adapters.adapter(db, SOURCE, http)) if d['lost'] in ('to', 'both') else None
    run = dict(id=uuid4().hex, created_at=now().isoformat(), read_from=read_from, direction='run', source=source, directions=d,
               pull=pull and pull['id'], send=send and send['id'], parts=parts and parts['id'], fields=fields and fields['id'], lost_out=lost_send, picked=None, stages={})
    run['candidates'] = candidates(db, d, pull, send, lost_send, source, fields=fields)
    return sync._save_plan(db, run)


def load(db, run_id):
    """`(run, plans)`: the run record and the plans it read (`pull`, `send`, `parts`, `fields`; None where the run read none)."""
    run = sync.load_plan(db, run_id, 'run')
    return run, load_plans(db, run)


def load_plans(db, run):
    """The plans a run read (`pull`, `send`, `parts`, `fields`; None where it read none). A caller that may stop on the run record alone (applied, queued) loads the run first and these after."""
    return {name: (sync.load_plan(db, run[name]) if run.get(name) else None) for name in ('pull', 'send', 'parts', 'fields')}


def candidates(db, d, pull, send, lost_send, source=SOURCE, lists=None, fields=None):
    """One entry per set a run could touch (a row that differs, a Lost Parts set), for the pick step: item id, number, name, theme, year, lists."""
    found = {}

    def add(item_id, number, name, lists=()):
        if item_id is None:
            return
        entry = found.setdefault(item_id, dict(item_id=item_id, number=number, name=name, lists=[]))
        entry['lists'] = sorted(set(entry['lists']) | set(lists))
    for plan, ways in ((pull, ('into', 'both')), (send, ('to', 'both'))):
        for r in (plan or {}).get('rows', ()):
            if d['owned' if r['kind'] == 'owned' else 'wishlist'] in ways and _listed(r, lists):    # a kind that is Off in this direction, or a wishlist left out, is not a set this run touches
                add(r['item_id'], r['number'], r['name'], r.get('lists') or ())
    for r in (fields or {}).get('rows', ()):
        if not r['kind'].startswith('minifig') and d['owned' if r['table'] == 'copy' else 'wishlist'] in ('into', 'both'):
            add(r['item_id'], r['number'], r['name'])
    if d['lost'] in ('into', 'both'):
        for e in ((pull or {}).get('lost') or {}).get('sets', ()):
            add(e['item_id'], e.get('number'), e.get('name'))
    for r in (lost_send or {}).get('rows', ()):
        add(r.get('item_id'), r.get('number'), r.get('name'))
    for entry in found.values():
        entry['differs'] = True
    if source == SOURCE:
        _add_linked(db, d, pull, send, found)
    facts = _facts(db, list(found))
    for item_id, entry in found.items():
        entry['theme'], entry['year'] = facts.get(item_id, (None, None))
    return sorted(found.values(), key=lambda e: (str(e['number']), e['item_id']))


def _add_linked(db, d, pull, send, found):
    """Frame 21 (#798): the pick step lists every linked set, not only the sets with a difference. A linked set is an owned set that is on both
    sides (a copy here and a count there) with the same count: it is listed unticked (`differs` False), so a person can still pick it. Read from
    the plans' own remote counts and from this collection; no call to the site."""
    plan = pull or send
    if d['owned'] == 'off' or not plan:
        return
    remote = (plan.get('remote') or {}).get('owned') or {}
    mapping = sync._translate(db, plan['source'], set(remote))
    here = sync._here(db, (plan.get('link') or {}).get('wish_list') or 'default', plan.get('source'))['owned']
    numbers = {item_id: number for number, item_id in mapping.items() if item_id}
    same = [item_id for item_id in numbers if item_id not in found and here.get(item_id)]
    names = sync._names(db, same)
    listed = plan.get('lists') or {}
    wish = str((plan.get('link') or {}).get('wishlist') or '')
    list_names = listed.get('names') or {}
    memberships = {}
    for key, members in (listed.get('members') or {}).items():
        if key == wish:
            continue
        name = list_names.get(key)
        if not name:
            continue
        for number in members:
            if item_id := mapping.get(number):
                memberships.setdefault(item_id, set()).add(name)
    for item_id in same:
        number, name = names.get(item_id, (None, None))
        found[item_id] = dict(item_id=item_id, number=number or numbers[item_id], name=name, lists=sorted(memberships.get(item_id, ())), differs=False)


def picked_ids(run):
    """The item ids the run covers: None until the pick step is saved, then the picked ones."""
    return None if run.get('picked') is None else set(run['picked'])


def picked_lists(run):
    """The Brick Owl wishlists the run covers (#522 slice 4): None until the pick step is saved with a choice, then the picked wishlist ids."""
    return None if run.get('picked_lists') is None else set(run['picked_lists'])


def _listed(row, lists):
    return lists is None or not row.get('wishlist_id') or row['wishlist_id'] in lists


def save_pick(db, run_id, ids, keep_names=None, *, http=None, lists=None):
    """Save the sets picked, under the run's lock and on the run as it is then: a run that is applying or applied is not changed. `keep_names`
    (True or False), when it differs from the plan's, reads the pull again with the other list-name switch (#531), because the plan decides
    which list names the preview offers. Returns the run."""
    # new branches go into the helpers, not back into this body
    with _Claim(db, run_id):
        run = sync.load_plan(db, run_id, 'run')
        if run.get('applied') or run.get('applying') or run.get('job'):
            raise errors.ValidationFailed('This run has already run')
        ids = set(ids)
        if ids - {c['item_id'] for c in run['candidates']}:
            raise errors.ValidationFailed('Pick sets from the list')
        plans = _plan_memo(db)
        if lists is not None:
            ids = _pick_lists(db, run, plans, lists, ids)
        pull = plans(run.get('pull'))
        if keep_names is not None and pull and run.get('source', SOURCE) == SOURCE and bool((pull.get('lists') or {}).get('keep')) != bool(keep_names):
            pull = sync.plan_pull(db, SOURCE, http=http, lost_parts_switch=run['directions']['lost'] in ('into', 'both'), keep_list_names=bool(keep_names))
            run['pull'] = pull['id']
            run['candidates'] = candidates(db, run['directions'], pull, plans(run.get('send')), run.get('lost_out'), SOURCE, fields=plans(run.get('fields')))
        run['picked'] = sorted(ids & {c['item_id'] for c in run['candidates']})
        sync._store_plan(db, run)
        return run


def _plan_memo(db):
    """A loader of plans by id that reads each on first use and keeps it, so a plan that is never asked for is never read (None for no id);
    single place, use it rather than writing a copy."""
    loaded = {}

    def plan(plan_id):
        if not plan_id:
            return None
        if plan_id not in loaded:
            loaded[plan_id] = sync.load_plan(db, plan_id)
        return loaded[plan_id]
    return plan


def _pick_lists(db, run, plans, lists, ids):
    """Brick Owl: a wishlist left out stays out of the run, as an unpicked set does. Writes `picked_lists` and `unpicked_lists` on the run and
    returns `ids` narrowed to the sets those wishlists cover; single place, use it rather than writing a copy."""
    linked = {p['wishlist_id'] for p in sync.pairs((plans(run.get('pull') or run.get('send')) or {}).get('link') or {})}
    if set(lists) - linked:
        raise errors.ValidationFailed('Pick wishlists from the list')
    run['picked_lists'] = sorted(set(lists))
    run['unpicked_lists'] = sorted(linked - set(lists))
    covered = {c['item_id'] for c in candidates(db, run['directions'], plans(run.get('pull')), plans(run.get('send')), run.get('lost_out'), run.get('source', SOURCE), set(lists))}
    return ids & covered      # a set only in a wishlist left out is not picked: the footer says what the run does


_TAGS = {'add': ('New there', 'info'), 'send_add': ('Only here', 'dash'), 'change': ('Quantity differs', 'warning'), 'remove': ('Removes there', 'danger'),
         'remove_here': ('Remove here', 'warning'), 'fewer': ('Fewer at Brickset', 'unknown'),
         'differs': ('Different', 'warning'), 'only_here': ('Only here', 'unknown'), 'conflict': ('Changed in both places', 'warning'),
         'unmatched': ('Not matched', 'unknown'), 'not_sent': ('Not sent', 'unknown'), 'info': ('Same', 'unknown'), 'gone': ('Gone here', 'dash'), 'gone_there': ('Gone there', 'dash')}


def _lot_note(row):
    return 'Deletes a lot there' if row.get('deletes_lot') else None


def _gone_note(row):
    if row['state'] != 'remove':
        return _lot_note(row)
    return 'Takes the set off the list there' + (' · deletes a lot there' if row.get('deletes_lot') else '')


def _minifig_notice(key, reason, tag):
    """The Choose page's one line for a minifig read that failed or came back partial; single place, use it rather than writing a copy."""
    return dict(key=key, item_id=None, kind='minifig', kind_label='Minifigures', number='', name='Minifigures',
                remote='', here='', options=[], default=None, state='unmatched', blocked=None, reason=reason,
                tag=tag, tone='unknown', group='info', remote_no='', calls=0, lookup=0, deletes_lot=False)


def _placement_options(u):
    """The choices for a Brick Owl lot Brick Work cannot place: skip, place on a candidate, or type a number when no set fits; single place,
    use it rather than writing a copy."""
    options = [dict(id='skip', label='Skip', note=None)]
    has_set = False
    for candidate in u.get('candidates') or []:
        kind = candidate.get('kind')
        if kind == 'set':
            has_set = True
            label = f"Place as {candidate['number']} · {candidate['name']}"
        elif kind in sync.SETLIKE:      # a gear, a book...: a wish for a wanted lot, loose stock for an owned one
            has_set = True
            label = (f"Place as loose stock: {candidate['number']} · {candidate['name']}" if u['kind'] == 'owned'
                     else f"Place as {candidate['number']} · {candidate['name']}")
        elif u['kind'] == 'owned' and kind == 'minifigure':
            label = f"Place as loose stock: {candidate['number']} · {candidate['name']}"
        else:
            continue      # a wanted entry has no loose-stock option; a part needs a colour a lot does not give
        options.append(dict(id='place:' + str(candidate['item_id']), label=label, note=None))
    if not has_set:       # the typed field is for 'no matching item', not for a lot with a set to place it on
        options.append(dict(id='typed', label='Set number here', note=None))
    return options


def _unmatched_rows(db, plans, d, in_lists, pull_source):
    """The rows of the lots the pull could not place; single place, use it rather than writing a copy."""
    out = []
    for u in (plans['pull'] or {}).get('unmatched', ()):
        if d['owned' if u['kind'] == 'owned' else 'wishlist'] in ('into', 'both') and _listed(u, in_lists):
            row = dict(key=u['key'], item_id=None, kind=u['kind'], number=u['remote_no'], name='Not matched', remote=u['remote'], here=0, options=[],
                       **{k: u[k] for k in ('wish_list', 'wishlist_id', 'list_name') if u.get(k)},
                       default=None, state='unmatched', blocked=None, reason=u['reason'], tag='Not matched', tone='unknown', group='info', remote_no=u['remote_no'], calls=0, lookup=0, deletes_lot=False)
            if u.get('lot_ids'):
                row['lot_ids'] = u['lot_ids']      # #522 slice 6: an unreadable lot has no number, so the page names it by its lot id
            if pull_source == 'brickowl' and sync.unmatched_choice(db, pull_source) == 'ask' and u.get('boid') and not u.get('unreadable'):
                # #522 slice 6: a lot Brick Work cannot place is skipped unless the operator places it on one of the candidates, or types its number.
                row.update(candidates=u.get('candidates') or [], boid=u['boid'], options=_placement_options(u), default='skip')
            out.append(row)
    return out


def _finish(row, source):
    """The state, kept, gone relabel, Keep option, tag and group of one merged row, once its plans are read; single place, use it rather than
    writing a copy."""
    if row['reason'] and not row['options'] and row['state'] == 'info':
        # #522 slice 6, Brick Owl only: a send that was refused is not a lot skipped there. A lot with no item at all stays 'unmatched' (and is still counted as skipped).
        row['state'] = 'not_sent' if source == 'brickowl' and row['item_id'] is not None else 'unmatched'
    if row['kept']:
        row['default'] = None
    if row['state'] == 'gone':     # gone here: nothing is sent or added unless chosen
        row['options'] = [dict(o, label=('Add back here' if o['id'] == 'pull' else o['label'])) for o in row['options']]
        row['default'] = None
    if row['state'] == 'conflict' or len(row['options']) > 1 or row['state'] == 'gone':
        row['options'].insert(0, dict(id='keep', label=f"Keep {row['here']} here", note='Nothing sent'))
    row['tag'], row['tone'] = _TAGS[row['state']]
    row['group'] = ('both' if row['state'] == 'conflict' else 'into' if any(o['id'] in ('pull', 'take', 'removehere') for o in row['options'])
                    else 'to' if row['options'] else 'info')
    return row


def _pull_into(plans, d, picked, in_lists, site, row_of):
    """The pull plan's rows into the merged rows (`row_of` makes or finds the row of a key); runs before the send loop, which reads what this sets;
    single place, use it rather than writing a copy."""
    for r in (plans['pull'] or {}).get('rows', ()):
        if (picked is not None and r['item_id'] not in picked) or not _listed(r, in_lists):
            continue
        if d['owned' if r['kind'] == 'owned' else 'wishlist'] not in ('into', 'both'):
            continue
        row = row_of(r)
        if r.get('blocked'):      # a Brick Work list archived: the row says so, and nothing is offered for it on either side
            row.update(state='unmatched', blocked=r['blocked'], reason=r['reason'])
            continue
        if r['state'] == 'add' and r['tickable']:
            row['state'] = 'add'
            row['options'].append(dict(id='pull', label=f"Add {r['count']} here" if r['kind'] == 'owned' else 'Add to wishlist here', note=None))
            row['default'] = 'pull'
        elif r['state'] == 'conflict':
            row['state'] = 'conflict'
            if r['tickable']:
                row['options'].append(dict(id='take', label=f"Take {r['remote']} from {site}", note=f"Brick Work becomes {r['remote']}"))
            elif r.get('removable'):      # #798: fewer there than here: the newest free copy goes, unticked; none left there reads as a removal
                label = f"Take {r['remote']} from {site}" if r['remote'] else f"Remove {len(r['remove_ids'])} here"
                row['options'].append(dict(id='take', label=label, note=removal.note(r)))
            elif r.get('remove_reason'):
                row['reason'] = r['remove_reason']
        elif r['state'] == 'only_here' and ((r.get('baseline_remote') or 0) > 0 or r.get('kept_gone')) and (r.get('removable') or r.get('remove_reason')):
            row['state'] = 'gone_there'      # #798: the site dropped it since the last run and it is unchanged here: Remove here, unticked
            if r.get('removable'):
                row['options'].append(dict(id='removehere', label='Remove here', note=removal.note(r)))
            else:
                row['reason'] = r['remove_reason']
        else:
            row['state'] = r['state']


def _send_into(plans, d, picked, in_lists, site, row_of):
    """The send plan's rows into the merged rows, after the pull loop (it reads the pull option, a blocked row and `gone_there` that loop sets);
    single place, use it rather than writing a copy."""
    for r in (plans['send'] or {}).get('rows', ()):
        if (picked is not None and r['item_id'] not in picked) or not _listed(r, in_lists):
            continue
        if d['owned' if r['kind'] == 'owned' else 'wishlist'] not in ('to', 'both'):
            continue
        row = row_of(r)
        if r.get('blocked') or row['blocked']:      # the archived list's reason wins over any other
            row.update(state='unmatched', blocked=row['blocked'] or r['blocked'], reason=row['reason'] if row['blocked'] else r['reason'])
            continue
        row['send_no'] = r.get('remote_no')          # the number a send goes to: Brickset gets one call per set number, whatever kind the row is
        row['calls'], row['lookup'] = r.get('calls') or 0, r.get('lookup') or 0      # #522: Brick Owl write calls and id lookup reads of this send
        row['deletes_lot'] = bool(r.get('deletes_lot'))
        if r['state'] == 'conflict':
            row['state'] = 'conflict'
            if r['tickable']:
                note = f"{site} becomes {r['send']}" + (' · deletes a lot there' if r.get('deletes_lot') else '')
                row['options'].append(dict(id='send', label=f"Send {r['send']} to {site}", note=note))
            elif r.get('reason'):
                row['reason'] = r['reason']        # blocked (no wishlist linked, no list to send to, ...): the row says why only Keep is offered
        elif r['state'] in ('remove', 'change') and r['tickable'] and any(o['id'] == 'pull' for o in row['options']):
            # Rebrickable has more than here: a lower count there is offered only when this set was lowered here since the last run
            if (r.get('baseline_here') or 0) > r['here'] and r.get('baseline_remote') is not None:
                row['state'] = 'gone'
                row['options'].append(dict(id='remove' if r['state'] == 'remove' else 'send',
                                           label=f'Remove from {site}' if r['state'] == 'remove' else f"Quantity {r['remote']} to {r['send']}",
                                           note=_gone_note(r)))
        elif r['state'] == 'remove' and r['tickable']:        # only sending: a set taken off the list here is offered for the list there, unticked
            row['state'] = 'remove'
            row['options'].append(dict(id='remove', label=f'Remove from {site}', note=_lot_note(r)))
        elif row['state'] == 'gone_there':      # nothing is sent for a set the site dropped: the choice is Remove here, or leave it
            pass
        elif r['state'] in ('add', 'change') and r['tickable'] and r['action']:
            row['state'] = 'send_add' if r['state'] == 'add' else 'change'
            row['options'].append(dict(id='send', label=(f"Add {r['send']} there" if r['state'] == 'add' else f"Quantity {r['remote']} to {r['send']}"), note=None))
            if not (row.get('kept_gone') and r['remote'] == 0):      # #798: a set left as Gone there is offered, never sent again by default
                row['default'] = row['default'] or 'send'
        elif r['state'] == 'change' and r.get('deletes_lot') and r['tickable']:      # Brick Owl: offered, never chosen for the person
            row['state'] = 'change'
            row['options'].append(dict(id='send', label=f"Quantity {r['remote']} to {r['send']}", note=_lot_note(r)))
        elif r.get('reason'):
            row['reason'] = r['reason']        # why the send side has nothing for this row; the row is not unmatched when it can still be pulled


def _fields_into(plans, d, picked, site, merged):
    """The fields plan's rows into `merged` by key, last: a key a pull or send row already has is replaced in its place; single place, use it
    rather than writing a copy."""
    field_kind_labels = {'note': 'Note', 'flag': 'Flag', 'rating': 'Rating', 'priority': 'Priority', 'counts': 'New and used counts',
                         'minifig_loose': 'Loose minifigure', 'minifig_wish': 'Wanted minifigure',
                         'minifig_remove': 'Wanted minifigure', 'minifig_fewer': 'Loose minifigure'}
    for r in (plans.get('fields') or {}).get('rows', ()):
        is_minifig = r['kind'].startswith('minifig')
        if not is_minifig and picked is not None and r['item_id'] not in picked:
            continue
        if not is_minifig and d['owned' if r['table'] == 'copy' else 'wishlist'] not in ('into', 'both'):
            continue
        take_note = '; '.join(r.get('names') or ()) or None if r['kind'] == 'counts' else None
        if r['kind'] == 'minifig_fewer':
            options, row_state, reason = [], 'fewer', 'Fewer at Brickset: kept here'
        elif r['kind'] == 'minifig_remove':
            options, row_state, reason = [dict(id='pull', label='Remove here', note=None)], 'remove_here', None
        elif r['state'] == 'add':
            options, row_state, reason = [dict(id='pull', label='Add here', note=None)], r['state'], None
        else:
            options, row_state, reason = [dict(id='take', label='Take from ' + site, note=take_note)], r['state'], None
        merged[r['key']] = dict(key=r['key'], item_id=r['item_id'], kind=r['kind'], kind_label=field_kind_labels.get(r['kind'], r['kind']), number=r['number'], name=r['name'], remote='' if r['remote'] is None else str(r['remote']), here='' if r['here'] is None else str(r['here']), remote_no=r['number'], options=options, default='pull' if r['state'] == 'add' else None, state=row_state, reason=reason, kept=False)


def rows(db, run, plans):
    """The preview rows: one per set and kind, with the choices each has. An option is `dict(id, label, note)`: `pull` adds the difference here,
    `take` takes Rebrickable's count (a pull only raises a count here), `send` sends the count here, `remove` takes the set off the list
    there (unticked), `keep` leaves both sides (the first of a row with a choice). `default` is the option chosen at first, if any."""
    # new branches go into the helpers, not back into this body
    d, picked, in_lists = run['directions'], picked_ids(run), picked_lists(run)
    source = run.get('source', SOURCE)
    pull_source = (plans['pull'] or {}).get('source') or source
    site = sync.LABELS[source]
    merged = {}

    def row_of(r):
        kept_gone = bool(r.get('kept_gone'))
        return merged.setdefault(r['key'], dict(key=r['key'], item_id=r['item_id'], kind=r['kind'], number=r['number'], name=r['name'], remote=r['remote'],
                                                **{k: r[k] for k in ('wish_list', 'wishlist_id', 'list_name', 'terms_note') if r.get(k)},
                                                here=r['here'], remote_no=r['remote_no'], options=[], default=None, state='info', reason=None, blocked=None, calls=0, lookup=0, deletes_lot=False,
                                                kept=not kept_gone and (bool(r.get('kept')) or ((r.get('baseline_remote') or 0) == r['remote'] and (r.get('baseline_here') or 0) == r['here'] and r['remote'] != r['here'])), kept_gone=kept_gone, gone_there=bool(r.get('gone_there'))))
    _pull_into(plans, d, picked, in_lists, site, row_of)
    _send_into(plans, d, picked, in_lists, site, row_of)
    _fields_into(plans, d, picked, site, merged)
    out = [_finish(row, source) for row in merged.values()]
    out += _unmatched_rows(db, plans, d, in_lists, pull_source)
    for u in (plans.get('fields') or {}).get('minifig_unmatched', ()):
        out.append(dict(u, item_id=u.get('item_id'), kind_label='Loose minifigure', default=None, options=[], group='info', tag='Not matched', tone='unknown', calls=0, lookup=0, deletes_lot=False, blocked=None))
    field_error = (plans.get('fields') or {}).get('minifig_error')
    if field_error:      # the Choose page's one line for a failed minifig read, straight from the fields plan the run saved (even with no rows)
        out.append(_minifig_notice('minifig:error', field_error, 'Not matched'))
    field_partial = (plans.get('fields') or {}).get('minifig_partial')
    if field_partial:    # the Choose page's one line for a partial minifig read, straight from the fields plan the run saved
        out.append(_minifig_notice('minifig:partial', field_partial, 'Partial'))
    return sorted(out, key=lambda r: (r['state'] != 'conflict', str(r['number'])))


def lost_in(run, plans):
    """The Lost Parts section of the pull, narrowed to the sets picked, with its summary worked out again for them (None when Lost Parts do not
    come in). A set that only exists through a copy this pull would make is not offered when owned sets do not come in."""
    section = (plans['pull'] or {}).get('lost') or {}
    picked = picked_ids(run)
    d = run['directions']
    if d['lost'] not in ('into', 'both') or not section:
        return None
    coming = d['owned'] in ('into', 'both')
    sets, unmatched_sets = [], list(section.get('unmatched_sets', ()))
    for e in section.get('sets', ()):
        if picked is not None and e['item_id'] not in picked:
            continue
        if e['state'] == 'new' and not coming:
            unmatched_sets.append(dict(set_no=e['set_no'], parts=e['parts'], pieces=e['pieces'], reason='The set is not pulled in this run, so it has no copy to mark'))
            continue
        sets.append(e)
    summary = dict(section['summary'], sets=len(sets), added=0, replaced=0, cleared=0, cleared_pieces=0, pick=0,
                   unmatched=sum(u['parts'] for u in unmatched_sets))
    for e in sets:
        if e['state'] == 'pick':
            summary['pick'] += 1
        for name in ('added', 'replaced', 'cleared', 'cleared_pieces', 'unmatched'):
            summary[name] += (e.get('preview') or {}).get(name, 0)
    return dict(section, sets=sets, unmatched_sets=unmatched_sets, summary=summary)


def lost_out(run):
    """The Lost Parts send plan, narrowed to the sets picked (None when Lost Parts do not go out)."""
    section = None if lost_parts_send.SEND_LOCKED else run.get('lost_out')      # a run planned before the lock keeps its plan and sends nothing of it
    picked = picked_ids(run)
    if not section:
        return None
    return dict(section, rows=[r for r in section['rows'] if picked is None or r.get('item_id') in picked])


def placed_pieces(plans, form_data):
    """#522 slice 7a: `{lot key: 'place:<item id>'}` of the Brick Owl lots the person placed (kept in `chosen` as `piece:<key>`)."""
    if (plans['parts'] or {}).get('source') != 'brickowl':
        return {}
    return {k[6:]: v for k, v in form_data['chosen'].items() if k.startswith('piece:')}


def part_rows(plans):
    return (plans['parts'] or {}).get('rows', [])


def budget(db, source=SOURCE):
    try:
        status = adapters.ADAPTERS[source](db).status()
        return dict(used=status['used_today'], budget=status['budget'], last_success=status['last_success'], key=status['key_state'])
    except Exception:
        return None


# Applying -------------------------------------------------------------------------------------------------------------

def _message(exc, source=SOURCE):
    label = sync.LABELS[source]
    if isinstance(exc, KeyRejected):
        return label + ' rejected the ' + sync.credential_words(source) + '. Nothing more was changed there.'
    if isinstance(exc, WaitingForBudget):
        return exc.paused(label)
    if isinstance(exc, SourceError):
        return label + ' could not be reached. Nothing more was changed there.'
    return str(exc) or 'This step could not be done.'


def _checked(run_id):
    """A run id as `sync.load_plan` reads it (32 letters and digits), before any file is made for it."""
    if not isinstance(run_id, str) or len(run_id) != 32 or not run_id.isalnum() or not run_id.isascii():
        raise errors.ValidationFailed('Unknown sync plan')
    return run_id


def _Claim(db, run_id):
    """An exclusive lock on one run, across processes: a file next to its plan file. A second request for the same run waits here, then re-reads
    the run and finds the first one's marker. The lock files go with their plan files (`sync._save_plan`)."""
    return sync._file_lock(sync._root(db) / (_checked(run_id) + '.lock'))


def _getlist(form, key):
    if hasattr(form, 'getlist'):
        return form.getlist(key)
    value = form.get(key)
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _refuse(chosen, key, reason, refused):
    """A row that cannot go where it was sent: with a `refused` list its choice becomes `skip` and `(key, reason)` is kept for the flash; with
    none (the API and MCP paths) it raises, so nothing is skipped silently."""
    if refused is None:
        raise errors.ValidationFailed(reason)
    chosen[key] = 'skip'
    refused.append((key, reason))


def _resolve_typed(db, form, chosen, keys=(), refused=None):
    """#522 slice 6: resolve each listed row's typed set number on submit, by the same born-key query the plan's candidates use. Any kind counts,
    and so does a merged item; an empty box, no item, or several refuses only that row (`_refuse`). A unique match becomes `place:<id>`. No
    keys means none."""
    for key in keys:
        if chosen.get(key) != 'typed':
            continue
        number = str(form.get('typed:' + key) or '').strip()
        if not number:
            _refuse(chosen, key, 'Type a set number' if refused is not None else 'Type a set number or choose another option', refused)
            continue
        found = sync._candidates(db, [number]).get(number) or []
        if not found and '-' not in number:      # a set number without its version means version 1
            found = sync._candidates(db, [number + '-1']).get(number + '-1') or []
        if not found:
            _refuse(chosen, key, f'Set number {number} names no item here', refused)
        elif len(found) > 1:
            _refuse(chosen, key, f'Set number {number} names several items here', refused)
        else:
            chosen[key] = 'place:' + str(found[0]['item_id'])


def _settle_placements(db, plans, chosen, refused):
    """#522 slice 6: a chosen placement goes to the item a merged one was merged into (as `translate` does), is refused when that item is retired
    or unknown, and is refused when the same Brick Owl item is already placed on a different item by an earlier row. The target's own send row
    is unticked, so the lot is not sent back as a second Brick Owl lot."""
    boids = {}
    for entry in (plans['pull'] or {}).get('unmatched') or ():
        key = entry['key']
        choice = chosen.get(key)
        if not (isinstance(choice, str) and choice.startswith('place:')):
            continue
        try:
            item_id = int(choice[6:])
        except ValueError:
            raise errors.ValidationFailed('Unknown item for ' + key) from None
        target, problem = sync.placement_target(db, item_id)
        problem = problem or sync.placement_problem(db, entry, target, (plans['pull'] or {}).get('link'))
        if problem:
            _refuse(chosen, key, problem, refused)
            continue
        boid = entry.get('boid')
        if boid and boids.setdefault(boid, target) != target:
            _refuse(chosen, key, 'The same Brick Owl item is already placed on another item in this pull', refused)
            continue
        chosen[key] = f'place:{target}'
        send_key = sync.row_key(entry['kind'], target, entry.get('wishlist_id'))
        if chosen.get(send_key) == 'send':
            chosen[send_key] = 'keep'


def validate_choices(db, run, plans, form, refused=None):
    """Validate the preview row choices as `apply` and `run_job.queue` require. Typed set numbers are resolved into `place:<id>`, which is
    accepted for that row. A placement that cannot be made (an empty, missing or ambiguous typed number, a retired target, a Brick Owl item
    already placed elsewhere) refuses only that row: its choice becomes `skip` and `(key, reason)` goes to `refused`. With no `refused` list
    it raises ValidationFailed. Other unknown choices raise ValidationFailed."""
    shown = rows(db, run, plans)
    allowed = {r['key']: {o['id'] for o in r['options']} for r in shown}
    by_key = {r['key']: r for r in shown}
    chosen = {k: form.get('choice:' + k) or ('skip' if by_key[k].get('default') == 'skip' else 'keep') for k, ids in allowed.items() if ids}
    typed = [k for k, v in chosen.items() if v == 'typed' and 'typed' in allowed[k]]
    _resolve_typed(db, form, chosen, typed, refused=refused)
    for k in typed:
        if isinstance(chosen[k], str) and chosen[k].startswith('place:'):
            allowed[k].add(chosen[k])
    if any(v != 'keep' and v not in allowed[k] for k, v in chosen.items()):
        raise errors.ValidationFailed('Choose one of the offered changes for each row')
    _settle_placements(db, plans, chosen, refused)
    parts = plans.get('parts') or {}
    if parts.get('source') == 'brickowl':                  # #522 slice 7a: a lot Brick Work cannot place, placed by the person, kept apart as `piece:<key>`
        for key, choice in brickowl_lots.settle(db, parts, form, refused).items():
            chosen['piece:' + key] = choice
    return chosen


def _extract_form(run, plans, form, chosen, db=None):
    """Freeze the preview MultiDict into the plain dict a durable run job also uses. `db`, when given, resolves a typed set number before it is
    frozen; `place:<id>` and `skip` pass through as they are, so a job run carries the operator's choice."""
    if db is not None and any(value == 'typed' for value in chosen.values()):
        typed_keys = {r['key'] for r in rows(db, run, plans) if any(o['id'] == 'typed' for o in r['options'])}
        _resolve_typed(db, form, chosen, [k for k, v in chosen.items() if v == 'typed' and k in typed_keys])
    # new branches go into the helpers, not back into this body
    listed = lost_in(run, plans)
    set_nos = {e['set_no'] for e in listed['sets']} if listed else set()
    lost = [s for s in _getlist(form, 'lost') if s in set_nos] if listed else None
    picks = {k: v for k, v in _prefixed(form, 'copy:') if v and k in set_nos}
    if listed:
        lost = sorted(set(lost or ()) | set(picks))        # choosing a copy for a set is ticking it
    lines = {line['key']: line for line in ((plans['pull'] or {}).get('lists') or {}).get('preview', ())}
    lists = {k: v for k, v in _prefixed(form, 'list:') if k in lines}
    for key, line in lines.items():                                 # #798: a list row is one tick box; ticked is the row's action, unticked is Skip
        if f'listseen:{key}' in form and key not in lists:
            lists[key] = 'keep' if 'keep' in line['choices'] else 'skip'
    part_keys = {r['key'] for r in part_rows(plans)}
    part = [k for k in _getlist(form, 'part') if k in part_keys]
    lots = {k: v for k, v in _prefixed(form, 'lot:') if v and k in part}
    section = lost_out(run)
    tickable = {r['key'] for r in section['rows'] if r.get('tickable')} if section else set()
    lostsend = [k for k in _getlist(form, 'lostsend') if k in tickable]
    return dict(chosen=chosen, lost=lost, copies=picks, lists=lists, part=part, lots=lots, lostsend=lostsend)


def _prefixed(form, prefix):
    """`(key without the prefix, value)` of each form field whose key starts with `prefix`; single place, use it rather than writing a copy."""
    return [(k.removeprefix(prefix), v) for k, v in form.items() if k.startswith(prefix)]


def apply(db, run_id, form, *, http=None, via=None, actor=None):
    """Apply the chosen rows, stage by stage. `form` is a MultiDict of the preview's fields: `choice:<row key>` (pull, take, send, remove, keep),
    `lost` and `copy:<set no>` (Lost Parts in), `list:<key>` (list names), `part` and `lot:<key>` (loose stock), `lostsend` (Lost Parts out).
    A stage that fails says so in the run, and the next one still runs. The run is claimed first (a lock, then `applying` written before the
    first call to Rebrickable), so a second request for it, at once or later, changes nothing and gets the run as it is. Returns the run, saved."""
    with _Claim(db, run_id):
        run = sync.load_plan(db, run_id, 'run')      # the run record alone first: an applied run answers even when a sub-plan has expired
        if run.get('applied') or run.get('applying') or (run.get('job') and not run.get('applied')):
            return run
        run, plans = load(db, run_id)
        chosen = validate_choices(db, run, plans, form)
        run['applying'] = now().isoformat()
        sync._store_plan(db, run)
        _stages(db, run, plans, form, chosen, http, via, actor)
        run['applied'] = dict(at=now().isoformat(), events=run['applied_events'], calls=list(run_calls(db, run)))
        run.pop('applying', None)
        sync._store_plan(db, run)
        return run


FIELD_KEY = re.compile(r'(note|rating|priority|counts|flag\d|minifig[^:]*):')


def is_field_key(key):
    """A preview row of a Brickset field (a note, a flag, a rating, a priority): `set_fields` takes it, not the sets pull."""
    return bool(FIELD_KEY.match(str(key)))


def pull_wanted(form_data):
    """The preview rows the person chose to take into Brick Work."""
    return [k for k, v in form_data['chosen'].items() if v in ('pull', 'take', 'removehere') and not is_field_key(k)]


def pull_placements(plans, form_data):
    """#522 slice 6: the operator's choice of item for a Brick Owl lot Brick Work could not place, as `{unmatched key: item id}` (None when
    there are none, so a run with no placement makes exactly the old apply_pull call)."""
    pull = plans['pull'] or {}
    if pull.get('source') not in (None, 'brickowl'):
        return None
    keys = {e['key'] for e in (pull.get('unmatched') or ())}
    out = {}
    for key, choice in form_data['chosen'].items():
        if key in keys and isinstance(choice, str) and choice.startswith('place:'):
            try:
                out[key] = int(choice[6:])
            except ValueError:
                raise errors.ValidationFailed('Unknown item for ' + key) from None
    return out or None


def kinds_in(ways):
    """The kinds of row ('owned', 'wanted') whose direction in `ways` (see `directions`) brings them into Brick Work (#531)."""
    return tuple(kind for kind, key in (('owned', 'owned'), ('wanted', 'wishlist')) if ways.get(key) in ('into', 'both'))


def marked_rows(db, run, plans):
    """How many rows here a run that takes nothing in would mark Last synced from (#531): the rows that already match, of the kinds that come
    in."""
    kinds = kinds_in(run.get('directions') or {})
    return sync.pull_marked_rows(db, plans['pull'], kinds, set(run.get('unpicked_lists') or ())) if plans['pull'] and kinds else 0


def _guarded(db, run, name, work, raise_budget, label_source=SOURCE):
    # The one place stage_pull, stage_parts and stage_fields turn their apply into a stored outcome (stage_send's non-per-key path keeps its own copy); use it for a new stage like these rather than writing another. `work` returns the done record (None: nothing to do).
    stages = run['stages']
    if work:
        try:
            stages[name] = work()
        except WaitingForBudget as exc:
            stages[name] = dict(status='waiting' if raise_budget else 'failed', message=_message(exc, label_source))
            if raise_budget:
                sync._store_plan(db, run)
                raise
        except FAILURES as exc:
            stages[name] = dict(status='failed', message=_message(exc, label_source))
    else:
        stages[name] = dict(status='none')
    sync._store_plan(db, run)
    return stages[name]


def _field_counts(result):
    # The single place the Brickset fields stage derives its minifig counts; use it rather than writing a copy.
    counts = dict(result['counts'])
    counts['minifig_loose'] = sum(counts.get(k, 0) for k in ('stock_added', 'stock_merged', 'stock_restored'))   # #690: one figure per entry of the minifig receipt, whatever its quantity
    counts['minifig_wishes_added'] = counts.get('wishes_added', 0)
    counts['minifig_wishes_removed'] = counts.get('wishes_archived', 0)
    return counts


def stage_pull(db, run, plans, form_data, *, via=None, actor=None, raise_budget=False):
    """Run the pull stage (sets, wishes, Lost Parts in, list names) and store its outcome on `run`."""
    # New branches go into helpers, not back into this body.
    pull = plans['pull']
    if not pull:
        return None
    source = run.get('source', SOURCE)
    wanted = pull_wanted(form_data)
    placements = pull_placements(plans, form_data)
    late = []      # a placement refused only now (a setting or an item changed since the queue): that lot is skipped and said so, the pull goes on
    lost, picks, lists = form_data['lost'], form_data['copies'], form_data['lists']
    lines = {line['key']: line for line in (pull.get('lists') or {}).get('preview', ())}
    kept = [k for k, v in form_data['chosen'].items() if v == 'keep']       # the conflicts the person chose to Keep: remembered (#686)
    kept_covered, kept_skipped = keep_scope(run)
    changes = bool(wanted or placements or lost or picks or any(v not in ('keep', 'skip') for v in lists.values()))
    only_marked = 0 if changes else marked_rows(db, run, plans)      # nothing to take in: what the pull will record is all it does

    def work():
        result = sync.apply_pull(db, pull['id'], wanted, lost=lost, picks=picks or None, lists=lists or None, kept=kept, kept_covered=kept_covered, kept_skipped=kept_skipped, incoming=kinds_in(run.get('directions') or {}), mark_only=not changes, placements=placements, late=late, via=via, actor=actor)
        effective = {k: lists.get(k, line['action']) for k, line in lines.items()}
        return dict(status='done', event=result['event_id'], counts=result['counts'], rows=len(wanted),
                    lists_changed=sum(1 for k, v in effective.items() if v in ('rename', 'drop') and lines[k]['sets']) if changes else 0, marked=only_marked,
                    **({'placed': result['placed']} if result.get('placed') else {}), **({'late_refused': late} if late else {}))
    return _guarded(db, run, 'pull', work if changes or only_marked else None, raise_budget, source)


def stage_parts(db, run, plans, form_data, *, via=None, actor=None, raise_budget=False):
    """Run the part-list stage and store its outcome on `run`."""
    # New branches go into helpers, not back into this body.
    if not plans['parts']:
        return None
    wanted, lots = form_data['part'], form_data['lots']
    lot_pieces = placed_pieces(plans, form_data)

    def work():
        if plans['parts'].get('source') == 'brickowl':
            result = brickowl_lots.apply(db, plans['parts']['id'], wanted, placements=lot_pieces, via=via, actor=actor)
        else:
            result = part_lists.apply(db, plans['parts']['id'], wanted, lots=lots or None, via=via, actor=actor)
        return dict(status='done', event=result['event_id'], counts=result['counts'], rows=len(wanted))
    return _guarded(db, run, 'parts', work if wanted or lot_pieces else None, raise_budget)


def stage_fields(db, run, plans, form_data, *, via=None, actor=None, raise_budget=False):
    """Run the Brickset fields stage (notes, flags, rating, priority into Brick Work) and store its outcome on `run`."""
    # New branches go into helpers, not back into this body.
    plan = plans.get('fields')
    if not plan:
        return None
    chosen = {k: v for k, v in form_data['chosen'].items() if is_field_key(k)}
    by_key = {r['key']: r for r in plan['rows']}
    ticked = [k for k, v in chosen.items() if v == 'pull' and k in by_key and by_key[k]['state'] in ('add', 'remove')]
    choices = {k: v for k, v in chosen.items() if k in by_key and by_key[k]['state'] == 'conflict' and v in by_key[k]['options']}
    taken = [k for k, v in choices.items() if v == 'take']

    def work():
        result = set_fields.apply(db, plan['id'], ticked, choices=choices, via=via, actor=actor)
        return dict(status='done', event=result['event_id'], counts=_field_counts(result), rows=len(ticked) + len(taken))
    return _guarded(db, run, 'fields', work if ticked or taken else None, raise_budget)


def stage_send(db, run, plans, form_data, *, http=None, per_key=False, should_stop=None, on_call=None):
    """Run the send stage either as one call (`run.apply`) or one call per wanted key (`run_job`)."""
    # New branches go into helpers, not back into this body.
    if not plans['send']:
        return None
    wanted = [k for k, v in form_data['chosen'].items() if v in ('send', 'remove')]
    if not wanted:
        run['stages']['send'] = dict(status='none')
        sync._store_plan(db, run)
        return run['stages']['send']
    if not per_key:
        return _send_once(db, run, plans, wanted, http)
    return _send_per_key(db, run, plans, wanted, http, should_stop, on_call)


def _send_once(db, run, plans, wanted, http):
    stages, source = run['stages'], run.get('source', SOURCE)
    try:
        result = sync.apply_send(db, plans['send']['id'], wanted, http=http)
        stages['send'] = dict(status=sync._send_status(result['rows']), counts=result['counts'], rows=len(wanted), results=result['rows'])
    except FAILURES as exc:
        stages['send'] = dict(status='failed', message=_message(exc, source))
    sync._store_plan(db, run)
    return stages['send']


def _mark_later(db, plan_id, later, result, own=None):
    """Single place for marking the send rows after a stop, use it rather than writing a copy: `own` (key -> entry) is written first, then every key of `later` that did not go through gets `result`."""
    send_plan = sync.load_plan(db, plan_id, 'send')
    res_map = send_plan.setdefault('results', {})
    for k, entry in (own or {}).items():
        res_map[k] = entry
    for rem in later:
        if res_map.get(rem, {}).get('result') not in sync.WENT:
            res_map[rem] = dict(result=result, detail=None)
    sync._store_plan(db, send_plan)


def _send_per_key(db, run, plans, wanted, http, should_stop, on_call):
    stages, source = run['stages'], run.get('source', SOURCE)
    plan_id = plans['send']['id']
    send_plan = sync.load_plan(db, plan_id, 'send')
    existing = send_plan.get('results') or {}
    by_key = {r['key']: r for r in send_plan['rows']}
    units = [[r['key'] for r in unit] for unit in sync.send_units(source, [by_key.get(k, dict(key=k)) for k in wanted])]
    done_count = sum(1 for k in wanted if existing.get(k, {}).get('result') in sync.WENT)
    stopped, paused_retry_at, paused_exc, stopped_keys, failure, key_rejected_msg = False, None, None, {}, None, None
    for idx, unit in enumerate(units):
        key = unit[0]
        later = [k for u in units[idx + 1:] for k in u]
        if all(existing.get(k, {}).get('result') in sync.WENT for k in unit):
            continue
        if should_stop and should_stop():
            stopped = True
            for rem in [k for u in units[idx:] for k in u]:
                if existing.get(rem, {}).get('result') not in sync.WENT:
                    stopped_keys[rem] = dict(result='stopped', detail='Stopped at your request')
            break
        if on_call:
            on_call('before', key, done_count)
        try:
            reply = sync.apply_send(db, plan_id, unit, http=http)
        except WaitingForBudget as exc:
            paused_exc = exc
            paused_retry_at = exc.retry_at
            _mark_later(db, plan_id, later, 'paused', {k: dict(result='paused', detail=_message(exc, source), retry_at=exc.retry_at) for k in unit})
            if on_call:
                on_call('paused', key, done_count, retry_at=paused_retry_at)
            break
        except FAILURES as exc:
            failure = _message(exc, source)
            break
        row_res = next((r for r in reply['rows'] if r['key'] in unit and r['result'] in ('paused', 'key_rejected')), None)
        if row_res:
            stop_kind = row_res['result']
            _mark_later(db, plan_id, later, stop_kind)
            if stop_kind == 'paused':
                paused_retry_at = row_res.get('retry_at')
                if on_call:
                    on_call('paused', key, done_count, retry_at=paused_retry_at)
            else:
                key_rejected_msg = row_res.get('detail')
                done_count = len(wanted)
                if on_call:
                    on_call('after', key, done_count)
            break
        done_count += sum(1 for r in reply['rows'] if r['key'] in unit and r['result'] in sync.WENT)      # a failed row is not done (#894)
        if on_call:
            on_call('after', key, done_count)

    res_map = sync.load_plan(db, plan_id, 'send').get('results') or {}
    agg_rows = []
    for key in wanted:
        if key in stopped_keys:
            agg_rows.append(dict(key=key, **stopped_keys[key]))
        elif key in res_map:
            agg_rows.append(dict(key=key, **res_map[key]))
        elif failure:
            agg_rows.append(dict(key=key, result='failed', detail=failure))
    counts = sync._result_counts(agg_rows)
    if failure:
        stages['send'] = dict(status='failed', message=failure, counts=counts, rows=len(wanted), results=agg_rows)
    elif counts.get('paused'):
        exc = paused_exc or WaitingForBudget(None, paused_retry_at)
        stages['send'] = dict(status='waiting', counts=counts, rows=len(wanted), results=agg_rows, message=_message(exc, source))
    elif counts.get('key_rejected'):
        stages['send'] = dict(status=_refused_status(agg_rows), counts=counts, rows=len(wanted), results=agg_rows, message=key_rejected_msg)
    elif stopped:
        stages['send'] = dict(status='stopped', counts=counts, rows=len(wanted), results=agg_rows)
    else:
        stages['send'] = dict(status='partial' if counts.get('failed') else 'done', counts=counts, rows=len(wanted), results=agg_rows)
    sync._store_plan(db, run)
    return stages['send']


def stage_lost_out(db, run, form_data, *, http=None, per_key=False, should_stop=None, on_call=None):
    """Run the Lost Parts out stage either as one call (`run.apply`) or one call per wanted key (`run_job`)."""
    # New branches go into helpers, not back into this body.
    section = lost_out(run)
    if not section:
        return None
    stages = run['stages']
    wanted = form_data['lostsend']
    if not wanted:
        stages['lost_out'] = dict(status='none')
    elif not per_key:
        stages['lost_out'] = _apply_lost_out(db, run, wanted, http)
    else:
        stages['lost_out'] = _lost_out_per_key(db, run, wanted, http, should_stop, on_call)
    sync._store_plan(db, run)
    return stages['lost_out']


def _mark_rest(rows, keys, outcome, reason_of=None):
    """Single place for marking the rows of `keys` that were not sent, use it rather than writing a copy: `reason_of(row)` gives each row's reason."""
    left = set(keys)
    for row in rows:
        if row['key'] in left and row.get('outcome') != 'sent':
            row['outcome'] = outcome
            if reason_of:
                row['reason'] = reason_of(row)


def _chosen_rows(run, wanted):
    by_key = {r.get('key'): r for r in (run.get('lost_out') or {}).get('rows', ())}
    return [by_key[k] for k in wanted if k in by_key]


def cut_off_rows(run, wanted):
    """The chosen rows still marked `tried`: a call may have gone out and its outcome is not saved, whatever `outcome` says."""
    return [r for r in _chosen_rows(run, wanted) if r.get('tried') and r.get('outcome') != 'sent']


def failed_entries(rows, reason_of=lambda row: row.get('reason')):
    """The `failed` list of a Lost Parts stage; single place, use it rather than writing a copy."""
    return [dict(key=r['key'], set_no=r.get('set_no'), part_no=r.get('part_no'), reason=reason_of(r)) for r in rows]


def _lost_counts(rows):
    return {name: sum(1 for r in rows if r.get('outcome') == name) for name in ('sent', 'failed', 'waiting')}


def _lost_status(counts):
    """The status of a Lost Parts send from its counts; single place, use it rather than writing a copy."""
    if not (counts['failed'] or counts['waiting']):
        return 'done'
    return 'partial' if counts['sent'] or counts['waiting'] else 'failed'


def _fail_tried(run, wanted):
    """The marked rows of a send that stops here fail with the cut-off text (they keep the mark); one that failed already keeps its reason.
    Returns their reasons."""
    texts = []
    for row in cut_off_rows(run, wanted):
        if row.get('outcome') != 'failed' or not row.get('reason'):
            row.update(outcome='failed', reason=lost_parts_send.cut_off_text(row))
        texts.append(row['reason'])
    return texts


def _fail_unsent(rows, said):
    """Every row of `rows` that did not go and has not failed yet fails with `said` and what may be gone; returns the rows that did not go."""
    unsent = [r for r in rows if r.get('outcome') != 'sent']
    for row in unsent:
        if row.get('outcome') != 'failed':
            row.update(outcome='failed', reason=f"{said.rstrip('.')}. {row['gone']}" if row.get('gone') else said)
    return unsent


def lost_out_stopped(run, wanted, stage):
    """A Lost Parts stage stopped between two passes: nothing of it waits, every row that did not go is failed, and the marked rows and what
    may be gone are named in the message."""
    cut = _fail_tried(run, wanted)
    rows = _chosen_rows(run, wanted)
    unsent = _fail_unsent(rows, 'Stopped at your request')
    gone = [r['gone'] for r in unsent if r.get('gone') and not r.get('tried')]
    return dict(stage, counts=_lost_counts(rows), failed=failed_entries(unsent), message=' '.join(['Stopped at your request.', *cut, *gone]))


def lost_out_unavailable(run, stage):
    """The Lost Parts stage of a job the send lock came in front of: what went and what failed stays, every other chosen row fails too."""
    wanted = (run.get('job_form') or {}).get('lostsend') or []
    if not wanted:
        return dict(status='none')
    rows = _chosen_rows(run, wanted)
    unsent = [r for r in rows if r.get('outcome') != 'sent']
    notes = []
    for row in unsent:
        known = row.get('outcome') == 'failed' and row.get('reason')      # it failed already: its reason stays
        note = (known or lost_parts_send.cut_off_text(row)) if row.get('tried') else row.get('gone')
        if note:
            notes.append(note)
        if not known:
            row.update(outcome='failed', reason=note or NOT_AVAILABLE)
    message = None
    if unsent:
        many = '1 Lost Part was' if len(unsent) == 1 else f'{len(unsent)} Lost Parts were'
        message = ' '.join([f'Sending Lost Parts is not available in this version: {many} not sent.', *notes])
    return dict(stage, status='stopped', counts=_lost_counts(rows), message=message, failed=failed_entries(unsent))


def _settle_tried(db, run, wanted, http, should_stop, on_call):
    """Before a Lost Parts send goes on: read the list once and settle every marked row. Returns `(keys not to send, how the send ended)`,
    the second None while it goes on."""
    marked = cut_off_rows(run, wanted)
    if not marked:
        return set(), None
    ended = dict(stopped=False, paused=False, message=None, called=False)
    if should_stop and should_stop():
        return set(), dict(ended, stopped=True)
    planned = run['lost_out']
    sent = sum(1 for r in _chosen_rows(run, wanted) if r.get('outcome') == 'sent')
    still_open = [r['key'] for r in _chosen_rows(run, wanted) if r.get('outcome') != 'failed']      # a failed row keeps its own reason
    try:
        read = adapters.adapter(db, SOURCE, http).lost_parts()
    except (WaitingForBudget, RemoteBudgetExceeded) as exc:
        _mark_rest(planned['rows'], still_open, 'waiting')      # the marks stay: the resume settles first
        if on_call:
            on_call('paused', marked[0]['key'], sent, retry_at=getattr(exc, 'retry_at', None))
        return set(), dict(ended, paused=True)
    except KeyRejected as exc:
        refusal = _message(exc)
        _mark_rest(planned['rows'], still_open, 'failed',
                   lambda row: ' '.join(filter(None, (refusal, lost_parts_send.cut_off_text(row) if row.get('tried') else row.get('gone')))))
        if on_call:
            on_call('after', marked[0]['key'], len(wanted))
        return set(), dict(ended, message=refusal)
    except (SourceError, ValueError) as exc:
        LOG.warning('The Lost Parts could not be read to settle a cut-off send: %s', type(exc).__name__)
        read = None
    readable = read is not None and not read.get('unreadable')
    listed = {(r['set_no'], r['part_no'], r['color_id'], r['is_spare']): r for r in read['rows']} if readable else {}
    skip = set()
    for row in marked:
        if readable:
            entry = listed.get((row['set_no'], row['part_no'], row['color_id'], row['is_spare']))
            why = lost_parts_send.settle(row, entry, row.get('rule') or planned.get('rule'))
        else:
            why = lost_parts_send.cut_off_text(row)
        if why:      # the mark stays, so a later pass settles it again
            row.update(outcome='failed', reason=why)
            skip.add(row['key'])
    sync._store_plan(db, run)
    return skip, None


def _lost_out_per_key(db, run, wanted, http, should_stop, on_call):
    # new branches go into the helpers (_settle_tried), not back into this body
    skip, ended = _settle_tried(db, run, wanted, http, should_stop, on_call)
    if ended:
        return _lost_out_outcome(db, run, wanted, ended)
    planned = run['lost_out']
    sent_keys = {r['key'] for r in planned['rows'] if r.get('outcome') == 'sent'}
    done_count = sum(1 for k in wanted if k in sent_keys)
    stopped, paused, paused_retry_at, key_rejected_msg, failed_msg, called = False, False, None, None, None, False
    for idx, key in enumerate(wanted):
        if key in sent_keys or key in skip:
            continue
        later = [k for k in wanted[idx + 1:] if k not in skip]
        if should_stop and should_stop():
            stopped = True
            break
        if on_call:
            on_call('before', key, done_count)
        called = True
        result, meta = _lost_out_calls(db, run, [key], http)
        if 'counts' not in result:      # the call could not be made at all; a refused row has counts and does not end the loop
            if meta['retry_at'] is not None or meta['budget_error']:
                paused = True
                paused_retry_at = meta['retry_at']
                _mark_rest(planned['rows'], [key, *later], 'waiting')
                if on_call:
                    on_call('paused', key, done_count, retry_at=paused_retry_at)
            else:      # this row, and each later one with no outcome, fails with what stopped the call
                failed_msg = result['message']
                done = {r['key'] for r in planned['rows'] if r.get('outcome') == 'failed'}
                _mark_rest(planned['rows'], [key, *(k for k in later if k not in done)], 'failed',
                           lambda row: ' '.join(filter(None, (failed_msg, row.get('gone')))))
            break
        if meta['key_rejected']:
            key_rejected_msg = result['message']
            _mark_rest(planned['rows'], later, 'failed', lambda row: ' '.join(filter(None, (key_rejected_msg, row.get('gone')))))      # gone from an earlier pass
            done_count = len(wanted)
            if on_call:
                on_call('after', key, done_count)
            break
        if result['counts']['waiting']:
            paused = True
            paused_retry_at = meta['retry_at']
            _mark_rest(planned['rows'], later, 'waiting')
            if on_call:
                on_call('paused', key, done_count, retry_at=paused_retry_at)
            break
        done_count += 1
        if on_call:
            on_call('after', key, done_count)

    return _lost_out_outcome(db, run, wanted, dict(stopped=stopped, paused=paused, message=key_rejected_msg or failed_msg, called=called))


def _lost_out_outcome(db, run, wanted, ended):
    """The stage of a per-key Lost Parts send from the rows' outcomes; `ended` says how the loop ended (stopped, paused, a refusal message, any call made)."""
    cut = _fail_tried(run, wanted) if ended['stopped'] else []
    by_key = {r['key']: r for r in run['lost_out']['rows'] if r['key'] in set(wanted)}
    sent_rows = [by_key[k] for k in wanted if by_key.get(k, {}).get('outcome') == 'sent']
    failed_rows = [by_key[k] for k in wanted if by_key.get(k, {}).get('outcome') == 'failed']
    waiting_rows = [by_key[k] for k in wanted if by_key.get(k, {}).get('outcome') == 'waiting']
    counts = dict(sent=len(sent_rows), failed=len(failed_rows), waiting=len(waiting_rows))
    message = ended['message']
    if (counts['waiting'] or ended['paused']) and not message:
        message = _paused_message(counts['waiting'], [*failed_rows, *waiting_rows])
    if ended['stopped']:
        message = message or 'Stopped at your request'
        if cut:
            message = ' '.join([message.rstrip('.') + '.', *cut])
    if ended['called'] or any(counts.values()):
        _audit_lost_out(db, run, counts)
    status = 'waiting' if ended['paused'] else 'stopped' if ended['stopped'] else _lost_status(counts)
    if status == 'failed' and not message:
        message = ' '.join(r['reason'] for r in failed_rows if r.get('tried') and r.get('reason')) or NONE_SENT      # each row's own reason
    return dict(status=status, counts=counts, message=message, unsaved=bool(run.get('progress_unsaved')), failed=failed_entries(failed_rows))


def keep_scope(run):
    """What the run's preview covers, for the Keep memory (#686): the kinds whose direction is not Off, and the sets it skips (the ones it could
    touch that were not picked). A Rebrickable linked set whose counts now agree has nothing to touch: it is not skipped, so an old Keep on it
    ends when the counts meet (#798)."""
    d, picked = run['directions'], picked_ids(run)
    same = {c['item_id'] for c in run['candidates'] if not c.get('differs', True)} if run.get('source', SOURCE) == SOURCE else set()      # Rebrickable's identical linked sets
    skipped = set() if picked is None else {c['item_id'] for c in run['candidates']} - picked - same
    skipped |= {'@' + wid for wid in run.get('unpicked_lists') or ()}      # a wishlist the run did not cover keeps its Keep entries
    return tuple(kind for kind, direction in (('owned', 'owned'), ('wanted', 'wishlist')) if d[direction] != 'off'), skipped


def remember_choices(db, run, plans, form_data):
    """The conflicts the person chose to Keep are remembered (#686) before any stage runs, so a stage with nothing to do (or one that fails) cannot
    lose them. The pairs are the counts of the preview rows the person saw, for the kinds the run shows. Not fatal: a Keep that could not be
    written is only forgotten."""
    if not (plans['pull'] or plans['send']):
        return
    covered, skipped = keep_scope(run)
    try:
        sync.remember_kept(db, run.get('source', SOURCE), [r for r in rows(db, run, plans) if not is_field_key(r['key'])], [k for k, v in form_data['chosen'].items() if v == 'keep' and not is_field_key(k)], covered, skipped)
    except FAILURES as exc:
        LOG.warning('The Keep choices of a run could not be written: %s', type(exc).__name__)


def _stages(db, run, plans, form, chosen, http, via, actor):
    form_data = _extract_form(run, plans, form, chosen, db=db)
    remember_choices(db, run, plans, form_data)
    stage_pull(db, run, plans, form_data, via=via, actor=actor)
    stage_parts(db, run, plans, form_data, via=via, actor=actor)
    stage_fields(db, run, plans, form_data, via=via, actor=actor)
    stage_send(db, run, plans, form_data, http=http)
    stage_lost_out(db, run, form_data, http=http)
    events = pull_events(run)
    with transaction(db):
        audit_run(db, run, events, via, actor)
    run['applied_events'] = events


class _Recorder:
    """The client of a Lost Parts send. `mark` writes into the run, before a row's first call, that the row is tried; the mark stays until the
    row's result is saved. Each call to Rebrickable is written into the run as soon as it has gone through."""

    def __init__(self, client, db, run):
        self.client, self.db, self.run = client, db, run
        self.retry_at = None

    def mark(self, row):
        """Save `tried` on the run's row and drop what an earlier pass said of it. A save that fails is raised, so no call of the row is made."""
        for planned in self.run['lost_out']['rows']:
            if planned['key'] != row['key']:
                continue
            had = {name: planned[name] for name in ('tried', 'outcome', 'reason') if name in planned}
            planned['tried'] = dict(part_no=row.get('part_no'), set_no=row.get('set_no'), before=row.get('before'))
            planned.pop('outcome', None)      # a second try that is cut off must say so, not why the first one failed
            planned.pop('reason', None)
            try:
                sync._store_plan(self.db, self.run, durable=True)      # a power cut after the call must not lose the mark
            except Exception:
                planned.pop('tried')
                planned.update(had)      # an earlier mark still says what may have gone out
                raise

    def _note(self, entry):
        self.run.setdefault('lost_calls', []).append(entry)
        try:
            sync._store_plan(self.db, self.run)
        except Exception as exc:       # the call went through: a local write failure must not stop the send or lose its result
            LOG.warning('Lost Parts progress could not be written to the run: %s', type(exc).__name__)
            self.run['progress_unsaved'] = True

    def lost_part_add(self, inv_part_id, quantity):
        try:
            reply = self.client.lost_part_add(inv_part_id, quantity)
        except WaitingForBudget as exc:
            self.retry_at = exc.retry_at
            raise
        self._note(['add', inv_part_id, quantity])
        return reply

    def lost_part_remove(self, lost_part_id):
        try:
            reply = self.client.lost_part_remove(lost_part_id)
        except WaitingForBudget as exc:
            self.retry_at = exc.retry_at
            raise
        self._note(['remove', lost_part_id])
        return reply

    def __getattr__(self, name):
        return getattr(self.client, name)


def _paused_message(waiting, rows):
    """The budget pause of a Lost Parts send. Every row of `rows` whose old entry is gone is named, waiting or already failed: a stopped
    run never sends the new count."""
    waits = '1 Lost Part waits.' if waiting == 1 else f'{waiting} Lost Parts wait.' if waiting else 'What is not known of the failed Lost Parts is checked when it goes on.'
    text = 'Rebrickable is paused: the daily budget is used up. ' + waits
    return ' '.join([text, *(r['gone'] for r in rows if r.get('gone'))])


def _lost_out_calls(db, run, wanted, http):
    """Run Lost Parts out calls for `wanted` and update `run['lost_out']` without writing the stage audit."""
    planned = run['lost_out']
    message, key_rejected = None, False
    try:
        recorder = _Recorder(adapters.adapter(db, SOURCE, http), db, run)
        reply = lost_parts_send.apply(db, recorder, planned, wanted)
    except KeyRejected as exc:
        if not hasattr(exc, 'partial'):      # refused before any row was taken up: the call could not be made
            return dict(status='failed', message=_message(exc)), dict(retry_at=None, key_rejected=False, budget_error=False)
        reply = dict(exc.partial)
        message = _message(exc)
        key_rejected = True
        reply['failed'] = list(reply['failed']) + [dict(r, reason=' '.join(filter(None, (message, r.get('gone'))))) for r in reply['remaining']]     # refused, not paused: what was not tried failed
        reply['remaining'] = []
    except WaitingForBudget as exc:
        return dict(status='failed', message=_message(exc)), dict(retry_at=exc.retry_at, key_rejected=False, budget_error=True)
    except (SourceError, ValueError) as exc:
        return dict(status='failed', message=_message(exc)), dict(retry_at=None, key_rejected=False, budget_error=False)
    for part in ('sent', 'failed', 'remaining'):
        for row in reply[part]:
            for i, old in enumerate(planned['rows']):
                if old['key'] == row['key']:
                    planned['rows'][i] = dict(row, outcome='sent' if part == 'sent' else 'failed' if part == 'failed' else 'waiting')
    counts = dict(sent=len(reply['sent']), failed=len(reply['failed']), waiting=len(reply['remaining']))
    if counts['waiting'] and not message:
        message = _paused_message(counts['waiting'], [*reply['failed'], *reply['remaining']])
    try:
        sync._store_plan(db, run, durable=True)      # what Rebrickable took is written down before anything else can fail
    except OSError as exc:
        LOG.warning('Lost Parts progress could not be written to the run: %s', type(exc).__name__)
        run['progress_unsaved'] = True
    status = _lost_status(counts)
    if status == 'failed' and not message:
        message = NONE_SENT
    result = dict(status=status, counts=counts, message=message, unsaved=bool(run.get('progress_unsaved')), failed=failed_entries(reply['failed']))
    return result, dict(retry_at=recorder.retry_at, key_rejected=key_rejected, budget_error=False)


def _audit_lost_out(db, run, counts):
    with transaction(db):
        audit(db, 'sync:' + SOURCE, 'send', None, dict(plan=run['id'], kind='lost_parts', counts={k: v for k, v in dict(sent=counts['sent'], failed=counts['failed'], paused=counts['waiting']).items() if v}))


def _apply_lost_out(db, run, wanted, http):
    result, _ = _lost_out_calls(db, run, wanted, http)
    if 'counts' in result:
        _audit_lost_out(db, run, result['counts'])
    return result


def audit_run(db, run, events, via, actor):
    # single place for a run's audit entry (the caller owns the transaction), use it rather than writing a copy
    audit(db, 'sync:' + run.get('source', SOURCE), 'run', None, dict(run=run['id'], events=events), via=via, actor=actor)


def pull_events(run):
    """The pull events of a run (the pull, the part-list pull and the Brickset fields), the ones its Undo takes back. Single place for this list, use it rather than writing a copy."""
    return [run['stages'][s]['event'] for s in ('pull', 'parts', 'fields') if (run['stages'].get(s) or {}).get('event') is not None]


def recorded_run(db, event_id):
    """The events of the run record that lists `event_id`, or None: a pull made outside a run (the API) has none (#837)."""
    for row in db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='run' ORDER BY id DESC"):      # no limit: an older run must not be undone by half
        try:
            value = json.loads(row['new_value']) if row['new_value'] else {}
        except ValueError:
            continue
        events = value.get('events', []) if isinstance(value, dict) else []
        if isinstance(events, list) and event_id in events:
            return list(events)
    return None


def undone_message(db, event_id):
    """What the page may say after `undo_run`: "Run undone." only when a run record named what belongs to the run."""
    return 'Run undone.' if recorded_run(db, event_id) else 'This pull was undone.'


def undo_run(db, event_id):
    """Undo a pull and the part-list pull of the same run in one step (the run is found by either event). Raises UndoBlocked, and undoes
    nothing, when something it wrote changed since."""
    from .. import undo as undoing
    ids = recorded_run(db, event_id) or [event_id]
    with transaction(db):
        for e in reversed(ids):
            undoing.undo_event(db, e)
    return ids


def _job_send_done(db, run):
    """Send again sent what the job could not: its send step is done, and the job keeps no error unless another stage still failed, in
    whole or in part."""
    job_id = run['job']
    left = any(st.get('status') in ('failed', 'partial') or (st.get('counts') or {}).get('key_rejected') for st in run['stages'].values())
    with transaction(db):
        db.execute("UPDATE job_step SET state='done', count=total, error=NULL, error_code=NULL, retry_at=NULL WHERE job_id=? AND name='send'", (job_id,))
        if not left:
            db.execute("UPDATE job SET error=NULL, error_code=NULL WHERE id=? AND state='done'", (job_id,))


def call_counts(db, source, since):
    """`(calls made, sends Brick Owl took)` of the replies recorded for `source` since `since`; single place, use it rather than writing a copy.
    A send is a POST endpoint (create, update, delete); everything else is a read; a refused write is still a call made. A later identical
    reply re-stamps its record, so a run keeps the counts it had when it was applied (`run['applied']['calls']`, #892)."""
    made, sends = db.execute("SELECT COUNT(*), COALESCE(SUM(kind IN ('collection/create_lot','collection/update','collection/delete_lot','wishlist/create_lot','wishlist/update','wishlist/delete_lot') AND status='success'), 0) FROM source_record WHERE source=? AND fetched_at>=?", (source, since)).fetchone()
    return made, sends


def run_calls(db, run):
    """The counts of a run: the stored ones, else counted from its start (`read_from`; a run saved before it had one: `created_at`)."""
    stored = (run.get('applied') or {}).get('calls') if isinstance(run.get('applied'), dict) else None
    return tuple(stored) if stored else call_counts(db, run.get('source', SOURCE), run.get('read_from') or run['created_at'])


def _add_calls(db, run, before, since):
    """The calls of a Send again join the run's stored counts (#892); false when the run stores none and is counted live."""
    if not (isinstance(run.get('applied'), dict) and run['applied'].get('calls')):
        return False
    run['applied']['calls'] = [a + b for a, b in zip(before, call_counts(db, run.get('source', SOURCE), since))]
    return True


_FINISHED_JOB_STATES = ('done', 'failed')


def _cut_off_writing(db, run):
    """True while a cut-off record of `run` is still to be written: it holds `cut_off` and its job is open. Without a job row nothing
    will write it, so a Send again is not held back for good (#1410)."""
    if not run.get('cut_off') or not run.get('job'):
        return False
    row = db.execute('SELECT state FROM job WHERE id=?', (run['job'],)).fetchone()
    return row is not None and row[0] not in _FINISHED_JOB_STATES


def retry_send(db, run_id, *, http=None, also=()):
    """Send again the rows of the run's send stage that did not go through (failed, paused or refused). The send plan keeps what was sent. Under
    the run's lock, so two requests do not send the same row twice: the second finds nothing left to retry. A row whose result is `unknown` (a send a
    restart cut off: it may have gone out) is sent again only when its key is in `also`; by default it is left."""
    # New branches go into helpers, not back into this body.
    with _Claim(db, run_id):
        run = sync.load_plan(db, run_id, 'run')
        if run.get('job') and not run.get('applied'):
            raise errors.ValidationFailed('This run is still running')
        if _cut_off_writing(db, run):
            raise errors.ValidationFailed("This run's record is still being written. Try again in a moment")
        send = load_plans(db, run)['send']
        stage = (run.get('stages') or {}).get('send')
        if not send or not stage or not stage.get('results'):
            raise errors.ValidationFailed('This run sent nothing that can be retried')
        again = _again(stage, also)
        if not again:
            if any(r['result'] == 'unknown' for r in stage['results']):
                raise errors.ValidationFailed('Only a row that may have gone out is left. Check it, then choose Send it too on that row')
            if run.get('job'):
                _job_send_done(db, run)      # an earlier Send again may have stored the run and then failed to write the job
            raise errors.ValidationFailed('Everything this run sent went through')
        before, since = run_calls(db, run), now().isoformat()
        try:
            result = sync.apply_send(db, send['id'], again, http=http)
        except Exception:
            if _add_calls(db, run, before, since):
                sync._store_plan(db, run)      # a Send again cut short still made its calls (#892)
            raise
        _add_calls(db, run, before, since)
        kept_unknown = [r for r in stage['results'] if r['result'] == 'unknown' and r['key'] not in again]    # a row left out stays as it was, whatever the send plan says of it
        left_keys = {r['key'] for r in kept_unknown}
        rows = [r for r in result['rows'] if r['key'] not in left_keys] + kept_unknown
        counts = sync._result_counts(rows)
        left = len(kept_unknown)
        if left:     # a row that may have gone out is still unchecked: the run stays interrupted, here and in the sync log
            run['stages']['send'] = dict(status='failed', message=INTERRUPTED_MESSAGE, counts=counts, rows=len(rows), results=rows,
                                         **({'cause': stage['cause']} if stage.get('cause') else {}))      # what cut it off stays on the card
            with transaction(db):
                audit(db, 'sync:' + run.get('source', SOURCE), 'send', None, dict(plan=send['id'], counts=counts, interrupted=True, run=run_id, pulls=pull_events(run)))
        else:
            run['stages']['send'] = _sent_again(rows, counts)
        sync._store_plan(db, run)      # the run first: if this fails, the job must not say more than the run does
        _sync_job_step(db, run)
        return run


def _refused_status(rows):
    """Single place for a send whose key was refused: `partial` when rows have gone, else `failed` (#1310, #1382). Use it rather than writing a copy."""
    return 'partial' if any(r.get('result') in sync.WENT for r in rows) else 'failed'


def _sent_again(rows, counts):
    """The send stage after a Send again that left nothing unchecked; a refused key is named, as after the first send."""
    refused = next((r for r in rows if r['result'] == 'key_rejected'), None)
    if refused is None:
        return dict(status=sync._send_status(rows), counts=counts, rows=len(rows), results=rows)
    return dict(status=_refused_status(rows), counts=counts, rows=len(rows), results=rows, message=refused.get('detail'))


def _again(stage, also):
    """Single place for the keys a Send again sends: the rows that did not go through, an `unknown` one only when its key is in `also`. Use it rather than writing a copy."""
    return [r['key'] for r in stage['results'] if r['result'] not in sync.WENT and (r['result'] != 'unknown' or r['key'] in set(also))]


def _sync_job_step(db, run):
    """Single place for the job's send step after a Send again, use it rather than writing a copy."""
    if not run.get('job'):
        return
    results = run['stages']['send']['results']
    if all(r['result'] in sync.WENT for r in results):
        _job_send_done(db, run)
        return
    sent = sum(1 for r in results if r['result'] in sync.WENT)      # some rows still failed: the step counts what has gone out so far, and the job keeps its error
    with transaction(db):
        db.execute("UPDATE job_step SET count=? WHERE job_id=? AND name='send'", (sent, run['job']))


def figures_check(db, run):
    """Frame 24 (#798): the minifigures check of a run, from what is stored here and never from a call. Rebrickable derives a set's minifigures
    from the set's latest part list; a copy that holds fewer live figure lines than that list is named. It covers the owned sets the run covers
    (the sets picked, or those with a difference while none is picked) that have a copy. Nothing is changed on either side. Returns
    `[dict(item_id, number, name, missing, copies)]`: `missing` is the most figures one copy lacks, `copies` how many copies lack any."""
    if run.get('source', SOURCE) != SOURCE or (run['directions'].get('figures') or 'check') != 'check' or run['directions']['owned'] == 'off':
        return []
    picked = picked_ids(run)
    ids = sorted(picked if picked is not None else {c['item_id'] for c in run['candidates'] if c.get('differs', True)})
    # new branches go into the helpers, not back into this body
    names = sync._names(db, ids)
    catalogue = sync.has_catalogue(db)
    out = []
    for item_id in ids:
        listed = _listed_figures(db, item_id, catalogue)
        if not listed:
            continue
        lacks = _copy_lacks(db, item_id, listed)
        if any(lacks):
            number, name = names.get(item_id, (None, None))
            out.append(dict(item_id=item_id, number=number, name=name, missing=max(lacks), copies=sum(1 for n in lacks if n), held=len(lacks)))
    return out


def _listed_figures(db, item_id, catalogue):
    """`{figure id: quantity}` of a set's latest catalogue part list, else of the newest Rebrickable fetch (empty when neither is held);
    single place, use it rather than writing a copy."""
    inventory = db.execute('SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL', (item_id,)).fetchone() if catalogue else None
    if inventory:
        return {r[0]: r[1] for r in db.execute('SELECT item_id, quantity FROM catalogue.inventory_figure WHERE inventory_id=?', (inventory[0],))}
    fetched = db.execute("SELECT id, source FROM main.fetched_inventory WHERE item_id=? AND is_latest=1 AND source='rebrickable_api' ORDER BY fetched_at DESC, id DESC", (item_id,)).fetchone()
    if fetched:
        return {r[0]: r[1] for r in db.execute('SELECT item_id, quantity FROM main.fetched_inventory_figure WHERE fetched_inventory_id=?', (fetched[0],))}
    return {}


def _copy_lacks(db, item_id, listed):
    """How many of the `listed` figures each live copy of the set lacks, one number per copy in id order; single place, use it rather than writing a copy."""
    lacks = []
    for copy in db.execute('SELECT id FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY id', (item_id,)).fetchall():
        have = {r[0]: r[1] for r in db.execute(
            'SELECT item_id, sum(quantity - missing) FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL GROUP BY item_id', (copy['id'],))}
        lacks.append(sum(max(0, quantity - have.get(figure, 0)) for figure, quantity in listed.items()))
    return lacks
