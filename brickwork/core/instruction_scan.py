"""The scan of the instruction folder (#1458), and what the user does with a file: assign it to a set or ignore it.

The folder is only read. No transaction is held while the folder is read or a file is opened.
"""
from collections import defaultdict
import json
import logging
import os
import re
import sqlite3
from time import monotonic
from typing import NamedTuple
from uuid import uuid4

from . import custom_items, errors, instruction_thumbnails, items
from .instruction_folder import LINKED_PREFIX, FolderError, instruction_folder, match_path, open_directory, open_file
from .pipeline import LIVE_STATES, Pipeline, yield_worker
from .transaction import transaction
from ..store4.audit import Events
from ..store4.connect import has_catalogue, now

logger = logging.getLogger(__name__)

KIND = 'instruction_scan'
STEP = 'scan'
LIMIT = 50_000  # PDFs
BATCH = 500

NO_CATALOGUE = 'No catalogue is loaded · get the catalogue, then scan again'
NO_FOLDER = 'The instruction folder cannot be opened. Nothing was changed.'
EMPTY_FOLDER = 'The instruction folder is empty · nothing was changed · check that it is connected'
STOPPED = 'The scan stopped with an error · scan again'
GONE = 'That file is not in the list any more · scan the folder again'
LINKED = 'This file already belongs to a set'
IGNORED = 'This file is ignored · stop ignoring it first'
NOT_A_SET = 'Choose an existing set'
CUSTOM_SET = 'A custom set keeps its own PDF · choose another set'
NOT_A_PDF = 'This file is not a PDF'
NOT_THERE = 'The file is not in the folder now · scan the folder again'
NO_SUGGESTION = 'No file has one clear suggestion'

ASSIGN_LIMIT = 500  # files linked per tap
ASSIGN_SECONDS = 10  # seconds of opening per tap

_VERSION = re.compile(r'(.+)-([0-9]+)')
_OPEN_ROWS = 'file_id IS NULL AND ignored_at IS NULL AND missing_at IS NULL'


# ---------- reading the folder ----------

class Found(NamedTuple):
    files: dict      # path inside the folder to (size, mtime_ns)
    not_utf8: int
    complete: bool
    limited: bool
    empty: bool      # True when the top folder holds no entry at all, except names starting with '.'


class _Listing(NamedTuple):
    folders: list    # the names of the subfolders
    files: list      # (name, size, mtime_ns) of the PDFs, size and time None for an unreadable path
    complete: bool
    empty: bool      # True when the folder holds no entry at all, except names starting with '.'


def read_folder(db, folder=None, progress=None):
    """Every PDF below the instruction folder, in name order. Links are never followed and no file is opened."""
    folder = instruction_folder() if folder is None else folder
    files, not_utf8, complete, empty = {}, 0, True, False
    last_reported = 0
    pending = [()]
    while pending:
        parts = pending.pop()
        yield_worker(db)
        try:
            listing = _list_folder(db, parts, folder)
        except OSError as error:
            if not parts:
                if isinstance(error, FolderError):
                    raise
                raise FolderError('no_folder', 'the instruction folder cannot be opened') from error
            complete = False
            continue
        if not parts:
            empty = listing.empty
        complete = complete and listing.complete
        for name, size, mtime_ns in listing.files:
            path = '/'.join((*parts, name))
            if not _is_utf8(path):
                not_utf8 += 1
            elif len(files) >= LIMIT:
                return Found(files, not_utf8, False, True, False)
            else:
                files[path] = size, mtime_ns
                if progress is not None and len(files) - last_reported >= BATCH:
                    last_reported = len(files)
                    progress(last_reported)
        pending.extend((*parts, name) for name in reversed(listing.folders))
    return Found(files, not_utf8, complete, False, empty)


