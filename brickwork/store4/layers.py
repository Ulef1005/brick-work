"""The mapping layers of the catalogue builder (design 3.2, 3.3, 3.7, 4.1): colour links, part / figure / set links, the
FTS link keys' source rows and `bl_digest`. Each layer is `layer(db, ctx)`; `ctx.report` collects what goes into counts_json.

Links are loaded for every item and colour of the new file, retired ones included: a retired part keeps the mapping the
CSV still lists, so carried inventories keep their `bl_digest`.

Precedence (3.3): local > shipped and rule. A local row replaces every shipped or rule row of the same (item, provider,
provider_kind, colour scope), so those are never loaded. The leg rule replaces all parts.csv rows of the parts it covers.
The set-number rule (decision 7) applies to items of kind `set` only: a zero-part set classified as gear, book or catalog
by its theme gets no `S` link, because BrickLink does not list it as a set (the design is silent; reported)."""
from collections import defaultdict
import hashlib
import itertools
import json
from pathlib import Path

from .bldigest import bl_digest
from . import identity
from .errors import DumpError
from .identity import color_link_order, item_link_order
from .mappings import COLUMNS, MAPPINGS_DIR, leg_rule, read_mapping

CONFIRMED = identity.CONFIRMED          # the catalogue never holds manual, so the extra status matches no row
LOCAL_FILES = {'parts.csv': 'parts', 'minifigs.csv': 'minifigs'}
ITEM_LINK_COLS = ('item_id', 'color_id', 'provider', 'provider_kind', 'provider_key', 'status', 'method', 'origin', 'preferred',
                  'evidence_digest', 'build_id')
COLOR_LINK_COLS = ('color_id', 'provider', 'provider_key', 'provider_name', 'status', 'method', 'origin', 'inverse_preferred', 'build_id')


# The single evidence hash, insert helper and name key of the catalogue builders: import them, do not write a copy.
def _evidence(*fields):
    return hashlib.sha256('\x1f'.join(str(f) for f in fields).encode()).hexdigest()


def _insert(db, table, cols, rows):
    db.executemany(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join(':' + c for c in cols)})", rows)


def _name_key(name):
    return ' '.join(name.casefold().split())


def _count(report, section, key, n=1):
    report.setdefault(section, {})
    report[section][key] = report[section].get(key, 0) + n


def shipped_version(mappings_dir):
    """The shipped mapping_version (every shipped file carries the same one)."""
    return read_mapping(Path(mappings_dir) / 'parts.csv')[0]['mapping_version']


def colour_links(db, ctx):
    """colors.csv -> color_link. Colours absent from the new file (live and retired ones are both in it) are skipped and counted; one inverse_preferred per provider key."""
    _, rows = read_mapping(ctx.mappings_dir / 'colors.csv')
    seen, flagged, out = set(), defaultdict(list), []
    for r in rows:
        color_id = ctx.color_ids.get(r['rb_color_id'])
        if color_id is None:
            _count(ctx.report, 'mapping_skipped', 'colour_links_colour_not_in_file')
            continue
        k = (r['provider'], r['provider_key'], color_id)
        if k in seen:
            _count(ctx.report, 'mapping_skipped', 'colour_links_duplicate')
            continue
        seen.add(k)
        row = dict(color_id=color_id, provider=r['provider'], provider_key=r['provider_key'], provider_name=r['provider_name'] or None,
                   status='matched', method='external_ids', origin='shipped', inverse_preferred=int(r['inverse_preferred'] == '1'),
                   build_id=ctx.build_id)
        out.append(row)
        if row['inverse_preferred']:
            flagged[(row['provider'], row['provider_key'])].append(row)
    for group in flagged.values():
        for row in sorted(group, key=lambda r: r['color_id'])[1:]:        # the unique index allows one per provider key: the lowest id
            row['inverse_preferred'] = 0
            _count(ctx.report, 'mapping_skipped', 'colour_inverse_preferred_dropped')
    _insert(db, 'color_link', COLOR_LINK_COLS, out)
    ctx.report['colour_links'] = len(out)


def _link(item_id, color_id, provider, kind, key, status, method, origin, preferred, evidence, build_id):
    return dict(item_id=item_id, color_id=color_id, provider=provider, provider_kind=kind, provider_key=key, status=status,
                method=method, origin=origin, preferred=int(preferred), evidence_digest=evidence, build_id=build_id)


