"""P100 #1053: what save_choices keeps of the stored links and names, and what _save_sets_choices saves for Brickset and Brick Owl, kept as it is."""
import json

import pytest

from brickwork.core import sync
from brickwork.core.sync import lost_parts, lost_parts_send, run as sync_run
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.test_sync_brickowl_run import db, remote  # noqa: F401


def _rebrickable_form(db, **more):
    return dict(dict(owned_dir='both', wishlist_dir='both', parts_dir='into', lost_dir='off', lost_rule=lost_parts.rule(db),
                     send_rule=lost_parts_send.send_rule(db), wish_list='default', owned=[1], wishlist=2, send_to=1, part_lists=[8],
                     keep_list_names=False, names={'set:9': 'New set', 'part:8': 'New part', 'plain': 'Plain'}), **more)


def _saved_names(db):
    return json.loads(sync_run._setting_row(db, sync_run.DIRECTIONS_KEY))['names']


@pytest.mark.parametrize('keep_set, keep_part', [(False, False), (True, False), (False, True), (True, True)])
def test_save_choices_keeps_the_stored_set_and_part_links_and_their_names(db, keep_set, keep_part):
    first = _rebrickable_form(db, owned=[5], wishlist=7, send_to=5, part_lists=[3])
    first['names'] = {'set:1': 'Old set', 'part:2': 'Old part', 'plain': 'Old plain'}
    sync_run.save_choices(db, first)
    form = _rebrickable_form(db, keep_set_links=keep_set, keep_part_links=keep_part)
    sync_run.save_choices(db, form)
    link = sync_run.link_value(db)
    assert (link['owned'], link['wishlist'], link['send_to']) == (([5], 7, 5) if keep_set else ([1], 2, 1))
    assert link['part_lists'] == ([3] if keep_part else [8])
    expected = {'plain': 'Plain'}
    expected.update({'set:1': 'Old set'} if keep_set else {'set:9': 'New set'})
    expected.update({'part:2': 'Old part'} if keep_part else {'part:8': 'New part'})
    assert _saved_names(db) == expected
    assert form['names'] == expected
    assert (form['owned'], form['wishlist'], form['send_to'], form['part_lists']) == (link['owned'], link['wishlist'], link['send_to'], link['part_lists'])


def test_save_choices_refuses_in_order_and_saves_nothing(db, monkeypatch):
    from brickwork.core import errors
    form = _rebrickable_form(db)
    with pytest.raises(errors.ValidationFailed, match='Choose a direction for owned'):
        sync_run.save_choices(db, dict(form, owned_dir='x'))
    with pytest.raises(errors.ValidationFailed):
        sync_run.save_choices(db, dict(form, lost_rule='nonsense'))
    with pytest.raises(errors.ValidationFailed, match='Choose a direction for owned'):
        sync_run.save_choices(db, dict(form, owned_dir='x', lost_rule='nonsense'))
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', True)
    with pytest.raises(errors.ValidationFailed) as locked:
        sync_run.save_choices(db, dict(form, lost_dir='to', owned_dir='x'))
    assert str(locked.value) == lost_parts_send.LOCKED_MESSAGE
    monkeypatch.undo()
    with pytest.raises(KeyError):
        sync_run.save_choices(db, {k: v for k, v in form.items() if k != 'lost_rule'})
    with pytest.raises(KeyError):
        sync_run.save_choices(db, {k: v for k, v in form.items() if k != 'send_rule'})
    assert sync_run._setting_row(db, sync_run.DIRECTIONS_KEY) is None


def _brickset_fields(owned, wanted):
    return [key for key, on in (('owned', owned), ('wanted', wanted)) if on]


def _stored(db, owned, wishlist):
    sync_run._put_setting(db, sync_run.DIRECTIONS_KEYS['brickset'], json.dumps(dict(owned=owned, wishlist=wishlist)))


