"""The first refusal of PATCH /settings (`admin.patch_settings`) and of `admin.save_settings`, key by key (P079, #1042): its class and message,
which of two faults wins, and that a refusal after an earlier valid key leaves nothing written."""
import copy

import pytest

from brickwork.core import admin, errors
from tests.api2 import v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

VALIDATION, UNSUPPORTED, CONFLICT = errors.ValidationFailed, errors.UnsupportedSetting, errors.Conflict
STATUS = {VALIDATION: 422, UNSUPPORTED: 422, CONFLICT: 409}
BAD_DAYS = {'source': 'bricklink', 'kind': 'prices', 'max_age_days': -1}
GROUPING = 'Choose grouped, bricklink or none for part_list_grouping'
LANGUAGE = 'Choose auto, en or de for language'
SHIPPING = 'Price must be a finite non-negative Decimal'
TOO_LARGE = 'Price is too large (below 10^16)'
FRESHNESS_SHAPE = 'freshness is a list of {source, kind, max_age_days}'
COMMON_MAX = 'candidate_sets_common_max is a whole number of 25 or more'
DISCOUNT = 'incomplete_discount_pct must be an integer from 0 to 95'
LOCKED = 'BrickLink region and currency are locked; set BW_PRICE_SETTINGS_LOCK=0 to unlock'
RULES = 'Choose add_only, per_part, per_set, everything for '

