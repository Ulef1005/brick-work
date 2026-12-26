"""#1869: the app knows a custom set. Found by number, labelled with its own number, refused where a provider item is needed."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import add, admin, collection, errors, identity_admin, items, models3d
from brickwork.core.sync import lost_parts
from brickwork.core.custom_items import REFUSED, find
from brickwork.store4 import copies, merge as moves, pending, variant
from brickwork.store4.errors import Store4Error
from tests.api2 import call, row, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.api2 import BL_ENV, fake, wire  # noqa: F401
from tests.test_custom_items_store import TS, _add_copy, _add_custom, _add_item, _open_db, _table_rows
from tests.test_custom_items_store import COLOR, PART_A, PART_B, _add_line, _add_version

CUSTOM = 1900000001
OTHER = 1900000002
ARCHIVED = 1900000003
GUARDED = ('main.item', 'main.item_link', 'main.copy', 'main.event', 'main.custom_item', 'main.custom_item_line')


def _custom_set(db, item_id=CUSTOM, number='BW-7', **values):
    _add_item(db, item_id, 'set', name='Castle of my own')
    _add_custom(db, item_id, number, **values)
    db.commit()
    return item_id


def _field(value, name):
    """A field of a result, whether it is a mapping, a row or an object."""
    if isinstance(value, (dict, sqlite3.Row)):
        return value[name]
    return getattr(value, name)


def _hit_id(hit):
    if isinstance(hit, (dict, sqlite3.Row)):
        return hit['item_id'] if 'item_id' in hit.keys() else hit['id']
    return getattr(hit, 'item_id', None) or hit.id


def _mentions(result, value):
    """Whether value occurs anywhere in a search result, whatever its nesting."""
    if isinstance(result, (str, bytes)):
        return result == value
    if isinstance(result, sqlite3.Row):
        result = dict(result)
    if isinstance(result, dict):
        return any(_mentions(part, value) for part in result.values())
    if hasattr(result, '__iter__'):
        return any(_mentions(part, value) for part in result)
    if hasattr(result, '__dict__'):
        return _mentions(vars(result), value)
    return result == value


def _guarded_rows(db):
    return {table: _table_rows(db, table) for table in GUARDED}


def _statements(db, pairs):
    calls = []
    db.set_trace_callback(calls.append)
    try:
        items.labels(db, pairs)
    finally:
        db.set_trace_callback(None)
    return calls


def test_a_custom_set_is_found_by_its_number_in_any_letter_case(coll, world):
    _custom_set(coll.db)
    _add_copy(coll.db, 'custom-copy', CUSTOM)
    coll.db.commit()
    assert _mentions(add.search(coll.db, 'set', 'bw-7'), CUSTOM)
    assert _mentions(collection.search(coll.db, 'BW-7'), CUSTOM)
    hits = list(items.find(coll.db, 'set', 'BW-7', custom=True))
    assert [(_hit_id(h), _field(h, 'matched_by'), _field(h, 'number')) for h in hits] == [(CUSTOM, 'custom', 'BW-7')]
    assert [_hit_id(h) for h in items.find(coll.db, 'set', 'bw-7', custom=True)] == [CUSTOM]


def test_an_archived_custom_set_is_not_found_by_its_number(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db, ARCHIVED, 'BW-8', archived_at=TS)
        assert list(items.find(db, 'set', 'BW-8', custom=True)) == []


def test_the_api_by_number_lookup_answers_with_the_custom_set(v2, coll, world):
    _custom_set(coll.db)
    found = call(v2, '/sets/by-number/bw-7')
    assert found.status_code == 200 and found.json['data']['id'] == CUSTOM


def test_a_catalogue_set_comes_before_a_custom_set_with_the_same_number(coll, world, pair):
    number = row(pair, 'SELECT born_key FROM catalogue.item WHERE id=?', (world.duplo,))['born_key']
    _custom_set(coll.db, number=number)
    found = [_hit_id(h) for h in items.find(coll.db, 'set', number, custom=True)]
    assert world.duplo in found and CUSTOM in found
    assert found.index(world.duplo) < found.index(CUSTOM)


def test_the_api_by_number_answer_is_the_catalogue_set(v2, coll, world, pair):
    number = row(pair, 'SELECT born_key FROM catalogue.item WHERE id=?', (world.duplo,))['born_key']
    _custom_set(coll.db, number=number)
    found = call(v2, f'/sets/by-number/{number}')
    assert found.status_code == 200 and found.json['data']['id'] == world.duplo


def test_the_label_of_a_custom_set_is_its_own_number(coll, world):
    _custom_set(coll.db)
    one = items.label(coll.db, CUSTOM)
    assert items.labels(coll.db, {(CUSTOM, None)})[CUSTOM, None] == one
    assert (_field(one, 'number'), _field(one, 'source'), _field(one, 'text')) == ('BW-7', 'custom', 'BW-7')
    assert _field(one, 'bricklink') is None
    assert _field(one, 'unidentified') is False
    assert _field(one, 'at_provider') is False


def test_a_custom_set_has_no_external_links(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db, number='1234-1')
        shown = {'item_type': 'S', 'number': '1234-1', 'number_source': 'custom', 'item_id': CUSTOM}
        assert collection.external_links(db, shown) == []


def test_a_link_for_a_custom_set_is_refused(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        before = _guarded_rows(db)
        with pytest.raises(errors.Conflict) as exc:
            identity_admin.add_link(db, CUSTOM, '3001')
        assert str(exc.value) == REFUSED['link']
        assert _guarded_rows(db) == before


def test_the_blockers_name_why_a_custom_set_has_no_merge_or_variant(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        before = _guarded_rows(db)
        assert identity_admin.merge_blocker(db, CUSTOM) == REFUSED['merge']
        assert identity_admin.variant_blocker(db, CUSTOM) == REFUSED['variant']
        assert _guarded_rows(db) == before


def test_the_store_refuses_to_merge_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        _add_item(db, OTHER, 'set')
        db.commit()
        before = _guarded_rows(db)
        for loser, survivor in ((CUSTOM, OTHER), (OTHER, CUSTOM)):
            with pytest.raises(moves.MergeRefused) as exc:
                with moves.transaction(db, 'merge'):
                    moves.merge_in(db, loser, survivor, via='cli')
            assert str(exc.value) == REFUSED['merge']
        assert _guarded_rows(db) == before


def test_the_store_refuses_a_variant_change_of_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        _add_item(db, OTHER, 'set')
        db.commit()
        before = _guarded_rows(db)
        with pytest.raises(moves.MergeRefused) as exc:
            with moves.transaction(db, 'variant'):
                variant.change_variant_in(db, CUSTOM, OTHER, via='cli')
        assert str(exc.value) == REFUSED['variant']
        assert _guarded_rows(db) == before


def test_the_api_refuses_a_link_for_a_custom_set(v2, coll, world, pair):
    _custom_set(coll.db)
    refused = write(v2, f'/items/{CUSTOM}/links', 'put', {'provider': 'bricklink', 'type': 'S', 'no': '1234-1'})
    assert refused.status_code == 409 and refused.json['detail'] == REFUSED['link']
    assert row(pair, 'SELECT COUNT(*) AS n FROM main.item_link WHERE item_id=?', (CUSTOM,))['n'] == 0


def test_an_archived_custom_set_is_still_refused_for_a_merge(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db, archived_at=TS)
        assert list(items.find(db, 'set', 'BW-7', custom=True)) == []
        assert identity_admin.merge_blocker(db, CUSTOM) == REFUSED['merge']


def test_labels_of_catalogue_items_do_not_read_the_custom_table(coll, world):
    calls = _statements(coll.db, {(world.brick, None), (world.duplo, None)})
    assert calls and not [s for s in calls if 'custom_item' in s]


def test_labels_with_a_custom_set_run_one_statement_more(coll, world):
    _custom_set(coll.db)
    pairs = {(world.brick, None), (world.duplo, None)}
    _custom_set(coll.db, OTHER, 'BW-9')
    without = len(_statements(coll.db, pairs))
    assert len(_statements(coll.db, pairs | {(CUSTOM, None)})) == without + 1
    assert len(_statements(coll.db, pairs | {(CUSTOM, None), (OTHER, None)})) == without + 1          # batched, not one per set


def _part_in_a_custom_list(db):
    """A custom set whose parts list names PART_A."""
    _add_item(db, PART_A, 'part')
    _custom_set(db)
    _add_line(db, _add_version(db, CUSTOM), item_id=PART_A, color_id=COLOR, state='matched')
    db.commit()


def _bricklink_entry_with(node, number):
    """Whether a `bricklink` member, or an entry of provider `bricklink`, anywhere in the body holds the number."""
    if isinstance(node, dict):
        if node.get('provider') == 'bricklink' and _mentions(node, number):
            return True
        if _mentions(node.get('bricklink'), number):
            return True
        return any(_bricklink_entry_with(part, number) for part in node.values())
    if isinstance(node, list):
        return any(_bricklink_entry_with(part, number) for part in node)
    return False


def test_a_custom_set_is_not_given_a_parts_list_choice(coll, world, wire, monkeypatch):
    for name in BL_ENV:
        monkeypatch.setenv(name, fake())
    _custom_set(coll.db)
    with moves.transaction(coll.db, 'setting'):
        copies.set_prefer_bricklink_in(coll.db, True, via='cli')
    assert copies.part_list_choices(coll.db, world.duplo)['bricklink'] is not None      # the key counts as set
    assert copies.part_list_choices(coll.db, CUSTOM) == {
        'set_item_id': CUSTOM, 'rebrickable': [], 'rebrickable_api': None, 'bricklink': None, 'preselected': None,
        'needs_choice': False}
    with moves.transaction(coll.db, 'adding'):
        add._add_copy(coll.db, {'item_id': CUSTOM, 'part_list_choice': None, 'note': None, 'condition': None, 'completeness': None}, 'cli', None)
    assert [r[0] for r in coll.db.execute('SELECT inventory_source FROM main.copy WHERE item_id=?', (CUSTOM,))] == ['none']
    assert coll.db.execute("SELECT COUNT(*) FROM main.job WHERE kind='bricklink_subsets'").fetchone()[0] == 0


def test_a_part_list_choice_is_refused_for_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        _add_copy(db, 'custom-copy', CUSTOM)
        db.commit()
        before = _guarded_rows(db)
        for choice in ({'source': 'rebrickable'}, {'source': 'bricklink'}, {'source': 'rebrickable_api'}):
            with pytest.raises(Store4Error) as exc:
                copies.build_target(db, CUSTOM, choice)
            assert str(exc.value) == REFUSED['choice']
            with pytest.raises(Store4Error) as exc:
                with moves.transaction(db, 'switching'):
                    copies.switch_part_list_in(db, 'custom-copy', choice, via='cli')
            assert str(exc.value) == REFUSED['choice']
        with pytest.raises(copies.BadPreference) as exc:
            with moves.transaction(db, 'preference'):
                copies.set_part_list_preference_in(db, CUSTOM, {'source': 'rebrickable'}, via='cli')
        assert str(exc.value) == REFUSED['choice']
        assert _guarded_rows(db) == before
        assert _table_rows(db, 'main.set_preference') == []


def test_a_bricklink_list_request_is_refused_for_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        _add_copy(db, 'custom-copy', CUSTOM)
        db.commit()
        before = _guarded_rows(db)
        with pytest.raises(Store4Error) as exc:
            with moves.transaction(db, 'requesting'):
                pending.request_bricklink_in(db, 'custom-copy', via='cli')
        assert str(exc.value) == REFUSED['choice']
        assert _guarded_rows(db) == before
        assert _table_rows(db, 'main.job') == []


def test_a_custom_set_cannot_change_kind(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        before = _guarded_rows(db)
        item = dict(db.execute('SELECT id, kind, merged_into FROM main.item WHERE id=?', (CUSTOM,)).fetchone())
        with pytest.raises(moves.MergeRefused) as exc:
            moves._refuse_kind_move(db, item, 'part')
        assert str(exc.value) == REFUSED['kind']
        assert _guarded_rows(db) == before


def test_a_part_in_a_custom_parts_list_stays_a_part(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _part_in_a_custom_list(db)
        before = _guarded_rows(db)
        item = dict(db.execute('SELECT id, kind, merged_into FROM main.item WHERE id=?', (PART_A,)).fetchone())
        with pytest.raises(moves.MergeRefused) as exc:
            moves._refuse_kind_move(db, item, 'gear')
        assert str(exc.value) == REFUSED['line_kind']
        assert _guarded_rows(db) == before
        with pytest.raises(moves.MergeRefused) as more:
            moves._refuse_kind_move(db, item, 'minifigure')
        assert str(more.value) != REFUSED['line_kind']


def test_the_merge_preview_names_custom_parts_lists(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, PART_B, 'part')
        _part_in_a_custom_list(db)
        before = _guarded_rows(db)
        preview = identity_admin.merge_preview(db, PART_A, PART_B)
        assert ('lines of custom parts lists', 1) in preview['rows']
        assert _guarded_rows(db) == before


def test_labels_of_a_custom_set_never_show_its_internal_id(coll, world):
    _custom_set(coll.db)
    for shown in (items.label(coll.db, CUSTOM), items.labels(coll.db, {(CUSTOM, None)})[CUSTOM, None]):
        text = _field(shown, 'text')
        assert text == 'BW-7' and str(CUSTOM) not in text


def test_the_api_item_body_of_a_custom_set_has_its_number(v2, coll, world):
    _custom_set(coll.db)
    found = call(v2, f'/items/{CUSTOM}')
    assert found.status_code == 200
    body = found.json['data']
    assert body['custom']['number'] == 'BW-7'
    assert isinstance(body['custom']['own_design'], bool)
    assert not _bricklink_entry_with(body, 'BW-7')


def test_a_custom_set_has_no_lines_to_compare_a_model_with(coll, world):
    _custom_set(coll.db)
    assert models3d.inventory_lines(coll.db, CUSTOM) == {'lines': {}, 'spares': {}, 'figures': {}, 'figure_parts': {}, 'key': None}
    assert lost_parts.preview_new(coll.db, CUSTOM, [], {}) is None


def test_a_custom_set_offers_no_box_or_instructions(coll, world):
    _custom_set(coll.db)
    for kind in ('box', 'instructions'):
        found = add.search(coll.db, kind, 'BW-7')
        assert not [i for i in found['items'] if i.get('from_set') == CUSTOM or i.get('number') == 'BW-7'], kind
    assert [i['item_id'] for i in add.search(coll.db, 'set', 'BW-7')['items']] == [CUSTOM]


def test_the_screens_show_the_number_and_never_the_internal_id(coll, world):
    _custom_set(coll.db)
    _add_copy(coll.db, 'custom-copy', CUSTOM)
    coll.db.execute("""INSERT INTO main.instruction_file(item_id, path, label, added_at) VALUES(?, 'data/instructions/x.pdf', 'Book', ?)""", (CUSTOM, TS))
    coll.db.commit()
    shown = collection.detail(coll.db, CUSTOM)
    assert (shown['number'], shown['number_source'], shown['item_no'], shown['unresolved']) == ('BW-7', 'custom', 'BW-7', False)
    assert not shown.get('external_links')
    assert [f['set_no'] for f in admin.instruction_overview(coll.db)['files'] if f['item_id'] == CUSTOM] == ['BW-7']
    assert CUSTOM not in [e['item_id'] for e in identity_admin.unresolved(coll.db)]


@pytest.mark.parametrize('typed', ['  bw-7 ', '\u3000BW-7\u202f', '\ufeffBW-7'])
def test_spaces_around_a_typed_number_do_not_matter(coll, world, typed):
    _custom_set(coll.db)
    assert find(coll.db, typed) == [CUSTOM]


def test_a_sent_choice_in_add_is_refused_for_a_custom_set(coll, world):
    _custom_set(coll.db)
    row = dict(item_id=CUSTOM, kind='set', number='BW-7', quantity=1, where='owned', color_id=None, condition='used', completeness='', decision=None,
               note=None, part_list=None, part_list_choice='bricklink')
    with pytest.raises(ValueError) as exc:
        add._edited_row(coll.db, row, {})
    assert str(exc.value) == REFUSED['choice']


def test_a_providers_number_never_lands_on_a_custom_set_by_itself(coll, world):
    """A row from an order or a wanted list names a number at BrickLink: the custom set with it is not taken for it."""
    _custom_set(coll.db, number='99871-1')
    assert items.find(coll.db, 'set', '99871-1') == []
    assert add._pick(coll.db, 'set', '99871-1') is None
    proposal = add.resolve(coll.db, [dict(kind='set', number='99871-1', quantity=1)], 'owned')
    assert proposal['items'] == []
    assert [u['reason'] for u in proposal['unresolved']] == ['99871-1 is the number of a custom set of yours · search for it to add a copy']


def test_no_box_is_made_from_a_custom_set(coll, world):
    _custom_set(coll.db)
    with pytest.raises(ValueError, match='Choose a set from the catalogue'):
        with moves.transaction(coll.db, 'box'):
            add._box_item(coll.db, 'box', CUSTOM, 'cli', None)
    base = {'import_notes': []}
    with pytest.raises(ValueError, match='Choose a set from the catalogue'):
        add._box_row(coll.db, dict(kind='box', from_set=CUSTOM), base, [0])
    assert not {'box', 'instructions'} & set(add.other_kinds(coll.db, 'part', 'BW-7'))
    assert 'set' in add.other_kinds(coll.db, 'part', 'BW-7')


def test_every_way_to_take_a_waiting_link_is_refused(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _custom_set(db)
        link = db.execute("""INSERT INTO main.item_link(item_id, provider, provider_kind, provider_key, status, method, origin, preferred, decided_at, decided_by)
                             VALUES(?, 'bricklink', 'S', '1234-1', 'to_check', 'set_number', 'user', 0, ?, 'user')""", (CUSTOM, TS)).lastrowid
        db.commit()
        before = _guarded_rows(db)
        for take in (identity_admin.confirm_link, identity_admin.choose_link):
            with pytest.raises(errors.Conflict) as exc:
                take(db, link)
            assert str(exc.value) == REFUSED['link']
        assert _guarded_rows(db) == before


@pytest.mark.parametrize('source', ['bricklink', 'rebrickable'])
def test_the_api_refuses_another_parts_list(v2, coll, world, source):
    _custom_set(coll.db)
    _add_copy(coll.db, 'custom-copy', CUSTOM)
    coll.db.commit()
    refused = write(v2, '/copies/custom-copy/inventory', 'post', {'source': source})
    assert refused.status_code == 409 and refused.json['detail'] == REFUSED['choice']


def test_an_order_line_number_never_names_a_custom_set(coll, world):
    from brickwork.api2.writes import item_of
    _custom_set(coll.db, number='99871-1')
    key = {'kind': 'set', 'key': '99871-1'}
    assert item_of(coll.db, key) == CUSTOM
    with pytest.raises(errors.Unidentified):
        item_of(coll.db, key, custom=False)


def test_a_custom_set_is_not_offered_as_a_merge_target(coll, world):
    _custom_set(coll.db)
    _add_item(coll.db, OTHER, 'set', name='A castle to merge')
    coll.db.commit()
    for text in ('BW-7', 'Castle'):
        assert CUSTOM not in [s['item_id'] for s in identity_admin.survivors(coll.db, OTHER, text)]