@pytest.mark.parametrize('owned_on', [True, False])
@pytest.mark.parametrize('wanted_on', [True, False])
@pytest.mark.parametrize('posted, was', [(None, ''), ('both', 'both'), ('into', 'both'), ('to', ''), ('into', ''), (None, 'to'), ('off', 'to'), ('off', 'off')])
@pytest.mark.parametrize('stored', [('both', 'both'), ('to', 'off'), ('off', 'into'), ('off', 'off'), ('to', 'both'), ('both', 'into')])
def test_brickset_directions_follow_the_ticked_fields_and_the_posted_direction(db, owned_on, wanted_on, posted, was, stored):
    _stored(db, *stored)
    form = dict(fields=_brickset_fields(owned_on, wanted_on), sets_dir_was=was)
    if posted is not None:
        form['sets_dir'] = posted
    changed = posted is not None and posted != was
    expected = {}
    for kind, on, old in (('owned', owned_on, stored[0]), ('wishlist', wanted_on, stored[1])):
        if not on:
            expected[kind] = 'off'
        elif changed:
            expected[kind] = posted
        elif old != 'off':
            expected[kind] = old
        else:
            expected[kind] = posted if posted not in (None, 'off') else was if was not in ('', 'off') else 'both'
    assert sync_run.save_choices(db, form, 'brickset') == dict(expected, parts='off', lost='off')
    assert json.loads(sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickset'])) == expected


def test_brickset_refuses_a_bad_sets_direction_and_keeps_the_stored_one_without_dir_fields(db):
    from brickwork.core import errors
    _stored(db, 'to', 'into')
    with pytest.raises(errors.ValidationFailed, match='Choose a direction for sets'):
        sync_run.save_choices(db, dict(fields=['owned'], sets_dir='sideways'), 'brickset')
    sync_run.save_choices(db, dict(wish_list='default'), 'brickset')
    assert json.loads(sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickset'])) == dict(owned='to', wishlist='into')
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wish_list='default'), 'brickset')
    assert json.loads(sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickset'])) == dict(owned='off', wishlist='both')
    with pytest.raises(errors.ValidationFailed, match='Choose a direction for wishlist'):
        sync_run.save_choices(db, dict(owned_dir='both'), 'brickset')


def test_brickset_refuses_a_forged_sets_dir_was_and_stores_nothing(db):      # #1233
    from brickwork.core import errors
    _stored(db, 'off', 'off')
    before = sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickset'])
    with pytest.raises(errors.ValidationFailed, match='Choose a direction for sets'):
        sync_run.save_choices(db, dict(fields=['owned', 'wanted'], sets_dir_was='bogus'), 'brickset')
    assert sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickset']) == before


def test_brickset_reads_the_stored_directions_inside_the_transaction(db, monkeypatch):      # #1233
    _stored(db, 'to', 'into')
    db.commit()      # no open transaction of the test's own: only the save's transaction can make `in_transaction` true
    seen = []
    real = sync_run.directions
    monkeypatch.setattr(sync_run, 'directions', lambda conn, source=sync_run.SOURCE: (seen.append(conn.in_transaction), real(conn, source))[1])
    sync_run.save_choices(db, dict(fields=['owned', 'wanted'], sets_dir_was=''), 'brickset')
    first = seen[0]      # the read that decides what is stored; the last one is the reply, read after the commit
    db.commit()
    seen.clear()
    sync_run.save_choices(db, dict(wish_list='default'), 'brickset')
    assert first and seen[0]


def test_brickowl_options_reach_the_link(db):
    pairs = [dict(wish_list='default', wishlist_id='11')]
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wishlists=pairs, unmatched='skip', loose=True), 'brickowl')
    link = sync_run.link_value(db, 'brickowl')
    assert (link['unmatched'], link['loose']) == ('skip', True)
    assert sync.pairs(link) == pairs
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wish_list='default', wishlist_id=''), 'brickowl')
    assert sync.pairs(sync_run.link_value(db, 'brickowl')) == []
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wish_list='default', wishlist_id='12', currency='EUR', loose=False), 'brickowl')
    link = sync_run.link_value(db, 'brickowl')
    assert (link['currency'], link['loose']) == ('EUR', False)
    assert sync.pairs(link) == [dict(wish_list='default', wishlist_id='12')]
    sync_run.save_choices(db, dict(owned_dir='both', wishlist_dir='off'), 'brickowl')
    assert sync.pairs(sync_run.link_value(db, 'brickowl')) == [dict(wish_list='default', wishlist_id='12')]
    assert json.loads(sync_run._setting_row(db, sync_run.DIRECTIONS_KEYS['brickowl'])) == dict(owned='both', wishlist='off')
