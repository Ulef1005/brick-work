"""The confirmed link status set is read the same way everywhere in core (P010): to_check never counts, manual always does. Invented data only."""
import pytest

from brickwork.core import collection, errors, identity_admin, items
from brickwork.core.sources import rebrickable
from brickwork.core.sources.rebrickable import Rebrickable
from brickwork.store4 import identity
from tests.app4 import coll, pair, world  # noqa: F401  (the fixtures)

STATUSES = ('manual', 'matched', 'inferred', 'to_check')
CONFIRMED_ONLY = ('manual', 'matched', 'inferred')


def test_every_confirmed_status_set_is_the_identity_one():
    assert identity_admin.CONFIRMED == identity_admin.CONFIRMED_STATUS == rebrickable.CONFIRMED == items.CONFIRMED == identity.CONFIRMED
    assert identity.CONFIRMED == CONFIRMED_ONLY


def test_external_links_catalogue_ids_and_search_read_only_confirmed_links(coll, world):
    for n, status in enumerate(STATUSES):
        item = coll.local('set', f'Set {status}', born_key=f'91{n}-1')
        coll.link(item, f'bs{n}-1', kind='S', provider='brickset', status=status)
        part = coll.local('part', f'Part {status}', born_key=f'q{n}')
        coll.link(part, f'zq{status}', kind='P', status=status)
        coll.add_stock('part', part, colour=world.red, quantity=1, condition='used')
        shown = [url for label, url in collection.external_links(coll.db, dict(item_type='S', item_id=item)) if label == 'Brickset']
        assert bool(shown) == (status in CONFIRMED_ONLY), status
        found = [r['item_id'] for r in collection.search(coll.db, f'zq{status}')['results']]
        assert (part in found) == (status in CONFIRMED_ONLY), status
        fig = coll.local('minifigure', f'Fig {status}', born_key=f'fig-{n}')
        coll.link(fig, f'bsf{n}', kind='M', provider='brickset', status=status)
        row = dict(item_id=fig, number=f'fig-{n}', number_source='bricklink', used_in=[], instances=[])
        collection.figure_detail(coll.db, row)
        ids = row['catalogue_ids']
        assert (ids['Brickset'] == f'bsf{n}') == (status in CONFIRMED_ONLY), status


def test_add_link_refuses_a_number_held_in_a_confirmed_status_only(coll):
    for n, status in enumerate(STATUSES):
        holder = coll.local('part', f'Holder {status}', born_key=f'h{n}')
        coll.link(holder, f'7{n}00', kind='P', status=status)
        seeker = coll.local('part', f'Seeker {status}')
        if status in CONFIRMED_ONLY:
            with pytest.raises(errors.Conflict):
                identity_admin.add_link(coll.db, seeker, f'7{n}00')
        else:
            identity_admin.add_link(coll.db, seeker, f'7{n}00')


def test_record_match_treats_a_confirmed_bricklink_link_as_placed(coll):
    record = dict(part_num='x', external_ids={'BrickLink': ['a', 'b']})
    for n, status in enumerate(STATUSES):
        item = coll.local('part', f'Placed {status}', born_key=f'p{n}')
        coll.link(item, f'p{n}', kind='P', status=status)
        got = Rebrickable(coll.db, http=None).record_match(item, record)
        assert got == ('kept' if status in CONFIRMED_ONLY else 'unmatched'), status
