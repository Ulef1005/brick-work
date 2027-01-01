"""Pictures and their source order on the 4.0 store (M.8f, issue #110; design 6.8, 3.2).

Three sources, in the order of the setting `source_priority.pictures` (per kind, `*` for the rest; Settings edits it, the migration
translates 3.3's):

- `rebrickable_dump`: the catalogue's `picture_url` for (item, colour), a plain download. The dump carries one for a part in a colour some
  inventory uses, and a set or figure (no colour) is served by the item's own dump `img_url` (#122); a part in another colour has none
  (the order then falls through).
- `bricklink`: `img.bricklink.com` by the resolved BrickLink key and colour (`items.bricklink_key`), a plain download, no key.
- `rebrickable_api`: `GET /parts/{num}/colors/{id}/` (sets and figures: their own record), needs a key and is budgeted.

Defaults: parts `rebrickable_dump`, `bricklink`, `rebrickable_api`; everything else `bricklink`, `rebrickable_dump`.

The pipeline's `pictures` step runs one handler per source in that order (`handler(source)`); each serves the colours of the item that
still have no picture and raises `StepFailed` when some remain, so the next source gets a go. A colour is served by a `picture` row of
the item with that colour or none. `picture_known` answers what the Add review asks before confirming (design 6.8, last paragraph).

The bulk refresh (Settings, Tools & Admin) is `state`, `selection` and `queue`: one `pictures` job per held item that lacks a picture
(scope `missing`) or every held item (scope `all`)."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import partial
import json
import os
import posixpath

from ..store4 import keys as store_keys, lookup
from ..store4.connect import has_catalogue, now
from . import custom_items, errors, items, pipeline
from .media import images_identity, is_missing, media_root, stored_path
from .pipeline import StepDone, StepFailed, StepWait
from .sources import base, images
from .transaction import transaction

SOURCES = images.SOURCES
DEFAULT_ORDER = pipeline.DEFAULT_PRIORITY['pictures']
BRICKLINK_IMAGE = 'https://img.bricklink.com/ItemImage/{type}N/{colour}/{number}.png'
API_PATH = {'parts': 'part', 'sets': 'set', 'minifigs': 'minifigure'}
KIND_LABELS = {'set': 'Sets', 'minifigure': 'Minifigures', 'part': 'Parts', 'instructions': 'Instructions', 'box': 'Boxes',
               'gear': 'Gear', 'book': 'Books', 'catalog': 'Catalogs'}
NO_COLOUR = 1                                       # the colour of "[No Color/Any Color]"; a part with none takes the dump's row of this colour


class NoPicture(Exception):
    """This source has no picture for the item and colour (the reason is the message): the order moves on."""


# ---------- the order ----------

def order(db, kind):
    """The picture sources to try for an item of `kind`, in order: the stored setting (`kind`, else `*`), else design 6.8's default.
    A source this module does not know is ignored, so an old value never breaks a job. The stored setting is read here and the rule is
    `order_from`, the single place for the picture order, which the job step, the grid and the settings screen also use; use it rather than a copy."""
    raw = pipeline.setting(db, 'source_priority')
    try:
        stored = (json.loads(raw) if raw else {}).get('pictures') or {}
    except (TypeError, ValueError):
        stored = {}
    return order_from(stored, kind)


def order_from(stored, kind, *, known_only=True):
    """`order` for a `pictures` table already read (a kind's list, else `*`, else the default; an empty list counts as missing).
    `known_only=False` keeps a source this module does not know, as the pipeline's step list does."""
    stored = stored if isinstance(stored, dict) else {}
    wanted = stored.get(kind) or stored.get('*') or DEFAULT_ORDER.get(kind, DEFAULT_ORDER['*'])
    names = pipeline.translate_picture_sources(str(s) for s in wanted)
    return [s for s in names if s in SOURCES] if known_only else names


def source_rank(sources, source):
    """Where a picture row of `source` ranks in the order `sources`: a bare 3.3 `rebrickable` row at the better of the places the legacy
    translation maps it to (the dump and the API), any other source at its own place; one not in the order ranks last. Single place for the
    picture rank: the grid (`collection._picture_rank`), the Add list (`add._best_picture`) and the Add review (`preview`) use it, use it rather than writing a copy."""
    if not source:
        return len(sources)
    places = [sources.index(s) for s in pipeline.translate_picture_sources([source]) if s in sources]
    return min(places) if places else len(sources)


def shown(sources, rows):
    """The picture rows of ONE item that the screens show for some colour of its rows, as `{colour key of the row (0 for none): row}`.
    A colour takes its own rows and those without a colour: the best rank in `sources`, then the newest, then the highest id."""
    def best(row):
        return -source_rank(sources, row['source']), str(row['fetched_at'] or ''), row['id']

    found = {}
    for key in {row['color_id'] or 0 for row in rows}:
        row = max((r for r in rows if (r['color_id'] or 0) in (0, key)), key=best)
        found[row['color_id'] or 0] = row
    return found


def shown_without_file(db, item_id, root):
    """The colour keys whose shown picture has no file: only these are missing on the screens. A colour whose shown picture has no
    colour counts under 0."""
    rows = db.execute('SELECT id, color_id, local_path, source, fetched_at FROM main.picture WHERE item_id=?', (item_id,)).fetchall()
    sources = order(db, _item(db, item_id)['kind'])
    return {key for key, row in shown(sources, rows).items() if _gone(root, row['local_path'])}


# ---------- what an item's pictures are for ----------

def _item(db, item_id):
    found = lookup.item_row(db, item_id)
    if found is None:
        raise errors.NotFound(f'No item {item_id}')
    return found[1]


colours_of = items.colours_held


def served(db, item_id, color_id):
    """A picture of the item for this colour exists: one of that colour, or one with no colour (it serves every colour)."""
    return db.execute('SELECT 1 FROM main.picture WHERE item_id=? AND (color_id IS NULL OR color_id=?) LIMIT 1', (item_id, color_id)).fetchone() is not None


# ---------- what each source can name ----------

def dump_url(db, item_id, color_id):
    """The catalogue's picture URL for (item, colour); a part with no colour takes the "no colour" row. Raises NoPicture."""
    if not has_catalogue(db):
        raise NoPicture('no catalogue is attached')
    row = db.execute('SELECT url FROM catalogue.picture_url WHERE item_id=? AND color_id=?', (item_id, NO_COLOUR if color_id is None else color_id)).fetchone()
    if row is None and color_id is None:
        # #122: a set or a figure has no colour; the dump's `img_url` of the item itself serves it.
        row = db.execute('SELECT img_url FROM catalogue.item WHERE id=? AND img_url IS NOT NULL', (item_id,)).fetchone()
    if row is None:
        raise NoPicture('the catalogue has no picture for this colour')
    return row[0]


def bricklink_url(db, item_id, color_id):
    """`img.bricklink.com` for the item's resolved BrickLink key and colour. Raises NoPicture without a confirmed BrickLink number."""
    try:
        letter, number, colour = items.bricklink_key(db, item_id, color_id)
    except items.Unidentified:
        raise NoPicture('the item has no BrickLink number') from None
    if letter == 'P' and color_id is not None and color_id != NO_COLOUR and colour is None:
        raise NoPicture('the colour has no BrickLink number')
    return BRICKLINK_IMAGE.format(type=letter, colour=colour if letter == 'P' and colour is not None else 0, number=number)


def api_target(db, item_id, color_id):
    """(path, key in the answer) for the Rebrickable API picture of the item, or NoPicture: only a Rebrickable-born item has a number
    there, and a colour is asked by its Rebrickable colour number (a local, BrickLink-born colour has none)."""
    row = _item(db, item_id)
    if row['born_provider'] != 'rebrickable' or row['born_namespace'] not in API_PATH:
        raise NoPicture('the item has no Rebrickable number')
    number = row['born_key']
    if row['born_namespace'] == 'sets':
        return f'/sets/{number}/', 'set_img_url'
    if row['born_namespace'] == 'minifigs':
        return f'/minifigs/{number}/', 'set_img_url'
    if color_id is None or color_id == NO_COLOUR:
        return f'/parts/{number}/', 'part_img_url'
    colour = colour_row(db, color_id)
    if colour is None or colour['born_provider'] != 'rebrickable' or colour['born_key'] == '-1':
        raise NoPicture('Rebrickable has no number for this colour')
    return f'/parts/{number}/colors/{colour["born_key"]}/', 'part_img_url'


def colour_row(db, color_id):
    for store in ('main', 'catalogue'):
        if store == 'catalogue' and not has_catalogue(db):
            break
        row = db.execute(f'SELECT id, born_provider, born_key FROM {store}.color WHERE id=?', (color_id,)).fetchone()
        if row is not None:
            return row
    return None


FREE_URL = {'rebrickable_dump': dump_url, 'bricklink': bricklink_url}   # the two sources that name a URL without a call; single place, use it rather than writing a copy


def can_serve(db, item_id, color_id, source):
    """Could `source` serve this item and colour right now? (a URL it can name; for the API also a key, since it is a budgeted call)"""
    try:
        if source in FREE_URL:
            FREE_URL[source](db, item_id, color_id)
        elif source == 'rebrickable_api':
            api_target(db, item_id, color_id)
            return bool(store_keys.get('BW_REBRICKABLE_API_KEY'))
        else:
            return False
    except (NoPicture, errors.NotFound):
        return False
    return True


def picture_known(db, item_id, color_id=None):
    """Is a picture of this item in this colour stored, or could one source of the order fetch it? The Add review warns "no picture
    known for this colour" when not (design 6.8): no `picture_url`, no resolvable BrickLink key and no Rebrickable key."""
    if served(db, item_id, color_id):
        return True
    return any(can_serve(db, item_id, color_id, s) for s in order(db, _item(db, item_id)['kind']))


# ---------- the pipeline step ----------

def _failure(error):
    """(StepFailed code, message) of a source failure."""
    if isinstance(error, (base.SourceNotConfigured, base.SourceDisabled, base.KeyRejected)):
        return 'source_not_configured', str(error)
    if isinstance(error, NoPicture):
        return 'not_found', str(error)
    if isinstance(error, base.NotFoundAtSource):
        return 'not_found', str(error)
    if isinstance(error, base.InvalidReply):
        return 'invalid_reply', str(error)
    return 'source_error', str(error)


def _picture_url(db, source, item_id, color_id, *, job_id, http):
    """The URL `source` names for (item, colour): the table's two free sources, else the Rebrickable API. Single place, use it rather than writing a copy."""
    if source in FREE_URL:
        return FREE_URL[source](db, item_id, color_id)
    if source != 'rebrickable_api':
        raise NoPicture(f'{source} is not a picture source')
    from .sources.rebrickable import Rebrickable
    path, key = api_target(db, item_id, color_id)
    return Rebrickable(db, http=http).picture_url(path, key, item_id=item_id, job_id=job_id)


def _gone(root, stored):
    """The file is not there; one that cannot be read, or whose stored path is refused, is not called gone."""
    path = stored_path(root, stored)
    if path is None:
        return False
    try:
        return is_missing(path)
    except OSError:
        return False


def _todo(db, job, item_id, payload, tracked, root):
    """The colours `fetch` still serves: for a job that names `missing` colours (#2045) those of them whose shown file is still gone; else a
    refresh fetches each colour once per job (after a budget wait it resumes with the colours not yet refreshed), else those with no
    picture. Single place, use it rather than writing a copy."""
    refreshed = {r[0] for r in db.execute("SELECT operation FROM main.job_call WHERE job_id=? AND step='pictures'", (job['id'],))} if tracked else set()
    if payload.get('missing') is not None:
        gone = shown_without_file(db, item_id, root)
        return [c or None for c in payload['missing'] if f'picture:{c}' not in refreshed and c in gone]
    vain = _asked_in_vain(db, item_id, job['id']) if payload.get('auto') else set()   # #1671: a job nobody asked for by hand
    return [c for c in colours_of(db, item_id)
            if (f'picture:{c or 0}' not in refreshed if payload.get('refresh') else (c or 0) not in vain and not served(db, item_id, c))]


def _remove_hiding(db, root, item_id, color_id, identity, new_id):
    """Remove the dead rows of this colour that rank above the new one and return them (#2045). A row may go only because its file is
    gone and it would go on hiding the picture just fetched. The picture folder must still be the one the look saw: on a disk that was
    taken away or replaced every file seems to be gone, so the folder is compared before and after the files are looked at. Call it in the
    transaction that stores the new row."""
    if images_identity(root) != identity:
        return []
    rows = db.execute('SELECT id, color_id, source, local_path, url, fetched_at FROM main.picture WHERE item_id=? AND color_key=coalesce(?, 0)',
                      (item_id, color_id)).fetchall()
    new = next(row for row in rows if row['id'] == new_id)
    sources = order(db, _item(db, item_id)['kind'])
    dead = []
    for row in rows:
        if row['id'] == new_id or not all(name in SOURCES for name in pipeline.translate_picture_sources([row['source']])):
            continue
        path = stored_path(root, row['local_path'], 'data/images/')
        if path is None or posixpath.normpath(row['local_path']).startswith('data/images/own/'):
            continue
        if shown(sources, [row, new])[color_id or 0]['id'] != row['id']:
            continue
        try:
            os.lstat(path)
        except FileNotFoundError:
            dead.append(row)
        except OSError:
            pass                                    # a file that cannot be read may well be there
    if images_identity(root) != identity:
        return []
    db.executemany('DELETE FROM main.picture WHERE id=?', [(row['id'],) for row in dead])
    return [{name: row[name] for name in ('id', 'source', 'local_path', 'url', 'fetched_at')} for row in dead]


def fetch(db, job, source, *, http=None, image_http=None, root=None):
    """Serve the item's colours that have no picture from `source`. Returns the number of pictures stored; raises `StepDone`
    (`unidentified`: nothing can picture an item that has no number), `StepWait` (budget) or `StepFailed` (some colours remain)."""
    item_id = job['item_id']
    row = _item(db, item_id)
    if not items.identified(db, item_id):
        raise StepDone('unidentified', 'The item has no number from any provider, so no picture can be asked for')
    payload = json.loads(job['payload'] or '{}')
    root = root or media_root(db)
    tracked = job['id'] is not None and db.execute("SELECT 1 FROM main.job_step WHERE job_id=? AND name='pictures'", (job['id'],)).fetchone() is not None
    todo = _todo(db, job, item_id, payload, tracked, root)
    stored, failed = 0, []
    for color_id in todo:
        try:
            settle = None
            if payload.get('missing') is not None:
                identity = images_identity(root)            # before the download: the disk may go while it runs
                if identity is not None and identity == payload.get('images'):
                    settle = partial(_remove_hiding, db, root, item_id, color_id, identity)
            url = _picture_url(db, source, item_id, color_id, job_id=job['id'], http=http)
            images.download(db, root, source, item_id, row['kind'], url, color_id=color_id, http=image_http, settle=settle)
            stored += 1
            if tracked:
                with transaction(db):
                    db.execute("INSERT OR REPLACE INTO main.job_call(job_id, step, operation, result) VALUES(?, 'pictures', ?, ?)",
                               (job['id'], f'picture:{color_id or 0}', json.dumps({'source': source})))
        except base.WaitingForBudget as wait:
            raise StepWait(wait.retry_at, 'waiting for budget') from None
        except (NoPicture, base.SourceError) as error:
            failed.append((color_id, error))
            if tracked:
                with transaction(db):   # #1671: what the last source said about each colour it could not serve
                    db.execute("INSERT OR REPLACE INTO main.job_call(job_id, step, operation, result) VALUES(?, 'pictures', ?, ?)",
                               (job['id'], f'miss:{color_id or 0}', json.dumps({'source': source, 'code': _failure(error)[0], 'at': now()})))
    if failed:
        failures = [_failure(error) for _, error in failed]
        code, message = next((f for f in failures if f[0] != 'not_found'), failures[0])
        raise StepFailed(code, message if len(todo) == 1 else f'{len(failed)} of {len(todo)} colours have no picture: {message}')
    return stored


def preview(db, item_id, *, http=None, image_http=None, root=None):
    """#217: the picture of an item being reviewed on Add, fetched now so the review can show it (Ulf, via wiki-agent, 08.11.: "Fetch and
    store when selected"). Only items without colours (sets, minifigures and the other kinds; a part's picture depends on the colour
    chosen later). Returns the picture id, or None when no source has one. A stored picture is a cache, not collection data; the item is
    projected into the collection (`items.ensure`) because a picture belongs to an item there; a projected item nobody holds shows in no
    list. The pictures step's sources in their order, without the Rebrickable API (its daily budget is the jobs'); a source that fails is
    passed over, so the review never waits. A custom set asks no source."""
    row = _item(db, item_id)
    if row['kind'] == 'part':
        return None
    if not served(db, item_id, None) and not custom_items.is_custom(db, item_id):
        with transaction(db):
            items.ensure(db, item_id)                               # first: `identified` and `fetch` read the collection's item
        if not items.identified(db, item_id):
            return None
        job = dict(item_id=item_id, payload=None, id=None, via='app', actor=None)
        for source in order(db, row['kind']):
            # A preview never spends the Rebrickable API's daily budget: only the free sources (the dump's URL, BrickLink's image
            # address) are asked; the Add job's pictures step still tries every source.
            if source == 'rebrickable_api' or not can_serve(db, item_id, None, source):
                continue
            try:
                fetch(db, job, source, http=http, image_http=image_http, root=root)
            except (StepWait, StepFailed, StepDone):
                continue
            if served(db, item_id, None):
                break
    found = db.execute('SELECT id, source FROM main.picture WHERE item_id=? AND color_id IS NULL ORDER BY fetched_at DESC, id DESC',   # as the review's list
                       (item_id,)).fetchall()
    ranks = order(db, row['kind'])
    found = sorted(found, key=lambda p: source_rank(ranks, p['source']))
    return found[0]['id'] if found else None


def handler(source, *, http=None, image_http=None, root=None):
    """The pipeline handler `(db, job, step)` of one picture source; `http` and `image_http` are the test seams for the API and the
    image downloads."""
    def run(db, job, step):
        with base.audit_origin(job['via'], job.get('actor')):
            fetch(db, job, source, http=http, image_http=image_http, root=root)
    return run


def handlers(**options):
    """`{('pictures', source): handler}` for the three sources."""
    return {('pictures', source): handler(source, **options) for source in SOURCES}


def register(**options):
    for (step, source), function in handlers(**options).items():
        pipeline.register(step, source, function)


# ---------- the bulk refresh (Settings) ----------

# Every (item, colour) the collection holds or wants: set copies, their lines, loose stock, loose figures' parts and wishes.
HELD = '''WITH held(item_id, color_id) AS (
    SELECT c.item_id, NULL FROM main.copy c WHERE c.archived_at IS NULL
    UNION SELECT p.item_id, p.color_id FROM main.copy_part p JOIN main.copy c ON c.id=p.copy_id WHERE c.archived_at IS NULL AND p.retired_at IS NULL
    UNION SELECT f.item_id, NULL FROM main.copy_figure f JOIN main.copy c ON c.id=f.copy_id WHERE c.archived_at IS NULL AND f.retired_at IS NULL
    UNION SELECT item_id, color_id FROM main.stock WHERE archived_at IS NULL
    UNION SELECT p.item_id, p.color_id FROM main.stock_part p JOIN main.stock s ON s.id=p.stock_id WHERE s.archived_at IS NULL AND p.retired_at IS NULL
    UNION SELECT item_id, color_id FROM main.wish WHERE archived_at IS NULL)
'''


def _held(db, item_ids=None):
    # Custom sets are left out altogether (no provider has a picture of one); their parts and figures stay.
    only = '' if item_ids is None else ' AND h.item_id IN (SELECT value FROM json_each(?))'
    return db.execute(HELD + f'''SELECT h.item_id, h.color_id, i.kind, NOT {items.identified_sql('i')} AS unidentified FROM held h JOIN main.item i ON i.id=h.item_id
                                WHERE i.merged_into IS NULL AND h.item_id NOT IN (SELECT item_id FROM main.custom_item){only}
                                ORDER BY h.item_id, h.color_id''',
                      () if item_ids is None else (json.dumps(sorted(set(item_ids))),)).fetchall()


def state(db):
    """Coverage from database rows only (no file is opened): per kind how many held (item, colour) pairs have a picture, which
    sources they came from, and how many are unidentified (no source can name them)."""
    stored = defaultdict(set)
    for r in db.execute('SELECT item_id, color_id, source FROM main.picture'):
        stored[r['item_id']].add((r['color_id'], r['source']))
    totals = defaultdict(lambda: defaultdict(int))
    sources = defaultdict(lambda: defaultdict(set))
    for item_id, color_id, kind, unidentified in _held(db):
        found = [s for c, s in stored.get(item_id, ()) if c is None or c == color_id]
        t = totals[kind]
        t['total'] += 1
        t['with_picture'] += bool(found)
        t['missing'] += not found
        t['unidentified'] += bool(unidentified)
        for s in found:
            sources[kind][s].add((item_id, color_id))
    summary = [dict(kind=kind, label=label, total=totals[kind]['total'], with_picture=totals[kind]['with_picture'],
                    missing=totals[kind]['missing'], unidentified=totals[kind]['unidentified'],
                    sources={s: len(sources[kind].get(s, ())) for s in SOURCES})
               for kind, label in KIND_LABELS.items()]
    left_out = sum(not e['unidentified'] and e['missing'] and e['gave_up'] for e in _per_item(db).values())
    return dict(summary=summary, unidentified=sum(t['unidentified'] for t in totals.values()), left_out=left_out)


def _not_found_jobs(db):
    """The latest finished `pictures` result of each item, where it ended failed with error_code 'not_found': (item id, job id, when).
    A job counts when its `pictures` step is `done` or `failed` and the job is `done` or has a non-NULL `error_code` (a waiting
    job whose `pictures` step finished and that carries an `error_code` from another step counts too; a cancelled job, failed
    with NULL `error_code`, never hides an earlier result). The newest finish by step `updated_at` (ties by job id) decides."""
    return db.execute("""SELECT j.item_id, j.id, s.updated_at FROM main.job j JOIN main.job_step s ON s.job_id=j.id
        WHERE j.kind=? AND s.name='pictures' AND s.state='failed' AND s.error_code='not_found'
        AND j.id=(SELECT j2.id FROM main.job j2 JOIN main.job_step s2 ON s2.job_id=j2.id
                  WHERE j2.item_id=j.item_id AND j2.kind=j.kind AND s2.name='pictures'
                  AND s2.state IN ('done', 'failed') AND (j2.state='done' OR j2.error_code IS NOT NULL)
                  ORDER BY s2.updated_at DESC, j2.id DESC LIMIT 1)""", (pipeline.KIND,)).fetchall()


def _left_out(db):
    """Items whose latest finished `pictures` result ended failed with error_code 'not_found'."""
    return {int(r[0]) for r in _not_found_jobs(db)}


RETRY_NOT_FOUND_DAYS = 30


def _asked_in_vain(db, item_id, current=None):
    """The colours of the item (0 for none) whose latest finished result within the last RETRY_NOT_FOUND_DAYS was not found at the
    source. Finished as for `_not_found_jobs`; `current` (the running job) never counts, so its next source is still asked."""
    limit = datetime.now(timezone.utc) - timedelta(days=RETRY_NOT_FOUND_DAYS)
    rows = db.execute("""SELECT c.operation, c.result FROM main.job j
        JOIN main.job_step s ON s.job_id=j.id AND s.name='pictures' JOIN main.job_call c ON c.job_id=j.id AND c.step=s.name
        WHERE j.item_id=? AND j.kind=? AND j.id IS NOT ? AND c.operation LIKE 'miss:%' AND s.state IN ('done', 'failed')
        AND (j.state='done' OR j.error_code IS NOT NULL) ORDER BY json_extract(c.result, '$.at'), j.id""", (item_id, pipeline.KIND, current))
    latest = {int(op.split(':')[1]): json.loads(result) for op, result in rows}
    return {c for c, miss in latest.items() if miss['code'] == 'not_found' and datetime.fromisoformat(miss['at'].replace('Z', '+00:00')) > limit}


def recently_not_found(db, item_ids):
    """#1671: the items among `item_ids` where every colour without a picture was asked for in vain lately, so the automatic paths
    have nothing to ask."""
    out = set()
    for item_id in set(item_ids):
        vain = _asked_in_vain(db, item_id)
        if vain and all((c or 0) in vain for c in colours_of(db, item_id) if not served(db, item_id, c)):
            out.add(item_id)
    return out


def _per_item(db, item_ids=None):
    """One entry per held item (of `item_ids` when given): its kind, whether it is unidentified and whether some colour of it has no picture."""
    stored = defaultdict(set)
    for r in db.execute('SELECT item_id, color_id FROM main.picture'):
        stored[r['item_id']].add(r['color_id'])
    gave_up = _left_out(db)
    per_item = {}
    for item_id, color_id, kind, unidentified in _held(db, item_ids):
        entry = per_item.setdefault(item_id, dict(kind=kind, unidentified=bool(unidentified), missing=False, gave_up=item_id in gave_up))
        have = stored.get(item_id, set())
        entry['missing'] |= not (None in have or color_id in have)
    return per_item


def selection(db, scope, kinds):
    """The items a refresh would queue: one entry per item (not per colour) of the chosen kinds, `missing` those with a colour that has
    no picture, `all` every held item. Unidentified items are left out (no source can name them) and counted separately. With scope
    `missing`, items whose last `pictures` job failed with `not_found` are also left out and counted in `left_out`."""
    kinds = sorted(set(kinds))
    if scope not in ('missing', 'all') or not kinds or set(kinds) - set(KIND_LABELS):
        raise ValueError('Choose a scope and item kinds')
    per_item = {i: e for i, e in _per_item(db).items() if e['kind'] in kinds}
    ids = [i for i, e in per_item.items() if not e['unidentified'] and (scope == 'all' or (e['missing'] and not e['gave_up']))]
    left_out = sum(not e['unidentified'] and e['missing'] and e['gave_up'] for e in per_item.values()) if scope == 'missing' else 0
    return dict(item_ids=ids, unidentified=sum(e['unidentified'] for e in per_item.values()), left_out=left_out)


def matrix(db):
    """What the refresh dialog adds up (`bw-pictures.js`): per kind and scope how many items a refresh would queue, how many unidentified
    ones it would leave out (`unresolved`), and `unknown_colour`, which 4.0 has none of. The dialog also asks for the kind `?`."""
    empty = lambda: {scope: dict(count=0, unresolved=0, unknown_colour=0) for scope in ('missing', 'all')}
    result = {kind: empty() for kind in KIND_LABELS}
    result['?'] = empty()
    for entry in _per_item(db).values():
        for scope in ('missing', 'all'):
            if entry['unidentified']:
                result[entry['kind']][scope]['unresolved'] += 1
            elif scope == 'all' or (entry['missing'] and not entry['gave_up']):
                result[entry['kind']][scope]['count'] += 1
    return result


def _busy(db, states=pipeline.LIVE_STATES):
    """The items with a `pictures` step in one of `states` (by default every live one: queued, running or waiting for budget)."""
    marks = ','.join('?' * len(states))
    return {r[0] for r in db.execute(f"""SELECT DISTINCT j.item_id FROM main.job j JOIN main.job_step s ON s.job_id=j.id
            WHERE j.kind=? AND s.name='pictures' AND s.state IN ({marks}) AND j.state IN {pipeline.LIVE_STATES}""",
                                  (pipeline.KIND, *states))}


def queue_missing(db, item_ids, *, via=None, actor=None):
    """Queue a `pictures` job for each of `item_ids` that is identified, has a colour held without a picture (the `missing` rule of
    `selection`) and has no live pictures job. For the paths that add items without Add's own job (#183): call it after the write
    commits. One batch per call (#127), so interactive work goes first. Returns the job ids.

    Only a step that has not started yet counts as busy: a running one read its colours when it began, so a colour added meanwhile
    gets a job of its own (Codex review). Queueing is best effort: the write it follows has committed, so a failure here (a locked
    database, say) is logged and never raised. The caller's receipt stays true, and Refresh pictures finds what is still missing."""
    try:
        return _queue_missing(db, item_ids, via=via, actor=actor)
    except Exception:                                                   # noqa: BLE001 (never fail a committed write over a picture)
        import logging
        logging.getLogger(__name__).warning('Could not queue pictures for %s', sorted(set(item_ids))[:20], exc_info=True)
        return []


def queue_for_copies(db, copy_ids, *, via=None, actor=None):
    """#217: after copies of a set are written, queue the pictures their parts and minifigures still lack (the set's own picture is its
    Add job's step). The parts are the copies' live lines; a copy that later switches to its BrickLink list by itself is queued again by
    the drainer, and one whose offered list is accepted by hand gets the rest from Refresh pictures. Best effort, like `queue_missing`:
    call it after the write (inside a caller's transaction it is part of that transaction)."""
    ids = sorted(set(copy_ids))
    if not ids:
        return []
    try:
        lines = [r[0] for r in db.execute("""SELECT item_id FROM main.copy_part WHERE retired_at IS NULL AND copy_id IN (SELECT value FROM json_each(?))
            UNION SELECT item_id FROM main.copy_figure WHERE retired_at IS NULL AND copy_id IN (SELECT value FROM json_each(?))""",
                                         (json.dumps(ids), json.dumps(ids)))]
    except Exception:                                                   # noqa: BLE001 (never fail a committed write over a picture)
        import logging
        logging.getLogger(__name__).warning('Could not read the lines of copies %s', ids[:20], exc_info=True)
        return []
    return queue_missing(db, lines, via=via, actor=actor)


def _queue_missing(db, item_ids, *, via=None, actor=None):
    ids = set(item_ids)
    if not ids:
        return []
    if via is None:
        from .admin import origin
        via, actor = origin()
    pipe = pipeline.Pipeline(db)
    with transaction(db):
        busy = _busy(db, ('queued', 'waiting_for_budget')) | recently_not_found(db, ids)
        chosen = sorted(i for i, e in _per_item(db, ids).items() if not e['unidentified'] and e['missing'] and i not in busy)
        batch = pipeline.new_batch('pictures') if chosen else None
        return [pipe.queue_steps(i, ['pictures'], via=via, actor=actor, batch=batch, auto=True) for i in chosen]


def queue(db, scope, kinds, expected_count=None, via='app', actor=None):
    """Queue a `pictures` job for each selected item that has no live pictures job. Returns `(job ids, selected count)`; with
    `expected_count` the call refuses when the estimate on the page no longer matches, so a confirmation is never a surprise."""
    pipe = pipeline.Pipeline(db)
    with transaction(db):
        chosen = selection(db, scope, kinds)['item_ids']
        if expected_count is not None and int(expected_count) != len(chosen):
            raise ValueError(f'{len(chosen)} items now match, not {int(expected_count)} · review the count and confirm again')
        busy = _busy(db)
        batch = pipeline.new_batch('pictures')                      # #127: one bulk action, one batch the drain lets interactive work overtake
        jobs = [pipe.queue_steps(i, ['pictures'], via=via, actor=actor, refresh=scope == 'all', batch=batch) for i in chosen if i not in busy]
    return jobs, len(chosen)
