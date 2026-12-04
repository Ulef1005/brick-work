"""P035 #1009: the whole item page dict of `collection.detail`, pinned before `detail` is split into section helpers (synthetic values).

The cases are the nine of `tests/test_bw_listspeed.py::cases` plus a wish, a copy with only a damaged line, one with only a missing
figure, one with only a missing spare and one a Rebrickable pull checked (#489). The golden file holds each result with every id and timestamp replaced by a name in order
of first appearance, as `test_sync_apply_pull_receipt_1052.py` does, and every bare date as 'DAY' (the set's quote is fresh, so the
complete and as-is values show). The matches of a set copy come in no fixed order (their source ids
are random), nor do the copies a part is found in (ties among copies of one set), so those lists are compared sorted by what they hold. `BW_WRITE_GOLDEN=1` writes the file anew (only on the
unchanged code)."""
import json
import os
from pathlib import Path
import re

import pytest

from brickwork.core import collection
from brickwork.core.sources.base import now
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)
from tests.test_bw_listspeed import cases, store  # noqa: F401 (fixtures)
from tests.test_sync_apply_pull_receipt_1052 import shape

GOLDEN = Path(__file__).with_name('golden_detail_1009') / 'detail.json'
DAY = re.compile(r'^\d{4}-\d\d-\d\d$')


@pytest.fixture
def more(store, coll):
    """The `store` fixture with a wish for 1000-1, used sold prices for it and its parts, and four copies of it: three with one kind of gap only, one checked by a pull."""
    ids = store['ids']
    ids['damaged'] = coll.add_copy('1000-1', completeness='incomplete', completeness_source='derived')
    coll.mark(ids['damaged'], '3023', '15', damaged=1)
    ids['figure'] = coll.add_copy('1000-1', completeness='incomplete', completeness_source='derived')
    coll.mark_figure(ids['figure'], 'fig-000004', missing=1)
    ids['spare'] = coll.add_copy('1000-1', completeness='complete', completeness_source='derived')
    assert coll.db.execute('UPDATE copy_part SET missing=1 WHERE copy_id=? AND is_spare=1 AND retired_at IS NULL', (ids['spare'],)).rowcount >= 1
    coll.db.commit()
    ids['pulled'] = coll.add_copy('1000-1', completeness='incomplete', completeness_source='derived', checked_by='rebrickable')   # #489: a pull checked it
    coll.mark(ids['pulled'], '3001', '4', missing=1)
    store['wish'] = coll.add_wish(coll.item('sets', '1000-1'), condition='used', max_price='20.00', currency='EUR')
    coll.setting('bricklink_region', 'eu')
    coll.setting('bricklink_currency', 'EUR')
    coll.price(coll.item('sets', '1000-1'), '30.00', region='eu', minimum='25.00', maximum='35.00', sold=4,
               observed=now().isoformat())                                                                      # a fresh quote: the as-is value shows the gap discount
    for item, colour, price in ((store['brick'], store['red'], '0.40'), (store['plate'], store['white'], '0.20'), (store['figure'], None, '2.00')):
        coll.price(item, price, colour=colour, region='eu', sold=5)                                                # and the copy parts out
    return store


def every_case(s, coll):
    set_a = coll.item('sets', '1000-1')
    return [*cases(s, coll), ('set', set_a, None, dict(wish_id=s['wish'])), ('set', set_a, None, dict(copy_id=s['ids']['damaged'])),
            ('set', set_a, None, dict(copy_id=s['ids']['figure'])), ('set', set_a, None, dict(copy_id=s['ids']['spare'])),
            ('set', set_a, None, dict(copy_id=s['ids']['pulled']))]


def match_order(match):
    return json.dumps([match.get(k) for k in ('key', 'target', 'target_id', 'have', 'suggested', 'completes', 'need', 'missing')], default=str)


def settled(result):
    """The result with its lists of matches in a fixed order."""
    result['matches'] = sorted(result.get('matches', []), key=match_order)
    result['matching_groups'] = [(name, sorted(rows, key=match_order)) for name, rows in result.get('matching_groups', [])]
    if isinstance(result.get('found_in'), dict) and 'results' in result['found_in']:
        result['found_in']['results'] = sorted(result['found_in']['results'],
                                               key=lambda r: json.dumps({k: v for k, v in r.items() if k != 'copy_id'}, default=str, sort_keys=True))
    return result


def test_the_item_page_dict_is_the_one_before_the_split(more, coll):
    names = {}
    seen = []
    for kind, item, colour, which in every_case(more, coll):
        result = collection.detail(coll.db, item, colour=colour, **which)
        plain = json.loads(json.dumps(settled(result), default=str, sort_keys=True))
        plain = json.loads(json.dumps(plain), object_hook=lambda d: {k: 'DAY' if isinstance(v, str) and DAY.match(v) else v for k, v in d.items()})
        seen.append(dict(case=[kind, sorted(which)], keys=list(result), detail=shape(plain, names)))   # `keys`: the order the page dict is built in
    if os.environ.get('BW_WRITE_GOLDEN') == '1':
        GOLDEN.write_text(json.dumps(seen, indent=1, sort_keys=True) + '\n')
    assert seen == json.loads(GOLDEN.read_text())