_NOT_IN_FILE = object()


# The single colour-scope lookup of the mapping rows: None is unscoped, _NOT_IN_FILE is skipped and counted; use it rather than writing a copy.
def _scope_colour(ctx, rb_color_id, report_key):
    if rb_color_id == '':
        return None
    color_id = ctx.color_ids.get(rb_color_id)
    if color_id is None:
        _count(ctx.report, 'mapping_skipped', f'{report_key}_colour_not_in_file')
        return _NOT_IN_FILE
    return color_id


def _read_rows(ctx, path, name, namespace, origin, report_key):
    """Rows of a parts.csv-shaped file as link dicts for live items of `namespace`; the rest is skipped and counted."""
    _, rows = read_mapping(path)
    out = []
    for r in rows:
        item_id = ctx.item_ids.get((namespace, r['rb_part_num']))
        if item_id is None:
            _count(ctx.report, 'mapping_skipped', f'{report_key}_item_not_in_file')
            continue
        color_id = _scope_colour(ctx, r['rb_color_id'], report_key)
        if color_id is _NOT_IN_FILE:
            continue
        out.append(_link(item_id, color_id, r['provider'], r['provider_kind'], r['provider_key'], r['status'], r['method'], origin,
                         r['preferred'] == '1', _evidence(*(r[c] for c in COLUMNS[name])), ctx.build_id))
    return out


def _leg_rule_links(ctx, shipped):
    """The leg rule's links, which replace every parts.csv row of the parts they cover."""
    external = defaultdict(set)
    for r in shipped:
        if r['provider'] == 'bricklink' and r['provider_kind'] == 'P' and r['method'] == 'external_ids':
            external[ctx.part_num[r['item_id']]].add(r['provider_key'])
    _, colour_rows = read_mapping(ctx.mappings_dir / 'colors.csv')
    rule = []
    for r in leg_rule(ctx.parts, colour_rows, external):
        item_id = ctx.item_ids[('parts', r['rb_part_num'])]
        color_id = _scope_colour(ctx, r['rb_color_id'], 'leg_rule')
        if color_id is _NOT_IN_FILE:
            continue
        rule.append(_link(item_id, color_id, r['provider'], r['provider_kind'], r['provider_key'], r['status'], 'leg_rule', 'rule', True,
                          _evidence('leg_rule', r['rb_part_num'], r['rb_color_id'], r['provider_key'], r['status']), ctx.build_id))
    return rule


def _set_links(ctx):
    """The set exceptions, else the set-number rule, for every set."""
    _, exception_rows = read_mapping(ctx.mappings_dir / 'set_exceptions.csv')
    exceptions = defaultdict(list)
    for r in exception_rows:
        item_id = ctx.item_ids.get(('sets', r['rb_set_num']))
        if item_id is None:
            _count(ctx.report, 'mapping_skipped', 'set_exceptions_item_not_in_file')
            continue
        exceptions[item_id].append(_link(item_id, None, 'bricklink', r['provider_kind'], r['provider_key'], 'matched', 'set_exception',
                                         'shipped', True, _evidence(*(r[c] for c in COLUMNS['set_exceptions.csv'])), ctx.build_id))
    sets = []
    for set_num, item_id in ctx.set_ids:
        if item_id in exceptions:
            sets.extend(exceptions[item_id])
        else:
            sets.append(_link(item_id, None, 'bricklink', 'S', set_num, 'inferred', 'set_number', 'rule', True,
                              _evidence('set_number', set_num), ctx.build_id))
    return sets


def _local_links(ctx):
    """The local layer's links and the manifest report of each local file read."""
    local, manifests = [], {}
    if ctx.local_dir:
        for name, namespace in LOCAL_FILES.items():
            path = Path(ctx.local_dir) / name
            if not path.is_file():
                continue
            rows = _read_rows(ctx, path, name, namespace, 'local', f'local_{name[:-4]}')
            local.extend(rows)
            meta_path = path.with_name(name[:-4] + '.manifest.json')
            manifests[name] = dict(rows=len(rows), mapping_version=read_mapping(path)[0]['mapping_version'],
                                   manifest=json.loads(meta_path.read_text()) if meta_path.is_file() else None)
    return local, manifests


