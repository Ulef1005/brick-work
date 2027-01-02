"""Standalone admin services shared by CLI and browser; core store only."""
import os
import logging
from contextlib import closing, contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3



def _media_root():
    from ..core.media import root_for
    return root_for(brickwork_path())


def open_collection(read_only=False, require_catalogue=True):
    """The single place a web page opens the collection (core.admin.database on the configured path); use it rather than writing a copy."""
    from ..core import admin
    return admin.database(brickwork_path(), read_only=read_only, require_catalogue=require_catalogue)


def _settings_db(read_only=False):
    from ..core.connect import connect
    return closing(connect(brickwork_path(), read_only=read_only, require_catalogue=False))


def settings_show():
    """Every preference with the value in force: the price preferences, retail country, display currency, source order, import order, freshness."""
    with _settings_db(True) as db:
        from ..core import admin
        return admin.settings(db)


def settings_set(key, value):
    """`brickwork settings set <key> <value>`: a price preference, the retail country, the source priority or one import order."""
    from ..core import admin
    from ..core.pipeline import validate_priority, STEPS, TYPES
    from ..core.sources.base import audit_origin
    with _settings_db() as db, audit_origin('cli'):
        if key in ('part_list_grouping', 'rebrickable_lost_parts_rule', 'language'):
            admin.patch_settings(db, {key: value})
            return {key: value}
        if key == 'part_group_overrides':
            parsed = json.loads(value)
            admin.patch_settings(db, {key: parsed})
            return {key: admin.settings(db)[key]}
        if key == 'source_priority':
            parsed = json.loads(value)
            validate_priority(parsed)
            current = admin.settings(db)
            admin.save_settings(db, current['retail_country'], parsed, [])
            return {key: parsed}
        if key.startswith('import_order:'):
            kind = key.removeprefix('import_order:')
            parsed = json.loads(value)
            if kind not in TYPES or not isinstance(parsed, list) or any(not isinstance(s, str) for s in parsed) \
                    or len(parsed) != len(STEPS) or set(parsed) != set(STEPS):
                raise ValueError('import order must contain all six steps once')
            admin.patch_settings(db, {'import_order': {kind: parsed}})
            return {key: parsed}
        if key not in ('retail_country', 'bricklink_region', 'bricklink_currency', 'incomplete_discount_pct'):
            raise ValueError('unsupported setting')
        if key == 'retail_country':
            if value not in admin.COUNTRIES:
                raise ValueError('unsupported retail country')
            admin.save_settings(db, value, None, [])
            return {key: value}
        from ..core.price_settings import save
        if key == 'incomplete_discount_pct' and not str(value).strip().isdigit():
            raise ValueError('incomplete_discount_pct must be an integer from 0 to 95')    # not a raw int() error (#152)
        return save(db, {key: int(value) if key == 'incomplete_discount_pct' else value})


def brickwork_path():
    from ..core.pipeline import database_path
    return database_path()


def store4_paths():
    """store4's `Paths` for the collection this app opens: the catalogue, the downloads and the BrickLink lists sit beside it."""
    from ..core.connect import catalogue_path
    from ..store4.cli import Paths
    path = brickwork_path()
    paths = Paths(path.parent)
    paths.collection, paths.catalogue = path, catalogue_path(path)
    return paths


def catalogue_status():
    """The catalogue and its activation as `python -m brickwork.store4 catalogue status` reports them."""
    from ..store4.cli import do_status
    return do_status(store4_paths())


def catalogue_import_bricklink(directory):
    """Build a catalogue with the BrickLink item lists of DIRECTORY, activate and reconcile (store4's `catalogue import bricklink`)."""
    from ..store4.cli import do_import_bricklink
    return do_import_bricklink(store4_paths(), directory)


def migrate4(argv):
    """`brickwork migrate4 ...`: store4's migration of a 3.3 collection into a new 4.0 file (the arguments are `store4 migrate`'s)."""
    from ..store4 import cli as store4
    return store4.main(['migrate', *argv])


def _writable_collection():
    """Refuse a read-only instance and a missing collection, before a command writes anything."""
    from ..api import read_only
    if read_only():
        raise ValueError('Read only instance')
    if not brickwork_path().is_file():
        raise ValueError("Run 'brickwork setup' first")


@contextmanager
def _custom_set_writing():
    """The collection for one `brickwork custom-set` command, with the origin its event records."""
    from ..core import admin
    from ..core.sources.base import audit_origin
    _writable_collection()
    with open_collection() as db, audit_origin('cli'):
        via, actor = admin.origin()
        yield db, dict(via=via, actor=actor)


def _read_file(file, limit):
    """The bytes of the file at `file`, at most one more than `limit`, so a larger file is refused as too large and not read whole."""
    try:
        with Path(file).open('rb') as source:
            return source.read(limit + 1)
    except OSError:
        raise ValueError(f'Cannot open the file: {file}') from None


def _parts_of(db, file):
    """The parts list of the file at `file`, with nothing confirmed."""
    from ..core import custom_items, model_parts
    content = _read_file(file, model_parts.MAX_MODEL_BYTES)
    return custom_items.chosen_parts(db, content, Path(file).name)


def custom_set_add(name, number=None, own_design=False, designer=None, link=None, licence=None, condition=None, note=None, parts=None,
                   photo=None, instructions=None):
    """`brickwork custom-set add NAME`: a custom set and its first copy, with `--parts` from a parts list, `--photo` and `--instructions`."""
    from .. import limits
    from ..core import custom_items
    with _custom_set_writing() as (db, origin):
        read = None if parts is None else _parts_of(db, parts)
        picture = None if photo is None else _read_file(photo, 15 * limits.MB)
        booklet = None if instructions is None else _read_file(instructions, 20 * limits.MB)
        made = custom_items.add(db, name=name, number=number, own_design=own_design, designer=designer, link=link, licence=licence,
                                condition=condition, note=note, parts=read, photo=picture, instructions=booklet, **origin)
        return made if read is None else dict(made, parts=custom_items.counts(read))


def custom_set_change(current, name=None, number=None, designer=None, link=None, licence=None):
    """`brickwork custom-set change NUMBER`: the set that has the number `current` now, in any case of letters."""
    from ..core import custom_items
    with _custom_set_writing() as (db, origin):
        found = custom_items.find(db, current)
        if len(found) != 1:
            raise ValueError(f'No custom set has the number {current}')
        return custom_items.change(db, found[0], name=name, number=number, designer=designer, link=link, licence=licence, **origin)


