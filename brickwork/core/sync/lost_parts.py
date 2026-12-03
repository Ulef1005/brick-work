"""Lost Parts from Rebrickable (#457): the user's Lost Parts list becomes missing marks on the matching copy, as part of a Rebrickable pull.

Rebrickable records a lost part against a set, not a copy. A set with exactly one live copy here is applied automatically; with several the
plan lists that set's lost parts and the person picks the copy. A lost part is matched to a part line of the copy by part and colour through the
Rebrickable numbers the collection knows for the line's item and colour (a Rebrickable-born item or colour is its own number, a local BrickLink
one counts through a confirmed Rebrickable link), so a copy on BrickLink's part list matches too. What cannot be matched is listed with the reason.

Which count is kept is the setting `rebrickable_lost_parts_rule` (`RULES`). Nothing is cleared when the list was not read whole: a failed read or
any row that could not be read turns clearing off for that run, so a changed reply can never wipe the marks. The marks are written by
`checker.mark` (one `part_check` receipt per copy, the derived completeness follows); the pull's receipt keeps those event ids and its Undo
takes every one of them back."""
import json

from ...store4.errors import Store4Error
from .. import checker, wishlists

KEY = 'rebrickable_lost_parts_rule'
DEFAULT_RULE = 'per_part'
# (value, label, one line) in the order Settings shows them.
RULES = (
    ('add_only', 'Add only', 'The sync only adds missing marks. Where both sides have a count, the larger is kept. Nothing is cleared.'),
    ('per_part', 'Rebrickable wins per part',
     "For a part Rebrickable lists as lost, Rebrickable's count replaces yours, also when it is smaller. Marks on other parts stay."),
    ('per_set', 'Rebrickable wins per set',
     "A set with at least one Lost Part on Rebrickable becomes exactly Rebrickable's list. Other missing marks on that copy are cleared."),
    ('everything', 'Rebrickable wins everywhere',
     "Every synced set becomes exactly Rebrickable's list. A set with no Lost Parts there loses its missing marks."))
RULE_VALUES = tuple(r[0] for r in RULES)
RULE_LABELS = {r[0]: r[1] for r in RULES}
RULE_NOTES = {r[0]: r[2] for r in RULES}


def valid_rule(value):
    """The rule named by `value`, or ValueError naming the four."""
    if value not in RULE_VALUES:
        raise ValueError('Choose add_only, per_part, per_set or everything for ' + KEY)
    return value


def rule(db):
    """The rule in force: the stored value when it is one of the four, else the default (an unknown stored value reads as the default)."""
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (KEY,)).fetchone()
    return row[0] if row and row[0] in RULE_VALUES else DEFAULT_RULE


# Matching -------------------------------------------------------------------------------------

def _copies(db, item_ids):
    """`{item id: [copy row, ...]}` of the live copies, oldest first."""
    packed = json.dumps(sorted(set(item_ids)))
    found = {}
    for r in db.execute('''SELECT c.id, c.item_id, c.condition, c.completeness, c.note, c.created_at,
                                  (SELECT coalesce(sum(missing), 0) FROM main.copy_part p WHERE p.copy_id=c.id AND p.retired_at IS NULL) AS missing
                           FROM main.copy c WHERE c.archived_at IS NULL AND c.item_id IN (SELECT value FROM json_each(?)) ORDER BY c.created_at, c.id''', (packed,)):
        found.setdefault(r['item_id'], []).append(dict(r))
    return found


def copy_label(copy):
    """One line that tells copies of a set apart in the chooser."""
    words = [{'new': 'New', 'used': 'Used'}.get(copy['condition'], 'Condition not set'),
             {'sealed': 'sealed', 'complete': 'complete', 'incomplete': 'incomplete'}.get(copy['completeness'], 'completeness not set'),
             f"{copy['missing']} missing", 'added ' + str(copy['created_at'])[:10]]
    if copy.get('note'):
        words.append(str(copy['note'])[:40])
    return ' · '.join(words)


def _live_set_lines(db, copy_id):
    """The copy's live set lines as dicts, by id (a figure's own parts are not Rebrickable's set lines); single place, use it rather than writing a copy."""
    return [dict(r) for r in db.execute('''SELECT id, item_id, color_id, is_spare, quantity, missing FROM main.copy_part
                                           WHERE copy_id=? AND copy_figure_id IS NULL AND retired_at IS NULL ORDER BY id''', (copy_id,))]