def _list_folder(db, parts, folder):
    """One folder, read while its descriptor is open; OSError when it cannot be opened or listed."""
    descriptor = open_directory(parts, folder)
    try:
        with os.scandir(descriptor) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        folders, files, complete, empty = [], [], True, True
        for count, entry in enumerate(entries, 1):
            if count % BATCH == 0:
                yield_worker(db)
            if entry.name.startswith('.'):
                continue
            empty = False
            try:
                _take(entry, parts, folders, files)
            except OSError:
                complete = False
        return _Listing(folders, files, complete, empty)
    finally:
        os.close(descriptor)


def _take(entry, parts, folders, files):
    """Add a subfolder or a PDF; links, pipes and other files are left out."""
    if entry.is_symlink():
        return
    if entry.is_dir(follow_symlinks=False):
        folders.append(entry.name)
    elif entry.name.lower().endswith('.pdf') and entry.is_file(follow_symlinks=False):
        if not _is_utf8('/'.join((*parts, entry.name))):
            files.append((entry.name, None, None))
            return
        info = entry.stat(follow_symlinks=False)
        mtime_ns = info.st_mtime_ns if -2 ** 63 <= info.st_mtime_ns < 2 ** 63 else 0
        files.append((entry.name, info.st_size, mtime_ns))


def _is_utf8(path):
    try:
        path.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


# ---------- which set ----------

def _catalogue_versions(db):
    """`{number before the last dash: (full numbers, in version order)}` of the catalogue's sets."""
    found = defaultdict(list)
    for row in db.execute("SELECT born_key FROM catalogue.item WHERE kind='set' AND retired_at IS NULL AND born_key IS NOT NULL"):
        match = _VERSION.fullmatch(row[0])
        if match:
            found[match[1]].append((int(match[2]), row[0]))
    return {base: tuple(number for _, number in sorted(numbers)) for base, numbers in found.items()}


def _owned_sets(db):
    """`{set number: item id}` of the catalogue sets with a live copy or a wish."""
    from . import models3d
    ids = json.dumps(list(models3d.collection_sets(db, wished=True)))
    return {row[1]: row[0] for row in db.execute(
        "SELECT id,born_key FROM catalogue.item WHERE kind='set' AND retired_at IS NULL AND born_key IS NOT NULL"
        ' AND id IN (SELECT value FROM json_each(?))', (ids,))}


def _matcher(db):
    """`(match, owned)`: `match(path)` is the Match of a file, `owned` the item id of each owned set number."""
    from . import add
    add.require_catalogue(db)
    known, owned = _catalogue_versions(db), _owned_sets(db)
    numbers = frozenset(owned)

    def versions(base):
        return known.get(base, ())

    return lambda path: match_path(path, versions, numbers), owned


# ---------- the scan ----------

class Change(NamedTuple):
    path: str | None     # where the file was seen; None marks the row missing
    row: dict | None     # the known row, None for a new file
    size: int
    mtime_ns: int
    item_id: int | None  # the set to link to, when the name is clear


def scan(db, folder=None, progress=None):
    """Bring the table up to date with the folder, link what is clear, and return the counts."""
    match, owned = _matcher(db)
    found = read_folder(db, folder) if progress is None else read_folder(db, folder, progress=progress)
    rows = [dict(row) for row in db.execute('SELECT * FROM main.instruction_folder_file ORDER BY id')]
    if found.empty and any(row['missing_at'] is None for row in rows):
        raise FolderError('empty', 'the instruction folder is empty')
    counts = dict(found=len(found.files), new=0, linked=0, moved=0, missing=0, returned=0, changed=0, held=0, not_pdf=0,
                  not_utf8=found.not_utf8, to_assign=0, complete=found.complete, limited=found.limited)
    changes = _plan(db, rows, found, match, owned, counts)
    for start in range(0, len(changes), BATCH):
        if start:
            yield_worker(db)
        _write_batch(db, changes[start:start + BATCH], folder, counts)
    counts['to_assign'] = db.execute(f'SELECT count(*) FROM main.instruction_folder_file WHERE {_OPEN_ROWS}').fetchone()[0]
    return counts