def custom_set_undo(event_id):
    """`brickwork custom-set undo EVENT_ID`."""
    from ..core import collection
    with _custom_set_writing() as (db, _):
        done = collection.undo(db, event_id)
        return dict(message='Already undone' if (done or {}).get('already_undone') else 'Undone')


def _trivia_store(file):
    """Read the whole file, then write it: a refused file leaves the facts there are untouched. Unknown and ambiguous set numbers are only listed."""
    from ..core import trivia_file
    facts = trivia_file.parse(_read_file(file, trivia_file.MAX_BYTES))
    lines = {}
    for fact in facts:
        lines.setdefault(fact['set'], []).append(fact['line'])
    numbers = sorted(lines)
    unknown, ambiguous = [], []
    with open_collection(read_only=True, require_catalogue=False) as db:
        for number in numbers:
            found = trivia_file.sets_of(db, number)
            if not found:
                unknown.append(number)
            elif len(found) > 1:
                ambiguous.append({'set': number, 'lines': lines[number]})
    trivia_file.write(facts)
    return {'facts': len(facts), 'sets': len(numbers), 'unknown_sets': unknown, 'ambiguous': ambiguous}


def trivia_import(file):
    """`brickwork trivia import FILE`: the first file of researched facts; it never takes the place of one."""
    from ..core import trivia_file
    _writable_collection()
    with trivia_file.changing():
        if os.path.lexists(trivia_file.path()):
            raise ValueError("There are researched facts already. Use 'brickwork trivia replace' to put this file in their place.")
        return _trivia_store(file)


def trivia_replace(file):
    """`brickwork trivia replace FILE`: this file in the place of the researched facts, if there are any."""
    from ..core import trivia_file
    _writable_collection()
    with trivia_file.changing():
        return _trivia_store(file)


def trivia_remove():
    """`brickwork trivia remove`."""
    from ..core import trivia_file
    _writable_collection()
    with trivia_file.changing():
        return {'removed': trivia_file.remove()}


def _sets(db, numbers):
    """The set items for typed numbers; with none, every identified set held or wanted."""
    from ..core import items
    if numbers:
        found = []
        for number in numbers:
            matches = [m for m in items.find(db, 'set', number) if m['matched_by'] == 'born']
            if len(matches) != 1:
                raise ValueError(f'{number} is not a set Brick Work knows')
            found.append(matches[0]['item_id'])
        return list(dict.fromkeys(found))
    return [r[0] for r in db.execute("""SELECT DISTINCT i.id FROM main.item i WHERE i.kind='set' AND i.born_key IS NOT NULL AND i.merged_into IS NULL AND (
        EXISTS(SELECT 1 FROM main.copy c WHERE c.item_id=i.id AND c.archived_at IS NULL)
        OR EXISTS(SELECT 1 FROM main.wish w WHERE w.item_id=i.id AND w.archived_at IS NULL)) ORDER BY i.id""")]


def _run_steps(numbers, steps):
    """Queue `steps` for each set and run the jobs here, in this process (the source handlers are registered for it)."""
    from ..core import source_ops
    from ..core.connect import connect
    from ..core.pipeline import Pipeline
    from ..core.sources.base import audit_origin
    from ..core.transaction import transaction
    source_ops.register_handlers()
    with closing(connect(brickwork_path())) as db, audit_origin('cli'):
        ids = _sets(db, numbers)
        with transaction(db):
            jobs = [Pipeline(db).queue_steps(i, steps, via='cli') for i in ids]
        return [Pipeline(db).run(job) for job in jobs]


def prices_refresh(set_num):
    """Fetch BrickLink prices for one set now (`market_price` step); the job is on the Jobs page."""
    job, = _run_steps([set_num], ('market_price',))
    return {'set_num': set_num, 'ok': job['state'] == 'done', 'state': job['state'], 'job': job['id']}


def brickset_refresh(sets):
    """Fetch Brickset's properties and retail price (`metadata` step) for the given sets, or for every set held or wanted."""
    jobs = _run_steps(sets, ('metadata',))
    state = 'done' if all(j['state'] == 'done' for j in jobs) else next(j['state'] for j in jobs if j['state'] != 'done')
    return {'sets': sets or [str(j['item_id']) for j in jobs], 'state': state, 'jobs': [j['id'] for j in jobs]}


def import_bricktracker(source=None, plan_only=False, plan_id=None, decisions=None):
    """Plan a BrickTracker import, apply it unless --plan-only, or apply a stored plan."""
    from ..core.connect import connect
    from ..core.importer import bricktracker
    from ..core.sources.base import audit_origin
    choices = json.loads(Path(decisions).read_text()) if decisions else None
    with closing(connect(brickwork_path())) as db, audit_origin('cli'):
        if plan_id is None:
            plan = bricktracker.plan(db, source)
            if plan_only:
                return {key: plan[key] for key in ('id', 'schema', 'fresh', 'summary', 'unplaced')}
            plan_id = plan['id']
        return bricktracker.apply(db, plan_id, choices)


def sync_command(source, action, plan_id=None, tick=None, owned=None, wishlist=None, send_to=None, wish_list=None,
                 username=None, prompt=None, lost_parts=None, pick=None):
    """`brickwork sync <source> <action>`: status, lists, link, pull, send, connect, paste, remove, test.

    connect asks for the password and paste for the token/hash without echo; neither is ever an argument.
    `lost_parts` (on or off) is the remembered switch "Bring in Lost Parts" of a Rebrickable pull (link or pull plan); `pick` is
    `SET_NUMBER=COPY_ID` for a set with several copies when applying a plan (#457).
    """
    import getpass
    from ..core.connect import connect
    from ..core import sync
    from ..core.sources.base import audit_origin
    prompt = prompt or getpass.getpass
    with closing(connect(brickwork_path())) as db, audit_origin('cli'):
        if action == 'status':
            return sync.status(db, source)
        if action == 'lists':
            return sync.lists(db, source)
        if action == 'link':
            options = {k: v for k, v in dict(owned=owned, wishlist=wishlist, send_to=send_to, wish_list=wish_list,
                                             lost_parts=None if lost_parts is None else lost_parts == 'on').items()
                       if v is not None}
            return sync.link(db, source, options)
        if action == 'connect':
            if not username:
                raise ValueError('Give --username; the password is asked for')
            return sync.connect(db, source, username, prompt('Password: '))
        if action == 'paste':
            return sync.paste(db, source, prompt('Token or hash: '))
        if action == 'remove':
            return sync.remove(db, source)
        if action == 'test':
            return sync.test(db, source)
        if action == 'pull':
            if plan_id:
                picks = dict(p.split('=', 1) for p in pick or [])
                return sync.apply_pull(db, plan_id, tick, picks=picks or None)
            return sync.plan_pull(db, source, lost_parts_switch=None if lost_parts is None else lost_parts == 'on')
        if plan_id:
            return sync.apply_send(db, plan_id, tick)
        return sync.plan_send(db, source)