def _lines(db, copy_id, lines=None):
    """The copy's live set lines and the Rebrickable numbers of their items and colours.
    `lines` are the lines of a copy not made yet (`preview_new`), in the same shape."""
    if lines is None:
        lines = _live_set_lines(db, copy_id)
    numbers = wishlists._rebrickable_numbers(db, {l['item_id'] for l in lines})
    colours = wishlists._rebrickable_colours(db, {l['color_id'] for l in lines})
    index = {}
    for line in lines:
        for part_no in numbers.get(line['item_id'], ()):
            for colour in colours.get(line['color_id'], ()):
                index.setdefault((part_no, str(colour), bool(line['is_spare'])), []).append(line)
    return lines, index


def preview_new(db, item_id, rows, how):
    """What `changes` would do on the copy a pull is about to make of the set (the Add preselection `add._add_copy` uses): the copy's lines
    are built and their items and colours projected as `create_copy_in` does, inside a savepoint that is rolled back, so it writes nothing.
    None when the set has no part list yet (its copy is made without lines)."""
    from ...store4 import copies as store_copies
    try:
        choice = store_copies.part_list_choices(db, item_id)['preselected']
        if choice is None:
            return None
        try:
            target = store_copies.build_target(db, item_id, choice)
        except store_copies.BrickLinkPending:
            target = store_copies.build_target(db, item_id, store_copies._pending_base(db, item_id))
    except Store4Error:                                 # no part list, or one the catalogue cannot give: never stops the pull preview
        return None
    found = sorted(((item, colour, spare), quantity) for (figure, item, colour, spare), quantity in target.lines().items() if figure is None)
    if not found:
        return None
    lines = [dict(id=-n, item_id=item, color_id=colour, is_spare=spare, quantity=quantity, missing=0)
             for n, ((item, colour, spare), quantity) in enumerate(found, 1)]
    db.execute('SAVEPOINT lost_parts_preview')
    try:
        store_copies._project(db, target)               # the Rebrickable numbers of items and colours the collection does not hold yet
        return changes(db, None, rows, how, lines=lines)
    except Store4Error:
        return None
    finally:
        db.execute('ROLLBACK TO lost_parts_preview')
        db.execute('RELEASE lost_parts_preview')


