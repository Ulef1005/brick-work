"""LDraw part and colour ids to Brick Work items and colours (#1098; design note in docs/adr/0048).

The mapping is Rebrickable's own, filled by the catalogue builder into `ldraw_part` and `ldraw_color` (`layers.ldraw_mappings`), and
widened here by a fixed list of rules for what an LDraw model names that Rebrickable does not list: a variant letter, a print, a name
a model file embeds (`<model> - <id>`), an alternate or mould in the inventory being matched. A `Resolver` answers from a connection with
the catalogue attached, writes nothing and never reads `item_link`. Use one Resolver per model: it remembers what it has looked up.

Part rules, the first hit wins; `matched` is only rule 1, every other rule is `inferred`, and nothing found is `unmatched`:
  1 ld_row     a Rebrickable part_mappings row of system LD (the one marked as an import when several parts share the id)
  2 embedded   `<model> - <id>`: the text after the last ` - `, run through rules 1, 3, 4 and 5 (rule `embedded>...`)
  3 identity   the id is itself a Rebrickable part number (a capital in Rebrickable's number is ignored)
  4 variant    the id plus `a`, then the id without a trailing letter after a digit
  5 print      the print suffix (`p..`, `pt..`, `px..`) stripped, rules 1, 3 and 4 on the plain part; `printed` is True
  6 alternate / mold  only with `within` (the item ids of the inventory being matched): when the result is not in it, the one
                      alternate (A) or mould (M) of it that is
A sub-part, a primitive, the colour codes 16 and 24 (inherit, edge) and a direct colour are `unmatched` with a reason: reading a
model's inheritance and files is the flattener's job, not this module's."""
from dataclasses import dataclass, replace
import json
import re

from .connect import has_catalogue

SUBPART_DIRS, PRIMITIVE_DIRS = {'s'}, {'p', '48'}
INHERIT_CODES = (16, 24)
DIRECT_COLOUR = 0x2000000                                  # LDraw direct colours are 0x2RRGGBB
VARIANT_TRAILING = re.compile(r'.*\d[a-z]')
PRINT_SUFFIX = re.compile(r'(.*?\d[a-z]?)(p[0-9a-z]+|pt[0-9a-z]+|px[0-9a-z]+)')
RELATIONS = {'A': 'alternate', 'M': 'mold'}                # the part_relationship types a model may be matched through
_WEAKER = {'matched': 0, 'inferred': 1, 'unmatched': 2}


@dataclass(frozen=True)
class Resolved:
    """One answer. `item_id` is the part, `color_id` the colour (None when not asked or not found); `item_ids` and `color_ids` hold
    every candidate when the mapping is ambiguous (then the id itself is None and `reason` is `ambiguous`)."""
    ldraw_id: str                                          # the id as asked, normalised (a colour: the code as text)
    used_id: str | None = None                             # the id the matching rule used (a variant, a stem, the embedded id)
    item_id: int | None = None
    item_ids: tuple = ()
    color_id: int | None = None
    color_ids: tuple = ()
    rule: str | None = None
    color_rule: str | None = None
    status: str = 'unmatched'                              # matched | inferred | unmatched (with both a part and a colour: the weaker)
    color_status: str | None = None
    reason: str | None = None                              # why unmatched: subpart primitive inherit direct ambiguous no_mapping unavailable
    printed: bool = False                                  # the plain part was matched, the print itself is not identified
    alternates: tuple = ()                                 # ((rel_type, item_id), ...) alternates and moulds of the part, A and M only


@dataclass(frozen=True)
class _Hit:
    rule: str
    used: str
    items: tuple
    chosen: int | None
    printed: bool = False