def sources_status():
    from ..core import source_ops
    if not brickwork_path().exists():
        # Status must not create a database merely to report unset/unused keys.
        result = {}
        for source, client in source_ops.clients().items():
            instance = client(None)
            result[source] = dict(key='set' if instance.configured() else 'unset', key_state=instance.status_key(),
                                  budget=instance.daily_budget, used_today=0, last_success=None)
        return result
    with open_collection(read_only=True, require_catalogue=False) as db:
        return {source: source_ops.view(db, source) for source in source_ops.clients()}


def import_item(item_type, item_no, progress=None):
    """Queue the normal import of an item (a BrickLink type letter and a number) and run it here."""
    from ..core import items, source_ops
    from ..core.connect import connect
    from ..core.pipeline import Pipeline
    from ..core.sources.base import audit_origin
    from ..core.transaction import transaction
    source_ops.register_handlers()
    with closing(connect(brickwork_path())) as db, audit_origin('cli'):
        found = items.find(db, items.kind_of_type(item_type), item_no)
        born = [f for f in found if f['matched_by'] == 'born']
        if len(born) != 1 and len(found) != 1:
            raise ValueError(f'{item_no} is not one item Brick Work knows' if not found else f'{item_no} names several items · give the Rebrickable number')
        with transaction(db):
            job = Pipeline(db).queue_steps((born or found)[0]['item_id'], via='cli')
        return Pipeline(db).run(job)


def jobs_list(failed=False):
    from ..core.connect import connect
    from ..core.pipeline import Pipeline
    with closing(connect(brickwork_path())) as db:
        return Pipeline(db).list_jobs(failed)


def jobs_retry(job, step=None, progress=None):
    from ..core import source_ops
    from ..core.pipeline import retry
    from ..core.instruction_scan import KIND as SCAN_KIND
    from ..core.instruction_thumbnails import runner_for
    source_ops.register_handlers()
    with open_collection() as db:
        row = db.execute('SELECT kind FROM main.job WHERE id=?', (job,)).fetchone()
        if row and row['kind'] in ('instruction_download', 'instruction_thumbnail', SCAN_KIND):
            return runner_for(db, row['kind']).retry(job, step)
    return retry(job, step, path=brickwork_path())


# 4.1b: the web adapter and CLI share the new-store services.
KEY_LABELS = {'key': 'API key', 'token_value': 'Token'}
PICTURE_ROWS = (('Sets and wishlist', 'set'), ('Minifigures', 'minifigure'), ('Parts per colour', 'part'))
PICTURE_NAMES = {'rebrickable_dump': 'Rebrickable catalogue', 'bricklink': 'BrickLink', 'rebrickable_api': 'Rebrickable API'}
CATALOGUE_KINDS = (('set', 'Sets'), ('minifigure', 'Minifigures'), ('part', 'Parts'), ('instructions', 'Instructions'), ('box', 'Boxes'),
                   ('gear', 'Gear'), ('book', 'Books'), ('catalog', 'Catalogues'))


def _field_label(name):
    return KEY_LABELS.get(name) or name.replace('_', ' ').capitalize()


def _source_row(row, key_fields, rejected):
    """The row, pill and banners of one source. Single place, use it rather than writing a copy."""
    from .formatting import short_stamp
    banners = []
    source = row['source']
    name = row['name'] if row.get('name') and row['name'] != source else source.replace('_', ' ').capitalize()
    keyed = source in key_fields
    configured = bool((row.get('key_state') or {}).get('configured'))
    if source == rejected:
        pill = ('danger', 'Rejected')
        banners.append(('danger', name + ' key rejected.' + (' Prices are not updating.' if source == 'bricklink' else '')))
    elif not keyed:
        pill = ('neutral', 'No key needed')
    else:
        pill = ('success', 'Configured') if configured else ('neutral', 'Not set')
    used, budget = row.get('used_today') or 0, row.get('budget')
    exhausted = budget is not None and budget > 0 and used >= budget
    if exhausted and row.get('enabled'):
        banners.append(('warning', name + ' budget used up for today. ' + ('Price updates' if source == 'bricklink' else 'Updates') + ' wait until 00:00 UTC.'))
    error = row.get('last_error')
    return dict(source=source, name=name, pill=pill, enabled=bool(row.get('enabled')), exhausted=exhausted,
        budget=f"{used} / {budget if budget is not None else 'No cap'}", used=used,
        success=short_stamp(row.get('last_success'), True) if row.get('last_success') else None,
        error=(str(error['error']) + ' · ' + short_stamp(error['updated_at'])) if error else None), banners


def _key_card(source, state, card, result, rejected, refused, key_entry, replace, restore_note):
    """The mode, pill and message of one key card (removed, env, stored, disabled or entry). Single place, use it rather than writing a copy."""
    if result.get('source') == source and result.get('state') == 'removed':
        card.update(mode='removed', pill=('neutral', 'Removed'), event=result.get('event'))
    elif state.get('configured') and state.get('origin') == 'env':
        card.update(mode='env', pill=('danger', 'Rejected') if source == rejected else ('success', 'Configured'),
                    message=result.get('message') if source == refused else None)
    elif state.get('configured') and not (replace == source and key_entry):
        card.update(mode='stored', pill=('danger', 'Rejected') if source == rejected else ('success', 'Configured'),
                    can_replace=bool(key_entry),
                    message=(('New key rejected: ' + result.get('message') + ' · the saved key is unchanged')
                             if result.get('replacement') else result.get('message') + restore_note) if source == refused else None)
    elif not key_entry:
        card.update(mode='disabled', pill=('neutral', 'Not set'))
    elif source == refused:
        card.update(mode='entry', pill=('danger', 'Rejected'), message=result.get('message'))
    else:
        card.update(mode='entry', pill=('success', 'Configured') if state.get('configured') else ('neutral', 'Not set'),
                    replacing=bool(state.get('configured')))
    return card