def changes(db, copy_id, rows, how, *, clear_set=False, lines=None):
    """What the rule does to one copy, from the set's lost rows `rows` (may be empty): `dict(edits, added, replaced, cleared, unmatched, same,
    not_cleared)`. `edits` is `[(token, fields)]` for `checker.mark`; `added`/`replaced`/`cleared` are lists of `dict(part_no, color_id,
    is_spare, before, after)`; `unmatched` lists `dict(part_no, color_id, is_spare, quantity, reason)`. `how` is the rule that applies (a rule
    that clears is passed as `per_part` when clearing is off). `clear_set` is true when the rule clears this set's other marks. A set with an
    unmatched lost part is not cleared (`not_cleared` says so): the line it names may be one that is marked here. `lines` (with `copy_id`
    None) previews a copy the pull has not made yet."""
    lines, index = _lines(db, copy_id, lines)
    out = dict(edits=[], trail=[], added=[], replaced=[], cleared=[], unmatched=[], same=0, not_cleared=None)
    listed = set()

    def record(bucket, line, part_no, colour, after):
        out[bucket].append(dict(part_no=part_no, color_id=colour, is_spare=bool(line['is_spare']), before=line['missing'], after=after))
        out['edits'].append(('p:%d' % line['id'], dict(missing=after, checked=True) if after else dict(missing=0)))
        out['trail'].append(['p:%d' % line['id'], line['missing'], after])
    # An item can have several Rebrickable numbers, so two lost rows can name one line: they are one lost count on that line, never two edits.
    resolved = {}
    for row in rows:
        key = (row['part_no'], str(row['color_id']), bool(row['is_spare']))
        found = index.get(key, [])
        shown = dict(part_no=row['part_no'], color_id=row['color_id'], is_spare=bool(row['is_spare']), quantity=row['quantity'])
        if not found:
            out['unmatched'].append(dict(shown, reason='No line for this ' + ('spare ' if row['is_spare'] else '') + 'part in this colour on the copy'))
            continue
        if len({l['id'] for l in found}) > 1:
            out['unmatched'].append(dict(shown, reason='Several lines of the copy match this part and colour'))
            continue
        line = found[0]
        if line['id'] in resolved:
            resolved[line['id']][1]['quantity'] += row['quantity']
        else:
            resolved[line['id']] = (line, dict(row))
    for line, row in resolved.values():
        shown = dict(part_no=row['part_no'], color_id=row['color_id'], is_spare=bool(row['is_spare']), quantity=row['quantity'])
        listed.add(line['id'])
        if row['quantity'] > line['quantity']:
            out['unmatched'].append(dict(shown, reason=f"Rebrickable lost {row['quantity']} but the copy's line holds {line['quantity']}"))
            continue
        want = max(line['missing'], row['quantity']) if how == 'add_only' else row['quantity']
        if want == line['missing']:
            out['same'] += 1
        elif line['missing'] == 0:
            record('added', line, row['part_no'], row['color_id'], want)
        else:
            record('replaced', line, row['part_no'], row['color_id'], want)
    if clear_set:
        if out['unmatched']:
            out['not_cleared'] = 'Nothing was cleared on this copy because %d lost %s could not be matched' % (
                len(out['unmatched']), 'part' if len(out['unmatched']) == 1 else 'parts')
        else:
            numbers = wishlists._rebrickable_numbers(db, {l['item_id'] for l in lines})
            for line in lines:
                if line['id'] not in listed and line['missing'] > 0:
                    part_no = sorted(numbers.get(line['item_id'], {''}))[0]
                    out['cleared'].append(dict(part_no=part_no, color_id=None, is_spare=bool(line['is_spare']), before=line['missing'], after=0))
                    out['edits'].append(('p:%d' % line['id'], dict(missing=0)))
                    out['trail'].append(['p:%d' % line['id'], line['missing'], 0])
    return out


def fingerprint(result):
    """The edits of one `changes` result as plain data, `[line token, missing before, missing after]`: the plan keeps it, and the apply writes a copy only when the copy still gives the same
    edits, so a mark made after the preview is never cleared by a pull that did not show it."""
    return sorted(result['trail'])


def short(result):
    """The numbers of one `changes` result."""
    return dict(added=len(result['added']), replaced=len(result['replaced']), cleared=len(result['cleared']),
                cleared_pieces=sum(c['before'] for c in result['cleared']), unmatched=len(result['unmatched']), same=result['same'])


def clears(how, has_rows):
    """Whether the rule `how` clears the other marks of a set that has (`has_rows`) or has no Lost Parts on Rebrickable."""
    return how == 'everything' or (how == 'per_set' and has_rows)


# The plan ---------------------------------------------------------------------------------------

def by_set(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row['set_no'], []).append(row)
    return grouped