def _key(path, size, mtime_ns):
    """What a moved file keeps."""
    return path.rsplit('/', 1)[-1], size, mtime_ns


def _moves(rows, found):
    """`(moved, held)`: `{new path: the row that moved there}`, and the new paths that wait for a complete scan."""
    known = {row['path'] for row in rows}
    unseen, new = defaultdict(list), defaultdict(list)
    for row in rows:
        if row['path'] not in found.files:
            unseen[_key(row['path'], row['size'], row['mtime_ns'])].append(row)
    for path, (size, mtime_ns) in found.files.items():
        if path not in known:
            new[_key(path, size, mtime_ns)].append(path)
    if not found.complete:
        return {}, {path for key, paths in new.items() if key in unseen for path in paths}
    return {paths[0]: unseen[key][0] for key, paths in new.items() if len(paths) == 1 and len(unseen.get(key, ())) == 1}, set()


def _plan(db, rows, found, match, owned, counts):
    """The changes the scan has to write, worked out without writing anything."""
    known = {row['path']: row for row in rows}
    moved, held = _moves(rows, found)
    counts['held'] = len(held)
    changes = []
    for count, (path, (size, mtime_ns)) in enumerate(found.files.items(), 1):
        if count % BATCH == 0:
            yield_worker(db)
        if path in held:
            continue
        row = known.get(path) or moved.get(path)
        item_id = None
        if row is None or row['file_id'] is None and row['ignored_at'] is None:
            answer = match(path)
            if answer.kind == 'matched':
                item_id = owned[answer.set_number]
        same = row is not None and (row['path'], row['size'], row['mtime_ns'], row['missing_at']) == (path, size, mtime_ns, None)
        if not same or item_id is not None:
            changes.append(Change(path, row, size, mtime_ns, item_id))
    if found.complete:
        followed = {row['id'] for row in moved.values()}
        changes += [Change(None, row, 0, 0, None) for row in rows
                    if row['path'] not in found.files and row['id'] not in followed and row['missing_at'] is None]
    return changes


def _is_pdf(path, folder=None, *, need_folder=False):
    """True or False by the first four bytes; None when the file cannot be opened or read."""
    try:
        descriptor = open_file(path, folder)
    except FolderError as error:
        if need_folder and error.reason == 'no_folder':
            raise ValueError(NO_FOLDER) from error
        return None
    try:
        return os.read(descriptor, 4) == b'%PDF'
    except OSError:
        return None
    finally:
        os.close(descriptor)


def _write_batch(db, batch, folder, counts):
    """Open the files that may be linked, then write the batch in one transaction."""
    pdfs = {change.path: _is_pdf(change.path, folder) for change in batch if change.item_id is not None}
    counts['not_pdf'] += sum(answer is False for answer in pdfs.values())
    with transaction(db):
        for change in batch:
            if change.path is None:
                counts['missing'] += db.execute(
                    'UPDATE main.instruction_folder_file SET missing_at=? WHERE id=? AND path=? AND missing_at IS NULL',
                    (now(), change.row['id'], change.row['path'])).rowcount
                continue
            row = _write_seen(db, change, counts)
            if row is not None and pdfs.get(change.path):
                _link_if_free(db, row, change.item_id, counts)