def _catalogue_block(catalogue):
    """The catalogue dict the page shows. Single place, use it rather than writing a copy."""
    from .formatting import short_stamp
    counts = catalogue.get('counts') or {}
    loaded = bool(catalogue.get('available'))
    return dict(loaded=loaded, activated=catalogue['activated'], reconciled=catalogue['reconciled'],
                stamp=short_stamp(catalogue.get('last_built'), True) if catalogue.get('last_built') else None,
                reconciled_stamp=short_stamp(catalogue['last_reconciled'], True) if catalogue.get('last_reconciled') else None,
                types=sum(1 for v in counts.values() if v), names=f"{sum(counts.values()):,}" if loaded else '0',
                colours=catalogue['colours']['total'], gap=catalogue['colours']['total'] - catalogue['colours']['with_rgb'],
                with_rgb=catalogue['colours']['with_rgb'], bricklink_items=f"{catalogue['bricklink_items']:,}",
                bricklink_loaded=bool(catalogue['bricklink_items']), commands=catalogue['commands'], path=catalogue['path'],
                rows=[(label, f"{counts.get(kind, 0):,}" if loaded else '0') for kind, label in CATALOGUE_KINDS])


def catalogues_view(data, key_fields, key_entry, result=None, replace=None):
    """Everything the Catalogues & keys page shows, prepared once; no key value is ever read.

    `result` is the one-shot outcome of the last key action ({source, state, message|event}).
    New branches go into its helpers, not back into this body.
    """
    from ..core.pipeline import NAMES
    from .formatting import short_stamp
    result = result or {}
    refused = result.get('source') if result.get('state') == 'rejected' else None
    # A refused replacement leaves the saved key as it was: only the card reports it.
    rejected = None if result.get('replacement') else refused
    restore_note = ' · The earlier key could not be restored; use Test key to check the stored key.' if result.get('restore_failed') else ''
    sources, banners = [], []
    for row in data['sources']:
        entry, found = _source_row(row, key_fields, rejected)
        sources.append(entry)
        banners.extend(found)
    keys = []
    for source, fields in key_fields.items():
        row = next((r for r in data['sources'] if r['source'] == source), {})
        state = row.get('key_state') or {}
        name = next((s['name'] for s in sources if s['source'] == source), source.capitalize())
        card = dict(source=source, name=name, fields=[(f, _field_label(f)) for f in fields], message=None,
                    saved=short_stamp(state.get('saved_at')) if state.get('saved_at') else None)
        keys.append(_key_card(source, state, card, result, rejected, refused, key_entry, replace, restore_note))
    if not any(c['mode'] in ('env', 'stored') for c in keys):
        banners.append(('warning', 'No keys yet. Names, prices and pictures need at least a Rebrickable key.'))
    catalogue = data['catalogue']
    loaded = bool(catalogue.get('available'))
    freshness = []
    for rule in data['freshness']:
        days = rule['max_age_days']
        freshness.append(dict(label=NAMES.get(rule['source']) or rule['source'].capitalize(), kind=rule['kind'],
                              days=None if days is None else f"{days} {'day' if days == 1 else 'days'}"))
    order = (data.get('priority') or {}).get('pictures', {})
    pictures = [(label, [PICTURE_NAMES.get(s.split(':')[0], s) for s in order.get(kind, order.get('*', []))]) for label, kind in PICTURE_ROWS]
    if loaded and not catalogue['activated']:
        banners.append(('warning', 'The catalogue is not activated yet. Run the command below once; nothing can be added until then.'))
    return dict(sources=sources, key_cards=keys, banners=banners, pictures=pictures, freshness=freshness,
                catalogue=_catalogue_block(catalogue))


def tools_read(page, group=None):
    # New branches go into the page helpers, not back into this body.
    from ..core import admin
    with open_collection(read_only=True, require_catalogue=False) as db:
        if page == 'values':
            return admin.value_rows(db, group)
        if page == 'settings':
            from ..core import part_groups, pictures
            from ..core.sync import lost_parts
            return {**admin.settings(db), 'lost_parts_rules': lost_parts.RULES, 'pictures': pictures.state(db), 'bricklink_list': bricklink_list_switch(db),
                    'grouping': part_groups.editor(db)}
        if page == 'statistics':
            return admin.statistics(db)
        if page == 'database':
            from .formatting import short_stamp
            last = admin.last_check(db)
            if last:
                last['stamp'] = short_stamp(last.get('checked_at'), True)
            return {'last': last}
        if page == 'refresh':
            return admin.stale_prices(db)
        if page == 'jobs':
            return _jobs_page(db)
        if page == 'unresolved':
            from ..core import identity_admin
            from . import custom_lines
            return dict(items=admin.unresolved(db, _media_root()), colours=identity_admin.colour_choices(db), custom_lines=custom_lines.groups(db))
        if page == 'history':
            return admin.history(db)
        if page == 'instructions':
            return admin.instruction_overview(db)
        if page == 'catalogues':
            return _catalogues_page(db)
        return _hub_page(db)


def _job_interrupted(job, live):
    """Single place for the 'job is interrupted' rule, use it rather than writing a copy: running and its owner is not alive (no owner row counts as not alive)."""
    return job['state'] == 'running' and not live.get(job['id'], False)


def _jobs_page(db):
    from ..api2.items import snapshot
    from ..core import admin, items, models3d
    from ..core.pipeline import batches as bulk, owner_pid_alive
    from .formatting import short_stamp
    with snapshot(db):                                          # #1250: owners and jobs from one state, so a claim between them is not 'interrupted'
        owners = db.execute('SELECT job_id, pid, boot_id, start_ticks FROM job_owner').fetchall()
        jobs = admin.jobs(db, batches=False)
    live = {job: owner_pid_alive(pid, boot, ticks, path=brickwork_path(), job=job) for job, pid, boot, ticks in owners}
    # #1250 review: an owner found gone after the snapshot may have finished its job meanwhile; only a job still running now is interrupted
    gone = [job['id'] for job in jobs if _job_interrupted(job, live)]
    running = {r[0] for r in db.execute("SELECT id FROM job WHERE state='running' AND id IN (SELECT value FROM json_each(?))", (json.dumps(gone),))} if gone else set()
    live.update({job_id: True for job_id in gone if job_id not in running})
    found = bulk(db)
    labels = items.labels(db, {(f['item_id'], None) for b in found for f in b['failures'] if f['item_id'] is not None})
    for b in found:
        b['label'] = BATCH_LABELS.get(b['batch'].rsplit('-', 1)[0], 'Bulk refresh')
        b['models'] = models3d.batch_summary(db, b['batch']) if b['batch'].rsplit('-', 1)[0] == 'models-check' else None
        b['started'] = short_stamp(b['created_at'], True)
        b['retry_text'] = short_stamp(b['retry_at'], True) if b['retry_at'] else None
        for f in b['failures']:
            label = labels.get((f['item_id'], None))
            f['item_label'] = label.text if label else f"item {f['item_id']}"
    return dict(total=admin.count_jobs(db, batches=False), batches=found, jobs=[{**job, 'interrupted': _job_interrupted(job, live)} for job in jobs])