def plan_section(db, read, owned_numbers, translate, *, how, on, adds=None):
    """The `lost` part of a pull plan. `read` is the adapter's answer (`dict(rows, unreadable)`) or the reason it failed (text), None when off;
    `owned_numbers` are the synced owned set numbers (what the everything rule works on); `translate` maps set numbers to item ids. `adds`
    (`{item id: copies}`) are the copies the same pull adds (#513): a set with no copy here that the pull brings in once is matched against
    the lines that copy will get (state `new`), so one pull marks it. New branches go into the `_entry_*` helpers, not back into this body."""
    adds = adds or {}
    section = dict(on=on, rule=how, status='off', owned=[], message=None, unreadable=0, rows=[], sets=[], unmatched_sets=[], clearing=True,
                   summary=dict(sets=0, added=0, replaced=0, cleared=0, cleared_pieces=0, unmatched=0, pick=0, unreadable=0))
    if not on:
        return section
    if not isinstance(read, dict):
        section.update(status='failed', message='Lost Parts were not read: ' + (read or 'no answer') + '. Nothing was changed for them.', clearing=False)
        return section
    rows = read['rows']
    section.update(status='read', rows=rows, unreadable=read['unreadable'], owned=sorted(owned_numbers))
    if read['unreadable']:
        section['clearing'] = False
        section['message'] = '%d %s could not be read, so nothing is cleared this time.' % (
            read['unreadable'], 'Lost Parts row' if read['unreadable'] == 1 else 'Lost Parts rows')
    effective = _effective(how, section['clearing'])
    grouped = by_set(rows)
    numbers = set(grouped) | (set(owned_numbers) if effective == 'everything' else set())
    mapping = translate(db, numbers)
    copies = _copies(db, [i for i in mapping.values() if i])
    summary = section['summary']
    summary['unreadable'] = read['unreadable']
    for number in sorted(numbers):
        mine = grouped.get(number, [])
        item = mapping.get(number)
        if item is None:
            if mine:
                section['unmatched_sets'].append(dict(set_no=number, parts=len(mine), pieces=sum(r['quantity'] for r in mine),
                                                      reason='No unique set in Brick Work for this number'))
                summary['unmatched'] += len(mine)
            continue
        held = copies.get(item, [])
        if not held:
            if not mine:
                continue                                    # a copy the pull makes has no marks to clear
            entry = _entry_new(db, section, number, item, mine, adds.get(item, 0), effective)
        else:
            entry = dict(set_no=number, item_id=item, parts=len(mine), pieces=sum(r['quantity'] for r in mine),
                         copies=[dict(id=c['id'], label=copy_label(c)) for c in held], copy_id=None, state='ready', preview=None)
            if len(held) > 1:
                entry = _entry_pick(db, summary, entry, held, mine, effective)
            else:
                entry = _entry_ready(db, summary, entry, held[0], mine, effective)
        if entry is not None:
            section['sets'].append(entry)
    summary['sets'] = len(section['sets'])
    return section


def _effective(rule, clearing):
    """The rule that applies: the stored one, or `per_part` in place of a clearing rule when clearing is off; single place, use it rather than writing a copy."""
    return rule if clearing else ('per_part' if rule in ('per_set', 'everything') else rule)


def _entry_new(db, section, number, item, mine, coming, effective):
    """A set with no copy here: the entry that previews the copy the pull makes, else None after listing the set as unmatched with the reason."""
    summary = section['summary']
    result = preview_new(db, item, mine, effective) if coming == 1 else None
    if result is not None:
        entry = dict(set_no=number, item_id=item, parts=len(mine), pieces=sum(r['quantity'] for r in mine), copies=[], copy_id=None,
                     state='new', preview=dict(short(result), unmatched_list=result['unmatched'], not_cleared=None,
                                               parts=result['added'], cleared_list=[]))
        for name in ('added', 'unmatched'):
            summary[name] += entry['preview'][name]
        return entry
    reason = ('No copy of this set in the collection yet. Pull its copy first, then sync again' if not coming else
              'This pull adds %d copies of this set. Sync again afterwards and choose the copy' % coming if coming > 1 else
              'The set has no part list yet. Sync again once its copy has one')
    section['unmatched_sets'].append(dict(set_no=number, parts=len(mine), pieces=sum(r['quantity'] for r in mine), reason=reason))
    summary['unmatched'] += len(mine)
    return None


def _entry_pick(db, summary, entry, held, mine, effective):
    """A set with several copies: the entry with what choosing each copy would do, or None when there is nothing to choose a copy for."""
    if not mine and not any(c['missing'] for c in held):
        return None                                         # nothing to choose a copy for
    entry['state'] = 'pick'
    entry['lost'] = [dict(part_no=r['part_no'], color_id=r['color_id'], quantity=r['quantity'], is_spare=r['is_spare']) for r in mine]
    summary['pick'] += 1
    # What choosing each copy would do, so the chooser says what it clears before the pull and the apply can tell a changed copy.
    entry['previews'] = {}
    fits = []                                               # #798: the copies on which every lost part finds its line
    for c, shown_copy in zip(held, entry['copies']):
        result = changes(db, c['id'], mine, effective, clear_set=clears(effective, bool(mine)))
        entry['previews'][c['id']] = dict(short(result), fingerprint=fingerprint(result))
        words = [w for w in ('adds %d' % len(result['added']) if result['added'] else '',
                             'replaces %d' % len(result['replaced']) if result['replaced'] else '',
                             'clears %d %s' % (len(result['cleared']), 'mark' if len(result['cleared']) == 1 else 'marks') if result['cleared'] else '',
                             '%d not matched' % len(result['unmatched']) if result['unmatched'] else '') if w]
        shown_copy['effect'] = ', '.join(words) or 'no change'
        if mine and not result['unmatched']:
            fits.append(c['id'])
    entry['fit'] = fits[0] if len(fits) == 1 else None      # one copy fits: it is preselected; else the chooser says "Choose a copy"
    return entry