REFUSALS = [
    ({'bogus': 1}, UNSUPPORTED, 'Unsupported setting: bogus'),
    ({}, VALIDATION, 'Send at least one setting'),
    ({'part_list_grouping': None}, VALIDATION, GROUPING),
    ({'part_list_grouping': 'x'}, VALIDATION, GROUPING),
    ({'language': None}, VALIDATION, LANGUAGE),
    ({'language': 'x'}, VALIDATION, LANGUAGE),
    ({'rebrickable_lost_parts_rule': 'x'}, VALIDATION, RULES + 'rebrickable_lost_parts_rule'),
    ({'rebrickable_lost_parts_rule': None}, VALIDATION, RULES + 'rebrickable_lost_parts_rule'),
    ({'rebrickable_lost_parts_send': 'yes'}, VALIDATION, 'rebrickable_lost_parts_send is true or false'),
    ({'rebrickable_lost_parts_send': None}, VALIDATION, 'rebrickable_lost_parts_send is true or false'),
    ({'try_one_tonight': 'yes'}, VALIDATION, 'try_one_tonight is true or false'),
    ({'try_one_tonight': None}, VALIDATION, 'try_one_tonight is true or false'),
    ({'rebrickable_lost_parts_send_rule': 'x'}, VALIDATION, RULES + 'rebrickable_lost_parts_send_rule'),
    ({'part_group_overrides': 'x'}, VALIDATION, 'part_group_overrides is {category name: group name}'),
    ({'part_group_overrides': {'zzz': 'qqq'}}, VALIDATION, None),
    ({'repair': 'x'}, VALIDATION, 'repair takes shipping, fees, min_order and use_loose_stock'),
    ({'repair': {'colour': 'red'}}, VALIDATION, 'repair takes shipping, fees, min_order and use_loose_stock'),
    ({'repair': {'shipping': '-1'}}, VALIDATION, SHIPPING),
    ({'repair': {'fees': 'abc'}}, VALIDATION, SHIPPING),
    ({'repair': {'min_order': True}}, VALIDATION, SHIPPING),
    ({'repair': {'shipping': '1e1000000000'}}, VALIDATION, TOO_LARGE),
    ({'repair': {'fees': '1e16'}}, VALIDATION, TOO_LARGE),
    ({'repair': {'min_order': '10000000000000000'}}, VALIDATION, TOO_LARGE),
    ({'repair': {'fees': '9999999999999999.9999999999999'}}, VALIDATION, TOO_LARGE),     # rounds up to 10^16
    ({'repair': {'use_loose_stock': 'yes'}}, VALIDATION, 'repair_use_loose_stock must be true or false'),
    ({'incomplete_discount_pct': 120}, VALIDATION, DISCOUNT),
    ({'incomplete_discount_pct': 'ten'}, VALIDATION, DISCOUNT),
    ({'incomplete_discount_pct': 1.5}, VALIDATION, DISCOUNT),
    ({'bricklink_region': 'mars'}, VALIDATION, 'Invalid bricklink_region'),
    ({'bricklink_region': 'asia'}, CONFLICT, LOCKED),
    ({'bricklink_currency': 'eur'}, VALIDATION, 'Currency must be three uppercase ISO 4217 letters'),
    ({'bricklink_currency': 'USD'}, CONFLICT, LOCKED),
    ({'retail_country': 'FR'}, VALIDATION, 'Choose a supported retail country'),
    ({'freshness': 'x'}, VALIDATION, FRESHNESS_SHAPE),
    ({'freshness': [1]}, VALIDATION, FRESHNESS_SHAPE),
    ({'freshness': [{'bogus': 1}]}, VALIDATION, FRESHNESS_SHAPE),
    ({'freshness': [BAD_DAYS]}, VALIDATION, 'Freshness days must be a whole number of zero or more'),
    ({'freshness': [dict(BAD_DAYS, max_age_days='x')]}, VALIDATION, 'Freshness days must be a whole number of zero or more'),
    ({'freshness': [dict(BAD_DAYS, source='nowhere', max_age_days=1)]}, VALIDATION, 'Unknown freshness rule'),
    ({'source_priority': {'pictures': {'part': []}}}, VALIDATION, 'invalid source priority'),
    ({'source_priority': {'nowhere': {'part': ['bricklink']}}}, VALIDATION, 'source_priority names only the pipeline steps'),
    ({'source_priority': {'pictures': {'part': ['nosuchsource']}}}, VALIDATION, 'Unknown source nosuchsource'),
    ({'import_order': 'x'}, VALIDATION, 'import_order is {item kind: [steps]}'),
    ({'import_order': {}}, VALIDATION, 'import_order is {item kind: [steps]}'),
    ({'import_order': {'part': ['a']}}, VALIDATION, 'Each import order lists all six steps once'),
    ({'prefer_bricklink_inventory': 'yes'}, VALIDATION, 'prefer_bricklink_inventory is true or false'),
    ({'candidate_sets_common_max': 5}, VALIDATION, COMMON_MAX),
    ({'candidate_sets_common_max': 'x'}, VALIDATION, COMMON_MAX),
    ({'display_currency': 'not a code'}, VALIDATION, 'Enter a three-letter currency'),
    ({'labels_address': 5}, VALIDATION, 'Use an HTTP or HTTPS address without a path, password or query'),
    # two faults: the first of the function's own order wins
    ({'part_list_grouping': 'x', 'repair': 'x', 'retail_country': 'FR'}, VALIDATION, GROUPING),
    ({'rebrickable_lost_parts_rule': 'x', 'part_list_grouping': 'x'}, VALIDATION, GROUPING),
    ({'language': 'x', 'part_list_grouping': 'x'}, VALIDATION, GROUPING),
    ({'repair': 'x', 'part_group_overrides': 'x'}, VALIDATION, 'part_group_overrides is {category name: group name}'),
    ({'freshness': 'x', 'candidate_sets_common_max': 5}, VALIDATION, FRESHNESS_SHAPE),
    ({'prefer_bricklink_inventory': 'yes', 'candidate_sets_common_max': 5, 'import_order': 'x'}, VALIDATION, 'prefer_bricklink_inventory is true or false'),
    ({'candidate_sets_common_max': 5, 'import_order': 'x'}, VALIDATION, COMMON_MAX),
    # a refusal after a valid price key (written first) rolls the price back; a price refusal stops the later keys
    ({'incomplete_discount_pct': 25, 'freshness': 'x'}, VALIDATION, FRESHNESS_SHAPE),
    ({'incomplete_discount_pct': 25, 'retail_country': 'FR'}, VALIDATION, 'Choose a supported retail country'),
    ({'incomplete_discount_pct': 120, 'retail_country': 'US'}, VALIDATION, DISCOUNT),
    ({'bricklink_region': 'mars', 'incomplete_discount_pct': 120}, VALIDATION, 'Invalid bricklink_region'),
    ({'incomplete_discount_pct': 120, 'repair': {'shipping': '-1'}}, VALIDATION, DISCOUNT),
    ({'bricklink_region': 'asia', 'incomplete_discount_pct': 120}, VALIDATION, DISCOUNT),
]
IDS = [str(body) for body, _, _ in REFUSALS]


def stored(db):
    return [tuple(r) for r in db.execute('SELECT key,value FROM main.setting ORDER BY key')], [tuple(r) for r in db.execute(
        'SELECT source,kind,max_age_days FROM main.source_freshness ORDER BY source,kind')], db.execute('SELECT count(*) FROM main.event').fetchone()[0]


@pytest.fixture
def seeded(coll):
    admin.seed_freshness(coll.db)
    coll.db.commit()
    return coll.db


@pytest.mark.parametrize('body,kind,message', REFUSALS, ids=IDS)
def test_patch_settings_refuses_with_the_first_fault_and_writes_nothing(seeded, body, kind, message):
    before = stored(seeded)
    with pytest.raises(kind) as caught:
        admin.patch_settings(seeded, copy.deepcopy(body))
    assert message is None or str(caught.value) == message
    assert stored(seeded) == before


