"""The custom sets of the own-file import (#1878): check, compare, write and take back. `own_import` only calls this.

`own_import` imports this module, so what is needed from it is imported inside the functions."""
from datetime import datetime
import re

from ..store4 import custom_items as store
from ..store4.errors import Store4Error
from . import errors, own_export

TABLE = 'custom_set'
NOT_IN_FILE = 'The parts list this copy was built from is not in the file'
NOT_IN_APP = 'The parts list this copy was built from is not in this app'
_MAX_INT = 2**31 - 1
_NO_COLOUR = 1                                                  # the colour of a minifigure line
_DIGEST = re.compile(r'[0-9a-f]{64}')
_COMPARED = ('name', 'is_own', 'designer', 'link', 'licence')
_LINE_AS_FILED = ('position', 'raw_provider', 'raw_type', 'raw_no', 'raw_color', 'raw_name', 'quantity', 'is_spare')


def fold(number):
    """A custom number as the store compares it: trimmed, and without regard to the case of ASCII letters."""
    return store.clean_number(number).encode('utf-8', 'surrogatepass').lower()


def label(row):
    return f"{row.get('number')} {row.get('name')}"


# ---------- the file's member ----------

def _text(value):
    from .own_import import _scalar

    return isinstance(value, str) and _scalar(value)


def _whole(value, low):
    return type(value) is int and low <= value <= _MAX_INT


def _listed(value, allowed):
    return isinstance(value, str) and value in allowed