def _write_seen(db, change, counts):
    """Insert or update the row of a seen file; the row as it is now, or None when it is not ours to change."""
    if change.row is None:
        counts['new'] += db.execute(
            'INSERT INTO main.instruction_folder_file(path,size,mtime_ns) VALUES(?,?,?) ON CONFLICT(path) DO NOTHING',
            (change.path, change.size, change.mtime_ns)).rowcount
        return db.execute('SELECT * FROM main.instruction_folder_file WHERE path=?', (change.path,)).fetchone()
    row = db.execute('SELECT * FROM main.instruction_folder_file WHERE id=?', (change.row['id'],)).fetchone()
    if row is None or row['path'] != change.row['path']:
        return None
    moved = row['path'] != change.path
    returned = row['missing_at'] is not None
    changed = (row['size'], row['mtime_ns']) != (change.size, change.mtime_ns)
    if moved or returned or changed:
        done = db.execute('UPDATE OR IGNORE main.instruction_folder_file SET path=?,size=?,mtime_ns=?,missing_at=NULL WHERE id=?',
                          (change.path, change.size, change.mtime_ns, row['id'])).rowcount
        if not done:
            return None
        counts['moved'] += moved
        counts['returned'] += returned
        counts['changed'] += changed
        if row['file_id'] is not None and (returned or changed):
            instruction_thumbnails.queue(db, row['file_id'])  # after the update: it reads the size
    return dict(row, path=change.path)


def _link_if_free(db, row, item_id, counts):
    """Link a row that is still open to a set that is still unmerged."""
    if row['file_id'] is None and row['ignored_at'] is None and _unmerged(db, item_id):
        _link(db, row, item_id)
        counts['linked'] += 1


def _unmerged(db, item_id):
    return db.execute('SELECT 1 FROM main.item WHERE id=? AND merged_into IS NULL', (item_id,)).fetchone() is not None


def _label(path):
    name = path.rsplit('/', 1)[-1][:-4]
    return ' '.join(name.split())[:120].strip() or 'Instructions'


def _link(db, row, item_id):
    """Give a file its own `instruction_file` row, inside the caller's transaction. Nothing is written into the data folder."""
    items.ensure(db, item_id)
    identifier = db.execute('INSERT INTO main.instruction_file(item_id,path,label,added_at) VALUES(?,?,?,?)',
                            (item_id, LINKED_PREFIX + uuid4().hex + '.pdf', _label(row['path']), now())).lastrowid
    # every caller has just seen or opened the file, so it is not missing
    db.execute('UPDATE main.instruction_folder_file SET file_id=?,missing_at=NULL WHERE id=?', (identifier, row['id']))
    instruction_thumbnails.queue(db, identifier)
    return identifier


def _not_pdf_text(count):
    return '1 is not a PDF inside' if count == 1 else f'{count:,} are not PDFs inside'


def summary(result):
    """The counts as one line for the Jobs screen."""
    found = result['found']
    parts = [f'{found:,} PDF{"" if found == 1 else "s"} found' if found else 'No PDFs found']
    for key, words in (('linked', 'linked to a set'), ('to_assign', 'to assign'), ('moved', 'moved'), ('missing', 'missing')):
        if result[key]:
            parts.append(f'{result[key]:,} {words}')
    if result['not_pdf']:
        parts.append(_not_pdf_text(result['not_pdf']))
    if result['not_utf8']:
        parts.append(f'{result["not_utf8"]:,} with an unreadable name')
    if result['limited']:
        parts.append(f'only the first {LIMIT:,} PDFs were read')
    elif not result['complete']:
        parts.append('part of the folder could not be read')
    return ' · '.join(parts)


# ---------- the job ----------

def queue_scan(db, *, via='app', actor=None):
    """The id of the scan already on its way, else of a new one."""
    with transaction(db):
        live = db.execute(f'SELECT id FROM main.job WHERE kind=? AND state IN {LIVE_STATES} ORDER BY id LIMIT 1', (KIND,)).fetchone()
        if live:
            return live[0]
        stamp = now()
        job = db.execute('''INSERT INTO main.job(source,kind,state,payload,via,actor,created_at,updated_at)
            VALUES('import',?,'queued','{}',?,?,?,?)''', (KIND, via, actor, stamp, stamp)).lastrowid
        db.execute("INSERT INTO main.job_step(job_id,name,position,sources,updated_at) VALUES(?,?,0,'[]',?)", (job, STEP, stamp))
        Events(db, via, actor).write('job', job, 'queued', new={'kind': KIND})
    return job