def _catalogues_page(db):
    from ..core import admin, source_ops
    sources = []
    for source in source_ops.clients():
        last = db.execute("SELECT error,updated_at FROM job WHERE source=? AND error IS NOT NULL ORDER BY updated_at DESC LIMIT 1", (source,)).fetchone()
        sources.append({**source_ops.view(db, source), 'last_error': dict(last) if last else None})
    settings = admin.settings(db)
    return dict(sources=sources, catalogue=catalogue_card(db), freshness=settings['freshness'], priority=settings['priority'])


def _models_setup3d():
    """The 3D model setup state for Tools & Admin, or None when nothing is missing or model fetching is off."""
    from .model_views import setup3d_state
    try:
        state = setup3d_state(store4_paths())
    except OSError:                                                     # an unreadable library folder must not take the admin page down
        return None
    return None if state is None or state['fetching_off'] else state


def _hub_page(db):
    from ..core import admin, custom_match, models3d, pictures, site_builds
    from .formatting import short_stamp
    # #460: the hub leads with the two refreshes, so it also reads what the picture dialog adds up and whether prices have a key.
    state = pictures.state(db)
    missing = models3d.sets_without_model(db, wished=True)
    fan_builds = site_builds.list_state(db)
    fan_builds['fetched_text'] = short_stamp(fan_builds['fetched_at']) if fan_builds['fetched_at'] else None
    return dict(stale=len({r['item_id'] for r in admin.stale_prices(db)}), jobs=admin.count_jobs(db), unresolved=admin.count_unresolved(db) + custom_match.count_open(db),
                instructions=db.execute('SELECT count(*) FROM instruction_file WHERE archived_at IS NULL').fetchone()[0],
                missing=sum(row['missing'] for row in state['summary']), pictures={**state, 'matrix': pictures.matrix(db)},
                models_missing=len(missing), models_wished_only=len(models3d.wished_only(db, missing)),
                models_none_yet=len(models3d.sets_without_repository_model(db, wished=True)), models_setup3d=_models_setup3d(), price_key=bricklink_list_switch(db)['key'],
                fan_builds=fan_builds)


def catalogue_build_rows(db):
    """The collection's activated catalogue builds (id, kind, activated_at, reconciled_at) in id order. Single place, use it rather than writing a copy."""
    return [dict(zip(('id', 'kind', 'activated_at', 'reconciled_at'), r)) for r in db.execute('SELECT id,kind,activated_at,reconciled_at FROM main.catalogue_build ORDER BY id')]


def catalogue_card(db):
    """What the Catalogues & keys page says of the catalogue: whether it is attached and activated, when it was built and reconciled, what
    it holds, the BrickLink item lists, and (when something is missing) the command that fixes it. Reads database rows and one directory
    listing; it opens no download file."""
    from ..core.connect import catalogue_path
    from ..store4.connect import has_catalogue
    path = brickwork_path()
    data = path.resolve().parent
    fix = f'python -m brickwork.store4 --data {data} '
    card = dict(available=has_catalogue(db), path=str(catalogue_path(path)), builds=[], counts={}, colours=dict(total=0, with_rgb=0),
                bricklink_items=0, activated=False, reconciled=False, last_built=None, last_reconciled=None, commands=[])
    builds = catalogue_build_rows(db)
    card.update(builds=builds, activated=bool(builds), reconciled=bool(builds) and all(b['reconciled_at'] for b in builds),
                last_reconciled=max((b['reconciled_at'] for b in builds if b['reconciled_at']), default=None))
    if not card['available']:
        card['commands'] = [('Get the catalogue', fix + 'catalogue download'), ('Build it', fix + 'catalogue import')]
        return card
    card['last_built'] = db.execute('SELECT max(finished_at) FROM catalogue.build').fetchone()[0]
    card['counts'] = dict(db.execute('SELECT kind,count(*) FROM catalogue.item WHERE retired_at IS NULL GROUP BY kind'))
    card['colours'] = dict(db.execute('SELECT count(*) AS total,count(rgb) AS with_rgb FROM catalogue.color WHERE retired_at IS NULL').fetchone())
    card['bricklink_items'] = db.execute('SELECT count(*) FROM catalogue.bricklink_item').fetchone()[0]
    # A newer build the collection has not recorded yet (an update stopped before activation) needs the same command.
    card['unactivated'] = [r[0] for r in db.execute('SELECT id FROM catalogue.build WHERE id NOT IN (SELECT id FROM main.catalogue_build) ORDER BY id')]
    card['activated'] = card['activated'] and not card['unactivated']
    if not card['activated']:
        card['commands'] = [('Activate the catalogue', fix + 'catalogue reconcile')]
    elif not card['reconciled']:
        card['commands'] = [('Reconcile the collection with the catalogue', fix + 'catalogue reconcile')]
    return card


def identity_write(db, *, action, item=None, target=None, number=None, link=None, kind=None, provider=None, reason=None, event=None, colour=None, merge=None, stock=None,
                   line=None, by_hand=None):
    """One decision of the Unresolved screen (`core/identity_admin`); returns the result, which carries the event id for Undo."""
    from ..core import errors, identity_admin as identity
    if action == 'undo':
        return identity.undo_save(db, int(event))
    if action in ('match_line', 'refuse_line'):
        from . import custom_lines
        return custom_lines.write(db, action=action, line=line, item=item, colour=colour, by_hand=by_hand)
    if action == 'merge':
        item = int(item)
        survivor = int(target) if target else identity.find_target(db, item, number)
        return identity.merge_item(db, item, survivor)
    if action == 'change_variant':
        return identity.change_item_variant(db, int(item), int(target))
    if action == 'confirm':
        return identity.confirm_link(db, int(link))
    if action == 'reject':
        return identity.reject_link(db, int(link))
    if action == 'choose':
        return identity.choose_link(db, int(link))
    if action == 'reject_all':
        return identity.reject_links(db, int(item))
    if action == 'link':
        return identity.add_link(db, int(item), number)
    if action == 'prefer':
        return identity.set_preferred(db, int(link), int(colour) if colour else None, int(item) if item else None)
    if action == 'unmerge':
        return identity.unmerge_item(db, int(merge))
    if action == 'settle':
        return identity.settle_status(db, int(item), provider, reason)
    if action == 'move_kind':
        return identity.move_item_kind(db, int(item), kind)
    if action == 'change_colour':
        if colour is None:
            raise errors.ValidationFailed('Choose a colour')
        if stock is None:
            raise errors.Conflict('This row is no longer in the list')
        return identity.change_stock_colour(db, stock, colour)
    raise errors.ValidationFailed('Unknown action')