def _entry_ready(db, summary, entry, copy, mine, effective):
    """A set with one copy: the entry with its preview, or None when the rule changes nothing on it."""
    entry['copy_id'] = copy['id']
    result = changes(db, copy['id'], mine, effective, clear_set=clears(effective, bool(mine)))
    if not (result['added'] or result['replaced'] or result['cleared'] or result['unmatched']):
        return None
    entry['preview'] = dict(short(result), fingerprint=fingerprint(result), unmatched_list=result['unmatched'], not_cleared=result['not_cleared'],
                            parts=result['added'] + result['replaced'], cleared_list=result['cleared'])
    for name in ('added', 'replaced', 'cleared', 'cleared_pieces', 'unmatched'):
        summary[name] += entry['preview'][name]
    return entry


# The apply --------------------------------------------------------------------------------------

def apply(db, section, ticked, picks, *, new_copies=(), translate=None, flag_name=None):
    """Write the ticked sets' marks inside the open pull transaction. `ticked` is the list of set numbers (None: every set that has a copy to
    use), `picks` maps a set number to the chosen copy id. Returns `dict(events, sets, added, replaced, cleared, unmatched, left_out)`; `events`
    are the `part_check` receipts the pull's Undo takes back. Everything is recomputed against what the collection holds now, with the rule
    the plan froze. A copy this pull just made (`new_copies`) is written only for a set the plan marked `new` (#513): the set had no copy and
    the pull made exactly one.

    #489: a copy that gets marks is labelled `checked_by='rebrickable'` (`checker.mark_pulled`), and so is the pulled copy of an owned set that has no Lost
    Parts at all, but only when the whole list was read and the set has one live copy that carries the pull's tag `flag_name` and that nobody has checked or
    marked (`labelled`). A set's other copies are never labelled: a Lost Part belongs to the set, and only the copy that received it is the pulled one.
    New branches go into the helpers (`_check_input`, `_copy_for`), not back into this body."""
    report = dict(events=[], sets=[], added=0, replaced=0, cleared=0, unmatched=[], left_out=[], skipped=[], labelled=[])
    whole = section.get('unreadable') == 0
    if section.get('status') != 'read':
        return report
    how = _effective(section['rule'], section['clearing'])
    picks = picks or {}
    wanted = _check_input(section, ticked, picks)
    grouped = by_set(section['rows'])
    for number, entry in wanted.items():
        if ticked is not None and entry['state'] != 'pick' and number not in ticked:
            continue                                        # a set with several copies has no tick: its pick (or none) says
        live = _copies(db, [entry['item_id']]).get(entry['item_id'], [])
        copy_id = _copy_for(entry, number, live, new_copies, picks, report)
        if copy_id is None:
            continue
        mine = grouped.get(number, [])
        result = changes(db, copy_id, mine, how, clear_set=entry['state'] != 'new' and clears(how, bool(mine)))   # a new copy has nothing to clear
        previewed = (entry.get('previews') or {}).get(copy_id) if entry['state'] == 'pick' else entry.get('preview')
        if previewed is not None and 'fingerprint' in previewed and [list(e) for e in previewed['fingerprint']] != fingerprint(result):
            report['skipped'].append(dict(set_no=number, reason='The missing parts of this copy changed since the preview. Preview the pull again'))
            continue
        report['unmatched'] += [dict(u, set_no=number) for u in result['unmatched']]
        if result['edits']:
            report['events'].append(checker.mark_pulled(db, copy_id, result['edits'], 'rebrickable' if whole else checker.KEEP))
        counted = short(result)
        report['sets'].append(dict(set_no=number, copy_id=copy_id, **counted, not_cleared=result['not_cleared']))
        for name in ('added', 'replaced', 'cleared'):
            report[name] += counted[name]
    if whole and translate is not None and flag_name:
        _label_without_lost_parts(db, section, translate, flag_name, new_copies, grouped, report)
    return report