class Scans(Pipeline):
    kind = KIND

    def _step(self, job, saved):
        """A failure ends the step as failed and never raises, so a job is not run again for ever."""
        name = saved['name']
        self._put(job['id'], name, 'running')

        def report(count):
            if self.db.in_transaction:
                return
            try:
                self._put(job['id'], name, 'running', count=count)
            except sqlite3.OperationalError:      # a busy database: the page misses one number, the scan goes on
                logger.info('The progress of the instruction scan was not saved')

        try:
            result = scan(self.db, progress=report)
            with transaction(self.db):
                self.db.execute("UPDATE main.job SET payload=json_set(payload,'$.result',json(?)) WHERE id=?",
                                (json.dumps(result), job['id']))
                self._put(job['id'], name, 'done', error=summary(result), count=result['found'])
        except errors.CatalogueNotLoaded:
            self._put(job['id'], name, 'failed', code='source_not_configured', error=NO_CATALOGUE)
        except FolderError as error:
            self._put(job['id'], name, 'failed', code='source_error', error=EMPTY_FOLDER if error.reason == 'empty' else NO_FOLDER)
        except Exception as error:
            if self.db.in_transaction:
                self.db.rollback()
            logger.warning('The instruction scan stopped: %s', type(error).__name__)
            self._put(job['id'], name, 'failed', code='source_error', error=STOPPED)


# ---------- the user's actions ----------

def to_assign(db):
    """The files that wait for a set, by path, each with what its name says and the set's id when owned."""
    match, owned = _matcher(db)
    rows = db.execute(f'SELECT * FROM main.instruction_folder_file WHERE {_OPEN_ROWS} ORDER BY path').fetchall()
    result = []
    for row in rows:
        answer = match(row['path'])
        result.append(dict(row, match=answer, item_id=owned.get(answer.set_number)))
    return result


def suggested(rows):
    """The rows of `to_assign` that "Assign all suggested" takes; never an unclear version.

    The page's count ("Assign all suggested · 12") is `len(suggested(to_assign(db)))`, so the count and the action cannot differ.
    """
    return [row for row in rows
            if row['match'].kind == 'matched' or row['match'].kind == 'suggested' and row['match'].reason == 'versions']


class Assigned(NamedTuple):
    event_id: int | None
    linked: int
    not_pdf: int
    left_out: int
    left: int


def assigned_text(result):
    """One line for the user after "Assign all suggested"."""
    linked = result.linked
    if not linked:
        parts = ['No file was linked']
    elif linked == 1:
        parts = ['1 file linked to its set']
    else:
        parts = [f'{linked:,} files linked to their sets']
    if result.not_pdf:
        parts.append(_not_pdf_text(result.not_pdf))
    if result.left_out:
        count = result.left_out
        parts.append('1 was left out: scan the folder again' if count == 1 else f'{count:,} were left out: scan the folder again')
    if result.left:
        parts.append(f'{result.left:,} left, tap again')
    return ' · '.join(parts)


def _row(db, identifier):
    row = db.execute('SELECT * FROM main.instruction_folder_file WHERE id=?', (identifier,)).fetchone()
    if row is None:
        raise ValueError(GONE)
    return row


def _open_row(db, identifier):
    """The row of a file that can be assigned, else the refusal."""
    row = _row(db, identifier)
    if row['file_id'] is not None:
        raise ValueError(LINKED)
    if row['ignored_at'] is not None:
        raise ValueError(IGNORED)
    return row