def identity_batch(db, changes):
    """Save up to 200 decisions of the Unresolved screen under one operation key; refused items are reported and do not roll back the others."""
    from ..core import admin, errors
    if not isinstance(changes, list) or not changes or len(changes) > 200 or any(not isinstance(c, dict) for c in changes):
        raise errors.ValidationFailed('Nothing was saved. Check the values and try again.')
    allowed = ('action', 'item', 'target', 'number', 'link', 'kind', 'provider', 'reason', 'event', 'colour', 'merge', 'stock')
    cleaned = [{k: c[k] for k in allowed if k in c} for c in changes]
    for change in cleaned:
        if not change.get('action') or change.get('action') in ('undo', 'match_line', 'refuse_line'):
            raise errors.ValidationFailed('Unknown action')
    for change in cleaned:
        for field in ('number', 'link'):
            if isinstance(change.get(field), (int, float)) and not isinstance(change[field], bool):
                change[field] = str(change[field])
    saved, refused = [], []
    with admin.operation():
        for i, change in enumerate(cleaned):
            try:
                result = identity_write(db, **change)
            except errors.BrickWorkError as exc:
                refused.append(dict(index=i, reason=str(exc)))
            except Exception:
                # A failing change must not hide the results of the others, so every failure is caught per change here and logged with its traceback.
                logging.getLogger(__name__).exception('identity batch change %s failed', i)
                refused.append(dict(index=i, reason='This change could not be saved.'))
            else:
                saved.append(dict(index=i, event_id=result.get('event_id') if isinstance(result, dict) else None))
    return dict(saved=saved, refused=refused, event_id=saved[0]['event_id'] if saved else None)


def tools_write(operation, **args):
    from ..core.sources.base import audit_origin
    with audit_origin('app'):
        return _tools_write(operation, **args)


def _tools_write(operation, **args):
    # New branches go into the operation helpers, not back into this body.
    from ..core import admin
    with open_collection(require_catalogue=False) as db:
        if operation == 'instruction_rename':
            return admin.instruction_rename(db, **args)
        if operation == 'instruction_upload':
            return admin.instruction_upload(db, _media_root(), **args)
        if operation == 'instruction_fetch':
            return admin.queue_missing_booklets(db)
        if operation == 'value':
            return admin.value_write(db, **args)
        if operation == 'pictures':
            from ..core.pictures import queue
            return queue(db, **args)
        if operation == 'models_check':
            from ..core import model_fetch
            return model_fetch.check_sets(db, via='app', download=True, with_reason=True)
        if operation == 'models_download':
            from ..core import model_fetch
            return model_fetch.download_found(db, args['batch'], via='app')
        if operation == 'settings':
            return admin.save_settings(db, **args)
        if operation == 'settings_undo':
            from ..core import undo
            return undo.undo_event(db, args['event'])
        if operation == 'database_check':
            return admin.run_check(db)
        if operation == 'identity':
            return identity_write(db, **args)
        if operation == 'identity_batch':
            return identity_batch(db, **args)
        if operation == 'refresh':
            return admin.queue_refresh(db, admin.stale_prices(db))
        if operation == 'source':
            from ..core import source_ops
            return source_ops.toggle(db, args['source'], args['enabled'])
        if operation == 'retry_queue':
            return _retry_queue(db, args)
        if operation in ('key_save', 'key_remove', 'key_test', 'key_undo', 'key_test_save'):
            return _key_write(db, operation, args)
        raise ValueError('Unknown admin action')


def _retry_queue(db, args):
    from ..store4 import jobs as fetch_jobs
    row = db.execute('SELECT kind FROM main.job WHERE id=?', (args['job'],)).fetchone()
    if row is not None and row['kind'] in fetch_jobs.KINDS:          # a fetch job runs on store4's runner, as Retry on Add does
        return fetch_jobs.requeue(db, args['job'])
    from ..core.instruction_thumbnails import runner_for
    runner = runner_for(db, row['kind'] if row else None)
    return runner.queue_retry(args['job'], args.get('step'))


def _key_write(db, operation, args):
    from ..core import errors, keys
    if operation != 'key_undo':
        keys.known(args['source'])
    if operation in ('key_save', 'key_test_save') and keys.state(db, args['source'])['origin'] == 'env':
        # The environment key wins, so a stored one would never be used or tested.
        raise errors.ValidationFailed('This key comes from the environment. Change it there; a stored key would be ignored')
    if operation == 'key_save':
        return keys.save(db, args['source'], args['values'])
    if operation == 'key_remove':
        receipt = []
        state = keys.archive(db, args['source'], receipt)
        return dict(state, event=receipt[0] if receipt else None)
    if operation == 'key_undo':
        row = db.execute('SELECT id,entity_kind,entity_id,field FROM event WHERE id=?', (args['event'],)).fetchone()
        if row is None or (row['entity_kind'], row['entity_id'], row['field']) != ('source_key', args['source'], 'archive'):
            raise ValueError('Unknown key change')
        return keys.undo(db, row['id'])
    if operation == 'key_test_save':
        return key_test_save(db, args['source'], args['values'])
    return keys.check(db, args['source'])


