"""Issue #1743: `catalogue rebuild` must keep the id of every item and colour of the download, referenced or not, and must give no
number the old file used to something else. Invented dumps only, no network."""
import logging
from types import SimpleNamespace

import pytest

from brickwork.store4.builder import _numbered
from brickwork.store4.errors import CatalogueMismatch
from brickwork.store4.seeds import LOCAL_BASE, Seeds
from tests.app4 import app4, client  # noqa: F401  (fixtures)
from tests.test_rebuild_keeps_retired_1745 import (NOT_KEPT, all_retired, assert_sound, edit, extended, ids, not_kept_lines, own, q,
                                                   spoil, without, world)  # noqa: F401
from tests.test_store4_builder import merge_away


def more(tables_, n):
    """`tables_` with one more set and part, both sorting first."""
    return {**tables_, 'sets': [(f'100{n}-1', 'A new set', '2026', '186', '1', '')] + tables_['sets'],
            'parts': [(f'000{n}', 'A new part', '5', 'Plastic')] + tables_['parts']}


def lower_marks(world):
    """After an import the collection's high-water marks equal the file's and would protect every number by themselves. Lower them to
    the highest id the collection itself holds, so that only the moved-aside file can stop a number being given again."""
    for table, what in (('item', 'item'), ('color', 'color')):
        edit(world.col, f"UPDATE meta SET value=(SELECT CAST(COALESCE(max(id), 0) AS TEXT) FROM {table} WHERE origin='catalogue') "
                        f"WHERE key='catalogue_{what}_high_water'")


def kept_messages(caplog, level=logging.WARNING):
    return [r.getMessage() for r in caplog.records if r.levelno >= level and 'could not be kept' in r.getMessage()]


def test_unreferenced_items_and_colours_keep_their_ids(world, capsys):
    own(world)
    # the collection holds every colour of the dump: one more, in the file only
    edit(world.cat, "INSERT INTO color SELECT max(id)+1, 'Unowned', '123456', 0, 'rebrickable', '500', 1, NULL FROM color",
         "UPDATE meta SET value=(SELECT CAST(max(id) AS TEXT) FROM color) WHERE key='color_high_water'")
    items, colours = ids(world.cat), ids(world.cat, 'color')
    t = more(without(extended(), '7200-1'), 0)
    t['colors'] = t['colors'] + [('500', 'Unowned', '123456', 'False'), ('1', 'Blue', '0000FF', 'False')]
    world.make_download('2026-10-24', **t)
    world.run(capsys, 'rebuild')
    now, now_colours = ids(world.cat), ids(world.cat, 'color')
    assert '7200-1' not in now
    assert {k: now[k] for k in items if k != '7200-1'} == {k: v for k, v in items.items() if k != '7200-1'}
    assert {k: now_colours[k] for k in colours} == colours
    assert min(now['0000'], now['1000-1']) > max(items.values()) and now_colours['1'] > max(colours.values())
    assert_sound(world)


def test_the_number_of_a_gone_item_is_given_to_nothing(world, capsys, caplog):
    caplog.set_level(logging.INFO, logger='brickwork.store4.kept')
    world.make_download('2026-10-23', **extended())
    world.run(capsys, 'import')
    before = ids(world.cat)
    gone = before.pop('7200-1')
    t = without(extended(), '7200-1')
    for day, tables_ in (('2026-10-24', more(t, 1)), ('2026-10-25', more(more(t, 1), 2))):
        lower_marks(world)
        world.make_download(day, **tables_)
        caplog.clear()
        world.run(capsys, 'rebuild')
        # a build that fell back to the retry must not pass; its line is at INFO because the collection is empty
        assert kept_messages(caplog, logging.INFO) == []
        assert gone not in ids(world.cat).values()
        assert {k: ids(world.cat)[k] for k in before} == before
    used = max(gone, *ids(world.cat).values())
    lower_marks(world)
    world.make_download('2026-10-26', **more(more(extended(), 1), 2))
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert kept_messages(caplog, logging.INFO) == []
    after = ids(world.cat)
    assert after['7200-1'] > used
    assert {k: after[k] for k in before} == before


def test_a_collection_without_items_keeps_the_ids_and_logs_no_warning(world, capsys, caplog):
    world.make_download('2026-10-23', **extended())
    world.run(capsys, 'import')
    assert q(world.col, 'SELECT id FROM item') == []
    before = ids(world.cat)
    world.make_download('2026-10-24', **more(extended(), 0))
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert {k: ids(world.cat)[k] for k in before} == before
    assert kept_messages(caplog) == []
    spoil(world, 'junk', None)
    caplog.clear()
    caplog.set_level(logging.INFO, logger='brickwork.store4.kept')
    world.run(capsys, 'rebuild')
    assert kept_messages(caplog) == []
    assert kept_messages(caplog, logging.INFO) == [NOT_KEPT + 'it cannot be read']