def _need_set(db, item_id):
    """Refuse what cannot take a linked PDF; a set may be only in the catalogue."""
    row = db.execute('SELECT kind,merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None and has_catalogue(db):
        row = db.execute('SELECT kind,NULL AS merged_into FROM catalogue.item WHERE id=? AND retired_at IS NULL', (item_id,)).fetchone()
    if row is None or row['kind'] != 'set' or row['merged_into'] is not None:
        raise ValueError(NOT_A_SET)
    if custom_items.is_custom(db, item_id):
        raise ValueError(CUSTOM_SET)


def _assignment(db, pairs):
    """Link `(row, item id)` pairs under one receipt, inside the caller's transaction."""
    from . import collection
    ids = [row['id'] for row, _ in pairs]
    before = collection.snapshot(db, 'instruction_folder_file', ids)
    made = [_link(db, row, item_id) for row, item_id in pairs]
    # Undo walks backwards: `file_id` is released before the row it names goes away.
    return collection.receipt(db, [('instruction_file', [], collection.snapshot(db, 'instruction_file', made)),
                                   ('instruction_folder_file', before, collection.snapshot(db, 'instruction_folder_file', ids))], 'save')


def _same_file(before, row):
    """Whether no scan changed the row since it was read: the set was chosen by this path, and these bytes were checked."""
    return all(before[key] == row[key] for key in ('path', 'size', 'mtime_ns'))


def assign(db, identifier, item_id):
    """Link one open file to a set. Returns the event id."""
    before = _open_row(db, identifier)
    _need_set(db, item_id)
    answer = _is_pdf(before['path'], need_folder=True)
    if answer is None:
        raise ValueError(NOT_THERE)
    if not answer:
        raise ValueError(NOT_A_PDF)
    with transaction(db):
        row = _open_row(db, identifier)
        _need_set(db, item_id)
        if not _same_file(before, row):
            raise ValueError(NOT_THERE)
        return _assignment(db, [(row, item_id)])


def assign_suggested(db):
    """Link every file with one clear suggestion, up to ASSIGN_LIMIT files or ASSIGN_SECONDS of opening. Returns an `Assigned`."""
    clear = suggested(to_assign(db))
    if not clear:
        raise ValueError(NO_SUGGESTION)
    chosen, not_pdf, left_out, opened = [], 0, 0, 0
    started = monotonic()
    for row in clear:
        if len(chosen) >= ASSIGN_LIMIT or opened and monotonic() - started >= ASSIGN_SECONDS:
            break
        if opened and opened % 50 == 0:
            yield_worker(db)
        opened += 1
        answer = _is_pdf(row['path'], need_folder=True)
        if answer is True:
            chosen.append(row)
        elif answer is False:
            not_pdf += 1
        else:
            left_out += 1
    left = len(clear) - opened
    if not chosen:
        raise ValueError(assigned_text(Assigned(None, 0, not_pdf, left_out, left)))
    with transaction(db):
        pairs = []
        for before in chosen:
            row = db.execute(f'SELECT * FROM main.instruction_folder_file WHERE id=? AND {_OPEN_ROWS}', (before['id'],)).fetchone()
            if row is None or not _same_file(before, row) or not _unmerged(db, before['item_id']):
                left_out += 1
            else:
                pairs.append((row, before['item_id']))
        if not pairs:
            raise ValueError(assigned_text(Assigned(None, 0, not_pdf, left_out, left)))
        return Assigned(_assignment(db, pairs), len(pairs), not_pdf, left_out, left)


def ignore(db, identifier, ignored):
    """Ignore a file, or stop ignoring it. Returns the event id."""
    from . import collection
    with transaction(db):
        row = _row(db, identifier)
        if row['file_id'] is not None:
            raise ValueError(LINKED)
        if (row['ignored_at'] is not None) == bool(ignored):
            raise ValueError('This file is already ignored' if ignored else 'This file is not ignored')
        before = collection.snapshot(db, 'instruction_folder_file', [row['id']])
        db.execute('UPDATE main.instruction_folder_file SET ignored_at=? WHERE id=?', (now() if ignored else None, row['id']))
        after = collection.snapshot(db, 'instruction_folder_file', [row['id']])
        return collection.receipt(db, [('instruction_folder_file', before, after)], 'save')