def key_test_save(db, source, values):
    """Save a key, prove it with one budgeted call, and take it back only if the source refuses it.

    Returns {tested, reason}. Only an authoritative refusal (KeyRejected) restores the earlier state,
    using the receipt of this very save, and is re-raised with `replacement` saying whether a stored
    key existed before. Any other failure (network, server, budget, disabled source) keeps the key.
    """
    from ..core import keys
    from ..core.sources.base import KeyRejected, SourceDisabled, SourceError, WaitingForBudget, redact
    replacement = keys.state(db, source)['origin'] == 'stored'
    receipt = []
    keys.save(db, source, values, receipt)
    try:
        keys.check(db, source)
    except SourceDisabled:
        return dict(tested=False, reason='the source is disabled')
    except WaitingForBudget:
        return dict(tested=False, reason='its daily budget is used up')
    except KeyRejected as exc:
        exc.replacement = replacement
        exc.restore_failed = False
        try:
            if not receipt or receipt[0] is None:
                raise ValueError('no receipt for this save')
            keys.undo(db, receipt[0])
        except Exception as failure:
            # The refusal still stands; say that the earlier key could not be put back.
            exc.restore_failed = True
            logging.getLogger(__name__).error('key rollback failed for %s (%s)', source, type(failure).__name__)
        raise
    except SourceError as exc:
        return dict(tested=False, reason=redact(exc))
    return dict(tested=True, reason=None)


def tools_export():
    """Consistent new-store snapshot with an app event; no filesystem side effects."""
    import sqlite3
    from ..core import admin
    from ..api import read_only
    # A read-only instance writes nothing, not even this event (#68); the CLI has no app context, and read_only() then reads the environment (#1092).
    locked = read_only()
    with open_collection(read_only=locked, require_catalogue=False) as db:
        # First the snapshot: an export refused for credential material records nothing (#1296). The file then does not hold its own
        # record, and a process that dies between the two leaves a download unrecorded; both are accepted.
        content = admin.database_snapshot(db)
        if not locked:
            try:
                with db:
                    admin.audit(db, 'database', 'export')
            except sqlite3.Error:
                # The record of the download never stops the download: a long sync can hold the write lock past the busy timeout (#1256).
                logging.getLogger(__name__).exception('Failed to record the database export')
        return content


def brickwork_check():
    """The database check with the cross-file checks. A catalogue that does not belong to the collection is refused at attach: the check then
    runs on the collection alone and reports that as the failed `binding` check, with the fix."""
    from ..core import admin
    from ..core.connect import NoCatalogue
    try:
        with open_collection(read_only=True, require_catalogue=False) as db:
            return {'brickwork': admin.check_all(db)}
    except NoCatalogue as exc:
        from ..store4 import connect as store4_connect
        path = brickwork_path()
        with closing(store4_connect.connect(path, path.with_name('no-catalogue-attached.db'), read_only=True)) as db:
            result = admin.check(db)
        result['cross_checks'] = [dict(name='binding', title='Collection and catalogue are a pair', ok=False, count=1, message=str(exc))]
        return {'brickwork': result}


def jobs_worker():
    from ..core.drainer import worker
    return worker(path=brickwork_path())


def setup(if_missing=False):
    """Create and seed a collection, or skip any existing path with if_missing. Plain setup refuses a 3.3 file."""
    from ..core import admin
    from ..core.connect import GET_CATALOGUE, catalogue_path
    path = brickwork_path()
    if if_missing and path.exists():
        return {'setup': 'skipped', 'database': str(path), 'reason': 'collection exists'}
    admin.ensure_collection(path)                     # freshness rules, system flags, setup event; an existing collection keeps its own
    catalogue = catalogue_path(path)
    result = {'setup': 'ok', 'database': str(path), 'catalogue': str(catalogue) if catalogue.is_file() else 'missing'}
    if not catalogue.is_file():
        result['next'] = f'Open the app and press Download the catalogue on the first page, or from the command line: {GET_CATALOGUE}. It belongs beside the collection as {catalogue}.'
    return result


# #127: the bulk actions a batch comes from, by the name in its id.
BATCH_LABELS = {'pictures': 'Refresh pictures', 'prices': 'Bulk refresh prices', 'identity': 'Fetch missing booklets',
                'omr': 'Look for 3D models', 'models-check': 'Check for 3D models', 'models': 'Convert 3D models', 'models-download': 'Download 3D models'}

CATALOGUE_PAGES = {'catalogue': 'Catalogue', 'catalogue-lists': 'BrickLink item lists', 'catalogue-mappings': 'Mappings and coverage',
                   'migration': 'Migration report'}


def bricklink_list_switch(db):
    """The "Prefer BrickLink's part list for new copies" switch (design 4.3): whether it is on and whether a BrickLink key is set. Read only."""
    from ..store4 import jobs
    row = db.execute("SELECT value FROM main.setting WHERE key='prefer_bricklink_inventory'").fetchone()
    return dict(on=bool(row and row[0] == 'true'), key=bool(jobs._configured('bricklink')))


GROUPING_WORDS = {'grouped': 'Grouped categories', 'bricklink': 'BrickLink categories', 'none': 'No grouping'}


def _currency_summary(cur):
    """The currencies line. Single place, use it rather than writing a copy."""
    rates = cur.get('rates') or []
    line = f"{cur.get('display', 'EUR')} · "
    if rates:
        newest = max(rates, key=lambda r: r.get('as_of') or '')
        when = ''
        if newest.get('as_of'):
            try:
                day = datetime.strptime(newest['as_of'][:10], '%Y-%m-%d')
                when = f' {day.day} {day:%b}'
            except ValueError:
                when = ' ' + newest['as_of']
        line += f"{len(rates)} {'rate' if len(rates) == 1 else 'rates'}, {'ECB' if newest.get('source') == 'ecb' else 'by hand'}{when}"
    else:
        line += 'no rates yet'
    return line


def _priority_summary(priority):
    """The picture-priority and source-priority lines. Single place, use it rather than writing a copy."""
    from ..core.pipeline import DEFAULT_PRIORITY
    order = (priority.get('pictures') or {}).get('part') or []
    changed = set()
    for step, table in priority.items():
        if step == 'pictures':
            continue
        default = DEFAULT_PRIORITY.get(step, {})
        changed |= {kind for kind in {*table, *default} if (table.get(kind) or []) != default.get(kind, [])}
    return (', '.join(PICTURE_NAMES.get(k, k) for k in order) or 'No picture source in use',
            'Default order' if not changed else f"Changed for {len(changed)} {'kind' if len(changed) == 1 else 'kinds'}")