@pytest.mark.parametrize('body,kind', [(b, k) for b, k, _ in REFUSALS], ids=IDS)
def test_the_api_refuses_the_same_body_with_the_same_status(v2, seeded, body, kind):
    before = stored(seeded)
    response = write(v2, '/settings', 'patch', copy.deepcopy(body))
    assert response.status_code == STATUS[kind]
    assert stored(seeded) == before


def save(db, country='DE', priority=None, freshness=(), **kw):
    return admin.save_settings(db, country, admin.settings(db)['priority'] if priority is None else priority, list(freshness), **kw)


SAVE_REFUSALS = [
    (dict(official_download_limit_mb='0'), 'Choose an Official download limit from 1 to 5000 MB'),
    (dict(official_download_limit_mb='abc'), 'Choose an Official download limit from 1 to 5000 MB'),
    (dict(official_download_limit_mb='5001'), 'Choose an Official download limit from 1 to 5000 MB'),
    (dict(part_list_grouping='x'), GROUPING),
    (dict(language='x'), LANGUAGE),
    (dict(rebrickable_lost_parts_rule='x'), None),
    (dict(rebrickable_lost_parts_send_rule='x'), None),
    (dict(rebrickable_lost_parts_send='yes'), 'rebrickable_lost_parts_send is true or false'),
    (dict(try_one_tonight='yes'), 'try_one_tonight is true or false'),
    (dict(part_group_overrides={'zzz': 'qqq'}), None),
    (dict(country='FR'), 'Choose a supported retail country'),
    (dict(priority={'pictures': {'part': []}}), 'invalid source priority'),
    (dict(priority={'pictures': {'part': ['nosuchsource']}}), 'Unknown source nosuchsource'),
    (dict(freshness=[('bricklink', 'prices', -1)]), 'Freshness days must be zero or more'),
    (dict(freshness=[('nowhere', 'prices', 1)]), 'Unknown freshness rule'),
    # two faults: the first of the function's own order wins
    (dict(official_download_limit_mb='0', part_list_grouping='x', country='FR'), 'Choose an Official download limit from 1 to 5000 MB'),
    (dict(part_list_grouping='x', rebrickable_lost_parts_send='yes'), GROUPING),
    (dict(rebrickable_lost_parts_send='yes', country='FR'), 'rebrickable_lost_parts_send is true or false'),
    (dict(country='FR', priority={'pictures': {'part': []}}), 'Choose a supported retail country'),
    (dict(priority={'pictures': {'part': ['nosuchsource']}}, freshness=[('bricklink', 'prices', -1)]), 'Unknown source nosuchsource'),
    (dict(freshness=[('bricklink', 'prices', -1), ('nowhere', 'prices', 1)]), 'Freshness days must be zero or more'),
]


@pytest.mark.parametrize('kwargs,message', SAVE_REFUSALS, ids=[str(k) for k, _ in SAVE_REFUSALS])
def test_save_settings_refuses_with_the_first_fault_and_writes_nothing(seeded, kwargs, message):
    before = stored(seeded)
    with pytest.raises(ValueError) as caught:
        save(seeded, **kwargs)
    assert message is None or str(caught.value) == message
    assert stored(seeded) == before


@pytest.mark.parametrize('given,kept', [('9999999999999999', '9999999999999999'), ('1E+15', '1000000000000000'), ('0E+1000000000', '0'),
                                        ('1e-1000000000', '0'), ('0.30000000000000004', '0.300000000000'), ('3.0000000000000', '3.000000000000')])
def test_a_price_at_the_bound_or_with_many_decimals_is_accepted(seeded, given, kept):
    """#1224: only magnitude is refused; a zero is zero; more than 12 decimals are rounded off, not refused."""
    from brickwork.core import price_settings
    admin.patch_settings(seeded, {'repair': {'fees': given}})
    assert price_settings.read(seeded)['repair_fees'] == kept


@pytest.mark.parametrize('huge', ['1e1000000000', '1e16', 'x' * 100, '9' * 5000])
def test_a_stored_absurd_price_reads_as_unset_and_only_a_save_of_that_key_replaces_it(coll, huge):
    """#1224: a value stored before the bound reads as the default and is never built out; an unrelated save leaves it as it is."""
    from brickwork.core import price_settings
    coll.setting('repair_fees', huge)
    assert price_settings.read(coll.db)['repair_fees'] == price_settings.DEFAULTS['repair_fees']
    price_settings.save(coll.db, {'incomplete_discount_pct': 25})
    assert coll.db.execute("SELECT value FROM setting WHERE key='repair_fees'").fetchone()[0] == huge
    price_settings.save(coll.db, {'repair_fees': '1'})
    assert coll.db.execute("SELECT value FROM setting WHERE key='repair_fees'").fetchone()[0] == '1'