def _check_input(section, ticked, picks):
    """The plan's sets by number, after the three checks of what the person sent (picks, ticks, unknown sets); single place, use it rather than writing a copy."""
    from .. import errors
    if not isinstance(picks, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in picks.items()):
        raise errors.ValidationFailed('Send the copy picks as {set number: copy id}')
    wanted = {s['set_no']: s for s in section['sets']}
    if ticked is not None:
        if not isinstance(ticked, list) or any(not isinstance(k, str) for k in ticked):
            raise errors.ValidationFailed('Send the ticked Lost Parts sets as a list of set numbers')
    unknown = (set(ticked or ()) | set(picks)) - set(wanted)
    if unknown:
        raise errors.ValidationFailed('Unknown Lost Parts sets: ' + ', '.join(sorted(unknown)[:5]))
    return wanted


def _copy_for(entry, number, live, new_copies, picks, report):
    """The copy id a set's marks go to, for the state new, pick or ready; None after noting the set in `report` as skipped or left out."""
    from .. import errors
    held = [c for c in live if c['id'] not in new_copies]
    ids = [c['id'] for c in held]
    if entry['state'] == 'new':
        made = [c['id'] for c in live if c['id'] in new_copies]
        if held or len(made) > 1:
            report['skipped'].append(dict(set_no=number, reason='The copies of this set changed since the plan was made'))
            return None
        if not made:
            report['skipped'].append(dict(set_no=number, reason='Its copy was not pulled this time, so its Lost Parts wait for the next sync'))
            return None
        return made[0]
    if entry['state'] == 'pick':
        copy_id = picks.get(number)
        if not copy_id:
            report['left_out'].append(dict(set_no=number, parts=entry['parts'], reason='Choose a copy'))
            return None
        if copy_id not in ids:
            raise errors.ValidationFailed('That is not a copy of set ' + number)
        return copy_id
    if ids != [entry['copy_id']]:
        report['skipped'].append(dict(set_no=number, reason='The copies of this set changed since the plan was made'))
        return None
    return entry['copy_id']


def _label_without_lost_parts(db, section, translate, flag_name, new_copies, grouped, report):
    """The pulled copy of each owned set that has no Lost Parts on Rebrickable counts as checked there (#489): the list was read whole and holds nothing against it.
    Only a set with exactly one live copy, tagged by the pull and with nothing checked or marked on it, so a copy the person made or checked is never relabelled."""
    numbers = [n for n in section.get('owned', ()) if n not in grouped]
    mapping = translate(db, set(numbers))
    items = sorted({mapping[n] for n in numbers if mapping.get(n)})
    copies = _copies(db, items)
    for number in numbers:
        item = mapping.get(number)
        live = copies.get(item, []) if item else []
        if len(live) != 1:
            continue
        copy_id = live[0]['id']
        row = db.execute("""SELECT c.completeness,c.completeness_source,c.checked_by,c.inventory_source,
                (SELECT 1 FROM main.copy_flag cf JOIN main.flag f ON f.id=cf.flag_id AND f.archived_at IS NULL
                  WHERE cf.copy_id=c.id AND f.kind='tag' AND lower(f.name)=lower(?)) AS pulled,
                (SELECT 1 FROM main.copy_flag cf JOIN main.flag f ON f.id=cf.flag_id AND f.archived_at IS NULL
                  WHERE cf.copy_id=c.id AND f.kind='status' AND f.name='Set is checked') AS flagged,
                (SELECT 1 FROM main.copy_part WHERE copy_id=c.id AND retired_at IS NULL AND (checked>0 OR missing>0 OR damaged>0)
                 UNION ALL SELECT 1 FROM main.copy_figure WHERE copy_id=c.id AND retired_at IS NULL AND missing>0 LIMIT 1) AS marked
                FROM main.copy c WHERE c.id=?""", (flag_name, copy_id)).fetchone()
        if (not row['pulled'] or row['flagged'] or row['marked'] or row['checked_by'] or row['inventory_source'] == 'none' or row['completeness'] == 'sealed' or row['completeness_source']):
            continue
        event = checker.mark_pulled(db, copy_id, [], 'rebrickable')
        if event is not None:
            report['events'].append(event)
            report['labelled'].append(dict(set_no=number, copy_id=copy_id))