def _unique_with_one_preferred(ctx, rows):
    """One row per unique key, then at most one preferred per (item, provider, colour scope)."""
    unique, links = set(), []
    for r in rows:
        k = (r['provider'], r['provider_kind'], r['provider_key'], r['item_id'], r['color_id'] or 0)
        if k in unique:
            _count(ctx.report, 'mapping_skipped', 'item_links_duplicate')
            continue
        unique.add(k)
        links.append(r)
    flagged = defaultdict(list)
    for r in links:
        if r['preferred']:
            flagged[(r['item_id'], r['provider'], r['color_id'] or 0)].append(r)
    for group in flagged.values():
        for r in sorted(group, key=lambda r: (r['provider_kind'], r['provider_key']))[1:]:
            r['preferred'] = 0
            _count(ctx.report, 'mapping_skipped', 'preferred_resolved')
    return links


def item_links(db, ctx):
    """parts.csv + the rules + the local layer -> item_link, with the precedence of design 3.3. New branches go into the helpers, not back into this body."""
    shipped = _read_rows(ctx, ctx.mappings_dir / 'parts.csv', 'parts.csv', 'parts', 'shipped', 'parts_csv')
    rule = _leg_rule_links(ctx, shipped)
    leg_parts = {r['item_id'] for r in rule}
    kept = [r for r in shipped if r['item_id'] not in leg_parts]
    if len(shipped) > len(kept):
        _count(ctx.report, 'mapping_skipped', 'parts_csv_replaced_by_leg_rule', len(shipped) - len(kept))
    sets = _set_links(ctx)
    local, manifests = _local_links(ctx)
    scope = {(r['item_id'], r['provider'], r['provider_kind'], r['color_id']) for r in local}
    rest = []
    for r in kept + rule + sets:
        if (r['item_id'], r['provider'], r['provider_kind'], r['color_id']) in scope:
            _count(ctx.report, 'mapping_skipped', 'replaced_by_local')
        else:
            rest.append(r)
    links = _unique_with_one_preferred(ctx, local + rest)
    _insert(db, 'item_link', ITEM_LINK_COLS, links)
    by = {}
    for r in links:
        k = f"{r['origin']}/{r['method']}/{r['status']}"
        by[k] = by.get(k, 0) + 1
    ctx.report['item_links'] = dict(total=len(links), by_origin_method_status=dict(sorted(by.items())))
    if manifests:
        ctx.report['local_mappings'] = manifests


def _best_bricklink_links(db):
    """The best confirmed BrickLink link as (kind, key): unscoped by item, scoped by (item, colour)."""
    unscoped, scoped = {}, {}
    pools = defaultdict(list)
    for r in db.execute(f"SELECT item_id, color_id, provider_kind, provider_key, status, preferred FROM item_link"
                        f" WHERE provider='bricklink' AND status IN ({','.join('?' * len(CONFIRMED))})", CONFIRMED):
        pools[(r[0], r[1])].append(r)
    for (item_id, color_id), rows in pools.items():
        best = min(rows, key=lambda r: item_link_order(r[5], r[4], r[2], r[3]))
        (unscoped if color_id is None else scoped)[(item_id, color_id) if color_id is not None else item_id] = (best[2], best[3])
    return unscoped, scoped


def _bricklink_colour_keys(db):
    """{color_id: the best confirmed BrickLink colour key}."""
    colour = {}
    for color_id, key, status in db.execute(f"SELECT color_id, provider_key, status FROM color_link WHERE provider='bricklink'"
                                            f" AND status IN ({','.join('?' * len(CONFIRMED))})", CONFIRMED):
        if color_id not in colour or color_link_order(status, key) < colour[color_id][0]:
            colour[color_id] = (color_link_order(status, key), key)
    return {c: v[1] for c, v in colour.items()}


def _component_lines(db, unscoped):
    """The figure and set lines per inventory (few: kept in memory) and the inventories with a component that has no link."""
    extra = defaultdict(list)
    broken = set()
    for table in ('inventory_figure', 'inventory_set'):
        for inv, item_id, qty in db.execute(f'SELECT inventory_id, item_id, quantity FROM {table}'):
            found = unscoped.get(item_id)
            if found is None:
                broken.add(inv)
            else:
                extra[inv].append((found[0], found[1], None, 0, qty))
    return extra, broken