def _freshness_summary(rules):
    """The freshness line. Single place, use it rather than writing a copy."""
    spans = {}
    for rule in rules:
        if rule.get('max_age_days') is not None:
            spans.setdefault(rule['kind'], []).append(int(rule['max_age_days']))
    words = {'metadata': 'set details'}
    parts = [f"{words.get(kind, kind).replace('_', ' ').capitalize() if i == 0 else words.get(kind, kind).replace('_', ' ')} "
             + (f'{min(days)} to {max(days)} days' if min(days) != max(days) else f"{days[0]} day{'' if days[0] == 1 else 's'}")
             for i, (kind, days) in enumerate(sorted(spans.items(), key=lambda kv: (('prices', 'metadata', 'pictures').index(kv[0]) if kv[0] in ('prices', 'metadata', 'pictures') else 9, kv[0])))]
    return ' · '.join(parts) or 'No expiry set'


def settings_summaries(data):
    """The one muted line each Settings row shows while it is closed (#460), worked out from the settings view data: `currency`,
    `labels_address`, `pictures`, `bricklink_list`, `part_list_grouping`, `part_group_overrides`, `priority`, `freshness`, `retail_country` and
    `official_download_limit_mb`. Keys are the row ids. New branches go into its helpers, not back into this body."""
    summary = {'currencies': _currency_summary(data.get('currency') or {}), 'retail-country': data.get('retail_country') or 'DE'}
    lists = data.get('bricklink_list') or {}
    summary['part-lists'] = "BrickLink's list preferred" if lists.get('on') and lists.get('key') else "Rebrickable's list first"
    summary['part-list-grouping'] = GROUPING_WORDS.get(data.get('part_list_grouping'), GROUPING_WORDS['grouped'])
    moved = len(data.get('part_group_overrides') or {})
    if moved and data.get('part_list_grouping', 'grouped') == 'grouped':
        summary['part-list-grouping'] += f' · {moved} moved'
    summary['labels-address'] = data.get('labels_address') or 'Uses the request address'
    rows = (data.get('pictures') or {}).get('summary') or []
    summary['pictures'] = f"{sum(r['with_picture'] for r in rows):,} with a picture · {sum(r['missing'] for r in rows):,} without"
    summary['picture-priority'], summary['source-priority'] = _priority_summary(data.get('priority') or {})
    summary['freshness'] = _freshness_summary(data.get('freshness') or [])
    return summary


def set_prefer_bricklink(enabled):
    """Flip the switch through the core writer (one event, undoable like any setting event)."""
    from contextlib import closing
    from ..core.connect import connect
    from ..store4 import copies
    with closing(connect(brickwork_path())) as db:
        return copies.set_prefer_bricklink(db, enabled, via='app')


def migration_report_dir():
    """The folder the migration report is read from: `BW_MIGRATION_REPORT` when set, else `migration-report/` beside the collection file."""
    import os
    from pathlib import Path
    custom = os.environ.get('BW_MIGRATION_REPORT', '').strip()
    return Path(custom) if custom else brickwork_path().resolve().parent / 'migration-report'


def _ldraw_library_line(paths):
    """The LDraw parts library line of the catalogue page (`store4.ldraw_library.current`): the release, when it was downloaded and that
    time as a stamp, or None. Read whatever the catalogue state is, a fresh install with no build included; no local path is passed on."""
    from datetime import timezone
    from ..store4 import ldraw_library
    from .formatting import short_stamp
    library = ldraw_library.current(paths)
    if library is None:
        return None
    at = library['downloaded_at']
    try:                                              # the library writes isoformat() with microseconds; the stamps read '...Z'
        moment = datetime.fromisoformat(at.replace('Z', '+00:00'))
        at = (moment.astimezone(timezone.utc) if moment.tzinfo else moment).strftime('%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        pass
    return dict(release=library['release'], downloaded_at=library['downloaded_at'], downloaded_text=short_stamp(at, True))


def catalogue_pages(page):
    """Everything the catalogue lifecycle pages show, prepared once (stamps formatted, nothing written)."""
    from . import catalogue_jobs
    from ..store4 import cli, status
    from .formatting import short_stamp
    paths = store4_paths()
    out = dict(page=page, kind_names=dict(CATALOGUE_KINDS))
    job = catalogue_jobs.read(paths)
    if page in ('catalogue', 'catalogue-lists'):
        wanted = 'lists' if page == 'catalogue-lists' else None
        out['job'] = job if job and (job['kind'] == 'lists') == (wanted == 'lists') else None
        out['result'] = catalogue_jobs.result_view(paths, out['job'])
        out['running'] = bool(job and job['state'] == 'running')
        out['running_label'] = job['label'] if out['running'] else None
        if job:
            for key in ('started_at', 'finished_at'):
                job[key + '_text'] = short_stamp(job.get(key), True)
    if page == 'catalogue':
        build = status.catalogue_build(paths)
        if build:
            build.update(built_text=short_stamp(build['built_at'], True), reconciled_text=short_stamp(build['reconciled_at'], True),
                         download_text=short_stamp(build['download_date']) if build['download_date'] else None,
                         megabytes=round(build['bytes'] / 1_000_000, 1))
            if build.get('ldraw'):
                build['ldraw']['built_text'] = short_stamp(build['ldraw']['built_at'], True)
        out.update(build=build, can_rebuild=cli.newest_download(paths) is not None, ldraw_library=_ldraw_library_line(paths))
    elif page == 'catalogue-lists':
        lists = status.bricklink_lists(paths)
        if lists['loaded']:
            lists['loaded']['at_text'] = short_stamp(lists['loaded']['at'], True)
        out['lists'] = lists
    elif page == 'catalogue-mappings':
        out.update(layers=status.mapping_layers(paths), coverage=status.coverage(paths))
        if out['layers']['ldraw']:
            out['layers']['ldraw']['built_text'] = short_stamp(out['layers']['ldraw']['built_at'], True)
    elif page == 'migration':
        from contextlib import closing
        from ..core.connect import connect
        from ..store4.migrate_report import read_report
        expected = None
        try:
            with closing(connect(brickwork_path(), read_only=True, require_catalogue=False)) as db:
                row = db.execute("SELECT value FROM main.meta WHERE key='migrated_from'").fetchone()
                expected = json.loads(row[0]).get('report_digest') if row else None
        except (ValueError, sqlite3.Error, OSError):
            pass
        out['report'] = read_report(migration_report_dir(), expected_digest=expected)
        if out['report']:
            out['report']['headline']['migrated_at_text'] = short_stamp(out['report']['headline']['migrated_at'], True)
        out['report_dir'] = str(migration_report_dir()) if os.environ.get('BW_MIGRATION_REPORT', '').strip() else f'{migration_report_dir().parent.name}/{migration_report_dir().name}/'
        out['migrated'] = expected is not None
    return out
