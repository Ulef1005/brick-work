"""Pins the plain-words refusals, the merge-target search and the variant search of identity_admin before their helpers are shared (#975).
Invented data only."""
import pytest

from brickwork.core import identity_admin
from tests.app4 import RICH, app4, client, coll, make_pair, world  # noqa: F401  (the fixtures)


@pytest.fixture
def pair(tmp_path):
    extra = {'minifigs': [['fig-000005', 'Syn Reissue Figure', 1, '']], 'inventories': [*RICH['inventories'], [99001, 1, 'fig-000005']],
             'inventory_parts': [*RICH['inventory_parts'], [99001, '3023', 15, 1, 'False', '']]}
    return make_pair(tmp_path, rich=True, extra_dump=extra)


def test_the_refusal_explainers_pin_both_full_sentences_and_the_searches_pin_their_dicts(coll, world):
    db = coll.db
    for text, who in (('copy abc holds item 5 for both items · more', 'One of your copies holds item 5 for both items'),
                      ('loose figure abc holds item 5 for both items', 'One of your loose figures holds item 5 for both items'),
                      ('fetched part list abc holds item 5 for both items', 'A fetched part list holds item 5 for both items'),
                      ('fetched figure list abc holds item 5 for both items', 'A fetched figure list holds item 5 for both items')):
        assert identity_admin.explain_refusal(db, text, world.brick, world.figure) == who + '. Correct that line by hand first, then merge again.'
        assert identity_admin.explain_variant_refusal(db, text, world.brick, world.figure) == who + '. Correct that line by hand first, then change the variant.'
    assert identity_admin.explain_refusal(db, 'merged already', 987654321, world.figure) == 'item 987654321 is merged into another item already.'
    assert identity_admin.explain_refusal(db, 'merged already', world.brick, world.figure).endswith(' is merged into another item already.')
    assert identity_admin.explain_variant_refusal(db, 'is merged already', 987654321, world.figure) == 'item 987654321 is merged into another item already.'
    wide = coll.local('part', 'Wide Brick Frame', born_key='wf1')
    narrow = coll.local('part', 'Narrow Frame', born_key='nf1')
    coll.local('minifigure', 'Wide Brick Figure', born_key='wf2')
    assert identity_admin.survivors(db, world.brick, 'wide brick') == [
        dict(item_id=wide, how='search', name='Wide Brick Frame', number_text='wf1 (BrickLink)', image=None, kind='part', year=None)]
    assert identity_admin.survivors(db, world.brick, 'frame') == [
        dict(item_id=narrow, how='search', name='Narrow Frame', number_text='nf1 (BrickLink)', image=None, kind='part', year=None),
        dict(item_id=wide, how='search', name='Wide Brick Frame', number_text='wf1 (BrickLink)', image=None, kind='part', year=None)]
    assert identity_admin.survivors(db, world.brick, 'nothing-like-this') == []
    reissue = coll.item('minifigs', 'fig-000005')
    assert identity_admin.variants(db, world.figure, 'syn') == [
        dict(item_id=reissue, how='search', name='Syn Reissue Figure', number_text='fig-000005', image=None, kind='minifigure', year=None)]
    assert identity_admin.variants(db, world.figure, '') == []


def test_a_job_in_flight_is_named_and_the_user_is_told_to_wait_because_a_fetch_job_has_no_cancel(coll, world):
    db = coll.db
    text = 'job 7 (bricklink_subsets, running) is still in flight for item 5 · wait for it to finish, then try again'
    sentence = 'A job for one of these items is still running (job 7). Wait for it to finish, then {}.'
    assert identity_admin.explain_refusal(db, text, world.brick, world.figure) == sentence.format('merge')
    assert identity_admin.explain_variant_refusal(db, text, world.brick, world.figure) == sentence.format('change the variant')
    assert 'cancel' not in identity_admin._job_wait(text, 'unmerge') and identity_admin._job_wait(text, 'unmerge') == sentence.format('unmerge')