@pytest.mark.parametrize('case', ['digest', 'conflict'])
def test_lists_that_do_not_fit_still_give_no_old_number_away(world, capsys, caplog, case):
    item_id = own(world, '7200-1')                            # owns low item ids only
    old = {r['id']: r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM item')}
    spoil(world, case, item_id)
    lower_marks(world)
    world.make_download('2026-10-24', **all_retired())
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert not_kept_lines(caplog) == [NOT_KEPT + 'its data do not fit']
    assert all(old.get(r['id'], r['born_key']) == r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM item'))


def test_an_unreadable_file_does_not_stop_the_rebuild(world, capsys, caplog):
    """A guard that holds without the change too."""
    item_id = own(world)
    spoil(world, 'junk', item_id)
    world.make_download('2026-10-24', **all_retired())
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert not_kept_lines(caplog) == [NOT_KEPT + 'it cannot be read']
    assert ids(world.cat)['7100-1'] == item_id


def test_a_damaged_mark_does_not_discard_the_other_marks(world, capsys, caplog):
    own(world, '7200-1')                                      # owns low item ids only
    old = {r['id']: r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM item')}
    gone = ids(world.cat)['fig-000009']
    edit(world.cat, "UPDATE meta SET value='junk' WHERE key='color_high_water'")
    lower_marks(world)
    [mark] = q(world.col, "SELECT value FROM meta WHERE key='catalogue_item_high_water'")
    assert int(mark['value']) < gone == max(old)
    world.make_download('2026-10-24', **more(without(extended(), 'fig-000009'), 0))
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert not_kept_lines(caplog) == [NOT_KEPT + 'its data do not fit']
    assert gone not in ids(world.cat).values()
    assert all(old.get(r['id'], r['born_key']) == r['born_key'] for r in q(world.cat, 'SELECT id, born_key FROM item'))


def test_the_collection_wins_over_the_file(world, capsys, caplog):
    own(world)
    before = ids(world.cat)
    edit(world.cat, "UPDATE item SET id=900 WHERE born_key='3023'", f"UPDATE item SET id={before['3023']} WHERE born_key='3626'")
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert kept_messages(caplog) == []                        # a build that fell back to the retry must not pass
    after = ids(world.cat)
    assert after['3023'] == before['3023'] and after['3626'] > 900
    assert after['3001'] == before['3001']
    assert after['6081-1'] == before['6081-1']                # nobody references it: only the file can say its number


def test_seeds_give_no_file_id_the_collection_uses_or_merged_away():
    items = {('sets', '3-1'): 5, ('sets', '4-1'): 6, ('sets', '5-1'): 7, ('sets', '6-1'): LOCAL_BASE}
    old = SimpleNamespace(meta={}, items={}, colors={}, item_id=items.get, color_id={'4': 3, '5': 8}.get)
    rows = [dict(id=i, born_namespace='sets', born_key=k, origin='catalogue', merged_into=m)
            for i, k, m in ((5, '1-1', None), (6, '2-1', 5))]
    coll = SimpleNamespace(items=rows, colors=[dict(id=3, born_key='0', origin='catalogue')],
                           meta={'catalogue_item_high_water': '9', 'catalogue_color_high_water': '9'})
    seeds = Seeds(old, coll)
    seeds.start_above((20, 30))
    assert [seeds.file_item_id(k) for k in items] == [None, None, 7, None]
    assert (seeds.file_color_id('4'), seeds.file_color_id('5')) == (None, 8)
    assert (seeds.item_hw, seeds.color_hw) == (20, 30)


def test_a_returning_merged_key_keeps_its_number(world, capsys, caplog):
    world.make_download('2026-10-23', **extended())
    world.run(capsys, 'import')
    world.project('3999', '3023')
    merged = ids(world.cat)['3999']
    merge_away(world.col, world.cat, '3999', into='3023')
    world.run(capsys, 'import')
    returned = ids(world.cat)['3999']
    assert returned != merged
    caplog.clear()
    world.run(capsys, 'rebuild')
    assert ids(world.cat)['3999'] == returned
    assert not_kept_lines(caplog) == []


@pytest.fixture
def pair(world):
    """What `app4` runs on: this module's collection."""
    return world.col


def test_saved_item_links_after_a_rebuild(world, capsys, request):
    """The 404 for the gone item is a guard that holds without the change too."""
    own(world)
    before = ids(world.cat)
    world.make_download('2026-10-24', **more(without(extended(), '7200-1'), 0))
    world.run(capsys, 'rebuild')
    browser = request.getfixturevalue('client')               # the app is made once the database pair is there
    assert browser.get(f"/collection/item/{before['7200-1']}").status_code == 404
    page = browser.get(f"/collection/item/{before['5003-1']}")  # a set nobody references
    assert page.status_code == 200 and 'Plain Zero' in page.get_data(as_text=True)


def test_a_build_gives_out_no_number_of_the_collections_own_range():
    assert _numbered(None, LOCAL_BASE - 2) == (LOCAL_BASE - 1, LOCAL_BASE - 1, 1)
    assert _numbered(7, LOCAL_BASE) == (7, LOCAL_BASE, 0)
    for last in (LOCAL_BASE - 1, LOCAL_BASE):
        with pytest.raises(CatalogueMismatch, match='damaged'):
            _numbered(None, last)