def _project_part_lines(group, link, colour, no_colour):
    """The part lines of one inventory in BrickLink space, or None at the first line that cannot be projected."""
    lines = []
    for _, item_id, color_id, spare, qty in group:
        found = link(item_id, color_id)
        if found is None:
            return None
        if color_id == no_colour:
            lines.append((found[0], found[1], None, spare, qty))
        elif color_id not in colour:
            return None
        else:
            lines.append((found[0], found[1], colour[color_id], spare, qty))
    return lines


def bl_digests(db, ctx):
    """inventory.bl_digest: every line projected through the catalogue's own links (design 3.2's resolution function). New branches go into the helpers, not back into this body."""
    unscoped, scoped = _best_bricklink_links(db)
    colour = _bricklink_colour_keys(db)
    no_colour = ctx.color_ids.get('9999')

    def link(item_id, color_id):
        return scoped.get((item_id, color_id)) or unscoped.get(item_id)

    extra, broken = _component_lines(db, unscoped)
    broken |= ctx.incomplete_inventories                       # a skipped dump line: the list is not what Rebrickable has
    digests = {}
    cursor = db.execute('SELECT inventory_id, item_id, color_id, is_spare, quantity FROM inventory_part ORDER BY inventory_id')
    for inv, group in itertools.groupby(cursor, key=lambda r: r[0]):
        part_lines = None if inv in broken else _project_part_lines(group, link, colour, no_colour)
        digests[inv] = None if part_lines is None else bl_digest(list(extra.get(inv, ())) + part_lines)
    for (inv,) in db.execute('SELECT id FROM inventory').fetchall():
        if inv not in digests:                                 # no part lines: figure and set lines only
            digests[inv] = None if inv in broken else bl_digest(extra.get(inv, ()))
    db.executemany('UPDATE inventory SET bl_digest=? WHERE id=?', [(d, i) for i, d in digests.items()])
    have = sum(1 for d in digests.values() if d)
    ctx.report['bl_digest'] = dict(with_digest=have, null=len(digests) - have)
    ctx.report['bl_digest_incomplete'] = len(ctx.incomplete_inventories)


LDRAW_PART_COLS = ('ldraw_id', 'item_id', 'is_import', 'is_export', 'build_id')
LDRAW_COLOUR_COLS = ('ldraw_code', 'color_id', 'ldraw_name', 'is_import', 'is_export', 'status', 'inverse_preferred', 'build_id')


def read_ldraw(dump):
    """The LDraw rows of Rebrickable's two optional files, `{present, parts, colours, error}`. The files are optional and a file that
    cannot be read or whose header changed only costs this layer: it is skipped and `error` says why, the catalogue is built."""
    if not (dump.has('part_mappings') and dump.has('color_mappings')):
        lost = [n for n in ('part_mappings', 'color_mappings') if n in dump.unreadable]
        if lost:
            return dict(present=False, parts=[], colours=[], error=f'{lost[0]} cannot be read: {dump.unreadable[lost[0]]}')
        both = dump.has('part_mappings') or dump.has('color_mappings')
        return dict(present=False, parts=[], colours=[], error='only one of part_mappings and color_mappings is in the download' if both else None)
    try:
        parts = [r for r in dump.rows('part_mappings') if r[1] == 'LD']
        colours = [r for r in dump.rows('color_mappings') if r[1] == 'LD']
    except DumpError as exc:
        return dict(present=False, parts=[], colours=[], error=str(exc))
    return dict(present=True, parts=parts, colours=colours, error=None)


def _flag(text):
    return int(text == 'True')


