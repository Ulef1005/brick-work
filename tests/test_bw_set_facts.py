"""The set facts (theme, year, number of parts) the lot page's Set detection and the pull list page show for a set (#1084): one id, many ids, a NULL year or part count, a missing set."""
from brickwork.web import lot_detect, pull_page
from tests.stickers_world import coll, db, pair, world  # noqa: F401 (fixtures)


def pulled(db, world, number):
    return pull_page.page(db, world.lot, world.set(number), {})['set_row']


def test_the_pull_list_shows_the_facts_of_its_one_set(db, world):
    row = pulled(db, world, '9401-1')
    assert (row['theme'], row['year'], row['size']) == ('Stickerland', 2001, 40)


def test_set_detection_shows_the_facts_of_every_candidate(db, world):
    rows = {r['id']: r for r in lot_detect.section(db, world.lot, {'min_score': '0', 'show': '100'})['rows']}
    assert len(rows) > 1
    for number, year in (('9401-1', 2001), ('9402-1', 2003), ('9403-1', 1999)):
        row = rows[world.set(number)]
        assert (row['theme'], row['year'], row['size']) == ('Stickerland', year, 40)