def _date(value):
    if not _text(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _unique(values):
    found = list(values)
    return len(found) == len(set(found))


def _ref_ok(ref):
    from .own_import import _scalar

    return isinstance(ref, dict) and all(_scalar(v) or (k == 'local' and isinstance(v, bool)) for k, v in ref.items())


def _line_ok(line):
    if not isinstance(line, dict):
        return False
    if not (_whole(line.get('position'), 0) and _listed(line.get('raw_provider'), own_export.RAW_PROVIDERS)
            and _listed(line.get('state'), own_export.LINE_STATES) and _text(line.get('raw_no')) and _text(line.get('raw_color'))
            and all(line.get(k) is None or _text(line[k]) for k in ('raw_type', 'raw_name'))
            and _whole(line.get('quantity'), 1) and isinstance(line.get('is_spare'), bool)):
        return False
    item, color = line.get('item'), line.get('color')
    if line['state'] == 'unmatched':
        return item is None and color is None
    return _ref_ok(item) and _ref_ok(color) and item.get('kind') in ('part', 'minifigure')


def _version_ok(version):
    if not isinstance(version, dict):
        return False
    file_name, digest, lines = version.get('file_name'), version.get('digest'), version.get('lines')
    return (_whole(version.get('seq'), 1) and isinstance(version.get('is_latest'), bool)
            and _listed(version.get('made_from'), own_export.MADE_FROM)
            and (version.get('format') is None or _listed(version['format'], own_export.PARTS_FORMATS))
            and (file_name is None or (_text(file_name) and file_name))
            and isinstance(digest, str) and _DIGEST.fullmatch(digest) is not None and _date(version.get('created_at'))
            and isinstance(lines, list) and all(map(_line_ok, lines)) and _unique(line['position'] for line in lines))


def _details_ok(row):
    """Whether the typed details are what `add` would store, unchanged."""
    from .custom_items import _detail_checks

    values = {field: row.get(field) for field in ('name', 'designer', 'licence', 'link')}
    if not all(value is None or _text(value) for value in values.values()):
        return False
    checks = dict(_detail_checks(values['name'], None, True, values['designer'], values['link'], values['licence']))
    try:
        return all(checks[field]() == value for field, value in values.items())
    except ValueError:
        return False


def _set_ok(row):
    if not isinstance(row, dict):
        return False
    number, versions = row.get('number'), row.get('versions')
    if not (_text(number) and store.number_ok(number) and store.clean_number(number) == number):
        return False
    if not (_details_ok(row) and isinstance(row.get('is_own'), bool) and _date(row.get('created_at'))):
        return False
    return (isinstance(versions, list) and all(map(_version_ok, versions)) and _unique(v['seq'] for v in versions)
            and sum(v['is_latest'] for v in versions) <= 1)


def keep(parsed_tables, manifest, kept_tables):
    """Check the optional custom-set member and keep its rows in the plan's tables."""
    declared = (manifest.get('counts') or {}).get(TABLE)
    if TABLE not in parsed_tables:
        if type(declared) is int and declared > 0:
            raise errors.ValidationFailed(f'Export file is missing data/{TABLE}.jsonl')
        return
    rows, seen = list(parsed_tables[TABLE]), set()
    for number, row in enumerate(rows, 1):
        if not _set_ok(row) or fold(row['number']) in seen:
            raise errors.ValidationFailed(f'data/{TABLE}.jsonl line {number}: not a valid custom set')
        seen.add(fold(row['number']))
    if type(declared) is int and declared != len(rows):
        raise errors.ValidationFailed(f'data/{TABLE}.jsonl holds {len(rows)} rows and the manifest says {declared}')
    kept_tables[TABLE] = rows


# ---------- classify ----------

def _history(row):
    return {v['seq']: [v[k] for k in ('is_latest', 'digest', 'made_from', 'format', 'file_name')] for v in row['versions']}


class Classified:
    """What the file's custom sets are here, and what the rest of the import asks about them."""

    def __init__(self, db, rows, find_item, find_color, left_out):
        self.left_out = left_out                                 # the file has custom sets, and they were not chosen
        self.db, self.find_item, self.find_color = db, find_item, find_color
        self.rows = {fold(row['number']): row for row in rows}
        self.entries, self.new, self.lines_unmatched = [], [], 0         # entries: (row, status, extra); new: (placeholder, row)
        self.planned = {}
        live = {}
        if rows:
            live = {fold(r['number']): r for r in own_export.custom_set_rows(db, own_export._items(db), own_export._colors(db))}
        for row in rows:
            self.entries.append((row, *self._status(row, live)))

    def _status(self, row, live):
        if store.find(self.db, row['number']):
            there = live[fold(row['number'])]
            differs = [field for field in _COMPARED if row.get(field) != there[field]]
            if _history(row) != _history(there):
                differs.append('versions')
            return ('difference', {'differs': differs}) if differs else ('here', {})
        try:
            store.refuse_number(self.db, row['number'])
        except Store4Error as error:
            return 'unresolved', {'reason': str(error)}
        placeholder = -(len(self.new) + 1)                      # binds in SQL and matches no row
        self.new.append((placeholder, row))
        self.planned[fold(row['number'])] = placeholder
        self.lines_unmatched += sum(1 for version in row['versions'] for line in version['lines']
                                    if line['state'] != 'unmatched' and self.resolve(line)[2] == 'unmatched')
        return 'new', {}

    def resolve(self, line):
        """`(item id, colour id, state)` a line of the file is stored with here; nothing is guessed."""
        if line['state'] != 'unmatched' and 'custom_number' not in line['item']:
            found = self.find_item(line['item'])
            if found is not None:
                color_id = _NO_COLOUR if line['item']['kind'] == 'minifigure' else self.find_color(line['color'])
                if color_id is not None:
                    return found, color_id, line['state']
        return None, None, 'unmatched'

    def item_id(self, ref):
        """The live custom set of a reference with a `custom_number`, a placeholder for a planned one, or None."""
        number = ref.get('custom_number')
        if not _text(number) or ref.get('kind') != 'set':
            return None
        placeholder = self.planned.get(fold(number))
        if placeholder is not None:
            return placeholder
        found = store.find(self.db, number)
        return found[0] if found else None

    def missing_reason(self, number):
        """Why no custom set was found for a number: a set the file holds can still be one that cannot be added."""
        return f'Custom set {number} is not in this app' if self.left_out or fold(number) in self.rows else f'Custom set {number} is neither in this app nor in the file'

    def copy_reason(self, row, item_id):
        """Why a copy row of a custom set cannot be added, or None."""
        if 'custom_version' not in row:
            return NOT_IN_FILE
        seq = row['custom_version']
        if seq is None:
            return None
        filed = self.rows.get(fold(row['item']['custom_number']))
        digest = next((v['digest'] for v in filed['versions'] if v['seq'] == seq), None) if filed and _whole(seq, 1) else None
        if digest is None:
            return NOT_IN_FILE
        if item_id > 0:                                   # the set was here already: its version must be the file's
            found = store.version_of(self.db, item_id, seq)
            if found is None or found[1] != digest:
                return NOT_IN_APP
        return None

    def list_into(self, counts, rows_out, new_rows, unresolved):
        """Add the file's custom sets to a classification, in the form of the other tables."""
        from .own_import import ROW_CAP

        t_counts = {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 0, 'lines_unmatched': self.lines_unmatched}
        t_rows = []
        for row, status, extra in self.entries:
            t_counts[status] += 1
            if status == 'unresolved' and len(unresolved) < ROW_CAP:
                unresolved.append({'table': TABLE, 'id': row['number'], 'reason': extra['reason']})
            if status != 'new' and len(t_rows) < ROW_CAP:
                t_rows.append({'id': row['number'], 'name': label(row), 'status': status, **extra})
        counts[TABLE] = t_counts
        rows_out[TABLE] = t_rows
        new_rows[TABLE] = [{'row': row} for _placeholder, row in self.new]


def classify(db, rows, find_item, find_color, left_out=False):
    return Classified(db, list(rows), find_item, find_color, left_out)


# ---------- write and undo ----------

def version_id(db, item_id, row):
    """The version of the set a copy row was built from, or None for a copy without a parts list."""
    seq = row.get('custom_version')
    found = None if seq is None else store.version_of(db, item_id, seq)
    return None if found is None else found[0]


def _write_version(db, part, item_id, version):
    """One version with its lines; gives `(version id, lines stored as unmatched that the file held as matched or inferred)`."""
    lines, unmatched = [], 0
    for line in sorted(version['lines'], key=lambda entry: entry['position']):
        found, color_id, state = part.resolve(line)
        if state == 'unmatched' and line['state'] != 'unmatched':
            unmatched += 1
        lines.append(dict({k: line.get(k) for k in _LINE_AS_FILED}, item_id=found, color_id=color_id, state=state))
    parts = dict(format=version.get('format'), file_name=version.get('file_name'), digest=version['digest'], lines=lines)
    made = store.add_version(db, item_id, parts, version['created_at'], made_from=version['made_from'],
                             given=dict(seq=version['seq'], is_latest=version['is_latest']))
    return made, unmatched


def write(db, plan_part, receipt, stamp):
    """Write the new custom sets of `plan_part` (the classifier) and record them; gives `({placeholder: item id}, lines unmatched)`."""
    from .collection import snapshot
    from .custom_items import _custom_rows, _line_ids, _named

    made, unmatched = {}, 0
    for placeholder, row in plan_part.new:
        item_id = store.create(db, name=row['name'], number=row['number'], is_own=row['is_own'], designer=row.get('designer'),
                               link=row.get('link'), licence=row.get('licence'), stamp=stamp, created_at=row['created_at'])
        version_ids, latest = [], None
        for version in sorted(row['versions'], key=lambda entry: entry['seq']):
            ident, lost = _write_version(db, plan_part, item_id, version)
            unmatched += lost
            version_ids.append(ident)
            if version['is_latest']:
                latest = ident
        made[placeholder] = item_id
        receipt.setdefault('custom_sets', []).append(dict(
            item_id=item_id, number=row['number'], latest=latest,
            after=dict(custom_item=_custom_rows(db, item_id), item=_named(db, item_id),
                       custom_item_version=snapshot(db, 'custom_item_version', version_ids),
                       custom_item_line=snapshot(db, 'custom_item_line', _line_ids(db, version_ids)))))
    return made, unmatched


def guard(db, receipt):
    """Refuse Undo when a custom set of this import changed or something else came to hang on it."""
    from .custom_items import _left_as_it_was, in_use
    from .own_import import CHANGED_ERROR

    own = dict(copy=list(receipt.get('copies', ())), wish=[w['id'] for w in receipt.get('wishes', ())])
    for entry in receipt.get('custom_sets', ()):
        latest = store.latest_version(db, entry['item_id'])
        if (not _left_as_it_was(db, entry['after']) or in_use(db, entry['item_id'], None, own=own)
                or (None if latest is None else latest['id']) != entry['latest']):      # a version that came to a set without a latest one
            raise ValueError(CHANGED_ERROR)


def take_back(db, receipt, stamp):
    for entry in receipt.get('custom_sets', ()):
        store.archive(db, entry['item_id'], stamp)