def ldraw_mappings(db, ctx):
    """part_mappings.csv.gz and color_mappings.csv.gz (system LD) -> ldraw_part, ldraw_color (#1098). A row naming an item or colour
    the new file lacks is skipped and counted. One colour per LDraw code is marked `inverse_preferred`: a lone row (`matched` when
    an import row, `inferred` when not); of several rows, the only import row; of several import rows the colour whose Rebrickable
    id is the code, else the lowest id (`inferred`, Rebrickable did not choose); none when several rows have no import row. Every
    row is kept, so the direction Rebrickable to LDraw stays complete."""
    found = ctx.ldraw or dict(present=False, parts=[], colours=[], error=None)
    report = dict(present=found['present'], part_rows=0, ldraw_ids=0, multi_item_ids=0, colour_rows=0, colour_codes=0,
                  multi_colour_codes=0, error=found['error'])
    ctx.report['ldraw'] = report
    seen, part_rows = set(), []
    for r in found['parts']:
        item_id = ctx.item_ids.get(('parts', r[0]))
        if item_id is None:
            _count(ctx.report, 'mapping_skipped', 'ldraw_part_not_in_file')
            continue
        key = (r[2].lower(), item_id)
        if key in seen:
            _count(ctx.report, 'mapping_skipped', 'ldraw_part_duplicate')
            continue
        seen.add(key)
        part_rows.append(dict(ldraw_id=key[0], item_id=item_id, is_import=_flag(r[4]), is_export=_flag(r[3]), build_id=ctx.build_id))
    db.executemany(f"INSERT INTO ldraw_part({','.join(LDRAW_PART_COLS)}) VALUES({','.join(':' + c for c in LDRAW_PART_COLS)})", part_rows)
    per_id = defaultdict(set)
    for row in part_rows:
        per_id[row['ldraw_id']].add(row['item_id'])
    report.update(part_rows=len(part_rows), ldraw_ids=len(per_id), multi_item_ids=sum(1 for v in per_id.values() if len(v) > 1))
    seen, by_code, out_of_range = set(), defaultdict(list), 0
    for r in found['colours']:
        color_id = ctx.color_ids.get(r[0])
        if color_id is None:
            _count(ctx.report, 'mapping_skipped', 'ldraw_colour_not_in_file')
            continue
        try:
            code = int(r[2])
        except ValueError:
            _count(ctx.report, 'mapping_skipped', 'ldraw_colour_code_not_a_number')
            continue
        if not 0 <= code < 2**63:
            _count(ctx.report, 'mapping_skipped', 'ldraw_colour_code_out_of_range')
            out_of_range += 1
            continue
        if (code, color_id) in seen:
            _count(ctx.report, 'mapping_skipped', 'ldraw_colour_duplicate')
            continue
        seen.add((code, color_id))
        by_code[code].append(dict(ldraw_code=code, color_id=color_id, ldraw_name=r[3] or None, is_import=_flag(r[5]), is_export=_flag(r[4]),
                                  status='matched', inverse_preferred=0, build_id=ctx.build_id, _key=r[0]))
    for code, rows in by_code.items():
        if len(rows) == 1:
            rows[0]['inverse_preferred'] = 1
            if not rows[0]['is_import']:
                rows[0]['status'] = 'inferred'
            continue
        imports = [x for x in rows if x['is_import']]
        if len(imports) == 1:
            imports[0]['inverse_preferred'] = 1
        elif imports:
            pick = next((x for x in imports if x['_key'] == str(code)), None) or min(imports, key=lambda x: x['color_id'])
            pick['inverse_preferred'], pick['status'] = 1, 'inferred'
    colour_rows = [x for rows in by_code.values() for x in rows]
    db.executemany(f"INSERT INTO ldraw_color({','.join(LDRAW_COLOUR_COLS)}) VALUES({','.join(':' + c for c in LDRAW_COLOUR_COLS)})", colour_rows)
    report.update(colour_rows=len(colour_rows), colour_codes=len(by_code), multi_colour_codes=sum(1 for v in by_code.values() if len(v) > 1))
    if out_of_range and report['error'] is None:
        report['error'] = f"{out_of_range} LDraw colour {'code' if out_of_range == 1 else 'codes'} out of range {'was' if out_of_range == 1 else 'were'} skipped"


# The LDraw layer sits before bl_digests, which stays last: builder.LAYERS puts the BrickLink list carry between the two.
DEFAULT_LAYERS = [colour_links, item_links, ldraw_mappings, bl_digests]

# FTS keys: the born key plus every linked provider key (all statuses: a to_check candidate is searchable too). The builder
# fills it for every live item; the BrickLink list import refreshes the rows of the items it changed (`AND i.id IN (...)`).
FTS_INSERT = """INSERT INTO item_fts(item_id, kind, name, keys)
                SELECT i.id, i.kind, i.name, i.born_key || coalesce(' ' || (SELECT group_concat(k, ' ') FROM
                    (SELECT DISTINCT provider_key AS k FROM item_link l WHERE l.item_id=i.id ORDER BY provider_key)), '')
                FROM item i WHERE i.retired_at IS NULL"""