def normalise(raw):
    """`(id, kind)`: the id in lower case without a directory or `.dat`; `kind` names what is not a part (`subpart`, `primitive`)."""
    text = str(raw).strip().lower().replace('\\', '/')
    kind = None
    if '/' in text:
        head, text = text.rsplit('/', 1)
        top = head.split('/')[0].strip()
        kind = 'subpart' if top in SUBPART_DIRS else 'primitive' if top in PRIMITIVE_DIRS else None
    text = text.strip()
    if text.endswith('.dat'):
        text = text[:-4].strip()
    return text, kind


def tables_present(db, schema='catalogue'):
    """Does the catalogue (attached as `schema`, or a connection to the file itself as `main`) have the LDraw tables? A file built
    before #1098 has not."""
    if schema == 'catalogue' and not has_catalogue(db):
        return False
    found = {r[0] for r in db.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name IN ('ldraw_part', 'ldraw_color')")}
    return found == {'ldraw_part', 'ldraw_color'}


def has_rows(db, schema='catalogue'):
    """Does `schema` have the LDraw tables and at least one row in `ldraw_part` or `ldraw_color`?"""
    # single place for the availability rule, reuse it
    if not tables_present(db, schema):
        return False
    return bool(db.execute(f'SELECT 1 FROM {schema}.ldraw_part LIMIT 1').fetchone()
                or db.execute(f'SELECT 1 FROM {schema}.ldraw_color LIMIT 1').fetchone())


def hint_due(db):
    """Is there a catalogue without LDraw numbers, so that a model's missing parts cannot be tied?"""
    # the one place for the condition of the catalogue hint (#1430)
    return db is not None and not has_rows(db) and has_catalogue(db)


def cache_stamp(db, schema='catalogue'):
    """Return a cache-key token identifying the newest `{schema}.build` and LDraw mapping build."""
    if schema == 'catalogue' and not has_catalogue(db):
        return None
    row = db.execute(f'SELECT id, finished_at FROM {schema}.build ORDER BY id DESC LIMIT 1').fetchone()
    build = [row[0], row[1]] if row is not None else None
    part_build = None
    color_build = None
    if tables_present(db, schema):
        p_row = db.execute(f'SELECT max(build_id) FROM {schema}.ldraw_part').fetchone()
        c_row = db.execute(f'SELECT max(build_id) FROM {schema}.ldraw_color').fetchone()
        part_build = p_row[0] if p_row is not None else None
        color_build = c_row[0] if c_row is not None else None
    return [build, part_build, color_build]


def last_error(db, schema='catalogue'):
    """The `error` of the `ldraw` entry in `counts_json` of the newest `{schema}.build` row that ran the LDraw layer, or None. A later
    BrickLink list load adds a build row without that entry, so it must not hide the error."""
    if schema == 'catalogue' and not has_catalogue(db):
        return None
    row = db.execute(f"SELECT counts_json FROM {schema}.build WHERE json_extract(counts_json, '$.ldraw') IS NOT NULL "
                     'ORDER BY id DESC LIMIT 1').fetchone()
    if row is None or not row[0]:
        return None
    try:
        counts = json.loads(row[0])
    except ValueError:
        return None
    entry = counts.get('ldraw') if isinstance(counts, dict) else None
    return entry.get('error') if isinstance(entry, dict) else None


def summary(db, schema='catalogue'):
    """What the catalogue knows of the mapping, for the status screens and the status API: `{available, part_rows, ldraw_ids,
    colour_codes, built_at, source, files}`, or None when the catalogue has no LDraw rows (not attached, built before the mapping
    existed, or built from a download without Rebrickable's two files)."""
    if not has_rows(db, schema):
        return None
    row = (db.execute(f'SELECT build_id FROM {schema}.ldraw_part LIMIT 1').fetchone()
           or db.execute(f'SELECT build_id FROM {schema}.ldraw_color LIMIT 1').fetchone())
    build = db.execute(f'SELECT finished_at, counts_json, files_json FROM {schema}.build WHERE id=?', (row[0],)).fetchone()
    counts = json.loads(build['counts_json'] or '{}').get('ldraw') or {} if build else {}
    files = [f for f in json.loads(build['files_json'] or '[]') if f.get('name', '').split('.')[0] in ('part_mappings', 'color_mappings')] if build else []
    return {'available': True, 'part_rows': counts.get('part_rows'), 'ldraw_ids': counts.get('ldraw_ids'), 'colour_codes': counts.get('colour_codes'),
            'built_at': build['finished_at'] if build else None, 'source': "Rebrickable's part_mappings and color_mappings",
            'files': [{'name': f['name'], 'sha256': f.get('sha256'), 'rows': f.get('rows')} for f in files]}


class Resolver:
    """Resolves LDraw ids and colour codes against the attached catalogue; remembers every answer of its lifetime."""

    def __init__(self, db):
        self.db = db
        self._available = None
        self._parts, self._colours, self._capital = {}, {}, None

    def available(self):
        """Is there a mapping to resolve against? False for a catalogue file without the tables or built without the files."""
        if self._available is None:
            self._available = has_rows(self.db)
        return self._available

    # ---------- parts ----------

    def part(self, ldraw_id, *, within=None):
        """The part an LDraw id stands for. `within`: the set of item ids of the inventory being matched, which turns on rule 6."""
        text, kind = normalise(ldraw_id)
        key = (text, kind)
        if key not in self._parts:
            self._parts[key] = self._part(text, kind)
        found = self._parts[key]
        if within is not None and found.item_id is not None and found.item_id not in within:
            found = self._within(found, set(within))
        return found

    def _part(self, text, kind):
        if kind:
            return Resolved(text, reason=kind)
        if not self.available():
            return Resolved(text, reason='unavailable')
        hit = self._embedded(text) if ' - ' in text else self._hit(text)
        if hit is None:
            return Resolved(text, reason='no_mapping')
        rule = hit.rule
        if ' - ' in text:
            rule = 'embedded>' + rule
        ambiguous = hit.chosen is None
        status = 'unmatched' if ambiguous else 'matched' if rule == 'ld_row' else 'inferred'
        return Resolved(text, used_id=hit.used, item_id=hit.chosen, item_ids=hit.items, rule=rule, status=status,
                        reason='ambiguous' if ambiguous else None, printed=hit.printed,
                        alternates=self._alternates(hit.chosen) if hit.chosen else ())

    def _embedded(self, text):
        return self._hit(text.rsplit(' - ', 1)[1].strip())

    def _hit(self, text):
        """Rules 1, 3, 4 and 5 on one id; None when none of them finds a part."""
        return self._plain(text) or self._variant(text) or self._print(text)

    def _plain(self, text):
        """Rules 1 and 3."""
        return self._ld_row(text) or self._identity(text)

    def _ld_row(self, text):
        rows = self.db.execute('SELECT item_id, is_import FROM catalogue.ldraw_part WHERE ldraw_id=? ORDER BY item_id', (text,)).fetchall()
        if not rows:
            return None
        items = tuple(r[0] for r in rows)
        imports = [r[0] for r in rows if r[1]]
        chosen = items[0] if len(items) == 1 else imports[0] if len(imports) == 1 else None
        return _Hit('ld_row', text, items, chosen)

    def _identity(self, text):
        row = self.db.execute("SELECT id FROM catalogue.item WHERE born_provider='rebrickable' AND born_namespace='parts' AND born_key=?",
                              (text,)).fetchone()
        if row:
            return _Hit('identity', text, (row[0],), row[0])
        if self._capital is None:                          # Rebrickable numbers with a capital: found by their lower-case form, once
            self._capital = {}
            for item_id, key in self.db.execute("SELECT id, born_key FROM catalogue.item WHERE born_provider='rebrickable'"
                                                " AND born_namespace='parts' AND born_key<>lower(born_key)"):
                self._capital.setdefault(key.lower(), []).append(item_id)
        ids = tuple(sorted(self._capital.get(text, ())))
        return _Hit('identity', text, ids, ids[0] if len(ids) == 1 else None) if ids else None

    def _variant(self, text):
        for candidate in (text + 'a', text[:-1] if VARIANT_TRAILING.fullmatch(text) else None):
            hit = self._plain(candidate) if candidate else None
            if hit:
                return _Hit('variant', candidate, hit.items, hit.chosen)
        return None

    def _print(self, text):
        m = PRINT_SUFFIX.fullmatch(text)
        if not m:
            return None
        hit = self._plain(m.group(1)) or self._variant(m.group(1))
        return _Hit('print', hit.used, hit.items, hit.chosen, printed=True) if hit else None

    # ---------- rule 6 ----------

    def _neighbours(self, item_id):
        """`[(rel_type, item_id)]` of the alternates and moulds of an item, both directions, sorted."""
        rows = self.db.execute("""SELECT rel_type, parent_item_id FROM catalogue.part_relationship WHERE child_item_id=? AND rel_type IN ('A','M')
                                  UNION SELECT rel_type, child_item_id FROM catalogue.part_relationship WHERE parent_item_id=? AND rel_type IN ('A','M')
                                  ORDER BY 1, 2""", (item_id, item_id)).fetchall()
        return [(r[0], r[1]) for r in rows]

    def _alternates(self, item_id):
        return tuple(self._neighbours(item_id))

    def _within(self, found, within):
        """The part is not in the inventory: take the one alternate or mould of it that is, else leave the answer as it was."""
        near = [(rel, i) for rel, i in found.alternates if i in within]
        if len({i for _, i in near}) != 1:
            return found
        rel = 'A' if any(r == 'A' for r, _ in near) else near[0][0]
        return replace(found, item_id=near[0][1], item_ids=tuple(dict.fromkeys((*found.item_ids, near[0][1]))),
                       rule=RELATIONS[rel], status='inferred', reason=None, alternates=self._alternates(near[0][1]))

    # ---------- colours ----------

    def colour(self, code):
        """The Brick Work colour an LDraw colour code stands for."""
        try:
            number = int(code)
        except (TypeError, ValueError):
            return Resolved(str(code).strip(), reason='no_mapping')
        if number not in self._colours:
            self._colours[number] = self._colour(number)
        return self._colours[number]

    def _colour(self, number):
        text = str(number)
        if number in INHERIT_CODES:
            return Resolved(text, reason='inherit')
        if number >= DIRECT_COLOUR:
            return Resolved(text, reason='direct')
        if number < 0:                                     # no LDraw code is negative; a huge one would overflow the query
            return Resolved(text, reason='no_mapping')
        if not self.available():
            return Resolved(text, reason='unavailable')
        rows = self.db.execute('SELECT color_id, status, inverse_preferred FROM catalogue.ldraw_color WHERE ldraw_code=? ORDER BY color_id',
                               (number,)).fetchall()
        if not rows:
            return Resolved(text, reason='no_mapping')
        ids = tuple(r[0] for r in rows)
        chosen = next((r for r in rows if r[2]), None)
        if chosen is None:
            return Resolved(text, color_ids=ids, color_rule='ld_row', reason='ambiguous')
        return Resolved(text, color_id=chosen[0], color_ids=ids, color_rule='ld_row', status=chosen[1], color_status=chosen[1])

    # ---------- both ----------

    def resolve(self, ldraw_id, code, *, within=None):
        """A part in a colour: the part's answer with the colour's added, and the weaker of the two statuses."""
        part, colour = self.part(ldraw_id, within=within), self.colour(code)
        status = max(part.status, colour.status, key=_WEAKER.get)
        reason = part.reason or colour.reason
        return replace(part, color_id=colour.color_id, color_ids=colour.color_ids, color_rule=colour.color_rule,
                       color_status=colour.status, status=status, reason=reason)
