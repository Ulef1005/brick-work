"""#690: Brickset's stored field choices and the flag-label cache, apart from the run wiring."""
import copy
import pytest

from brickwork.core.sources import base
from brickwork.core.transaction import transaction
from brickwork.core.sync import adapters, brickset_fields
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_page import BASE, CHOICES, choose, connected, db_of, remote, soup  # noqa: F401


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def _choices(**changes):
    base = dict(fields={key: key == 'notes' for key, _, _ in brickset_fields.FIELDS}, flags=[2], minifigs='both', differ='ask')
    base.update(changes)
    return base


def test_the_flag_labels_are_read_once_and_cached(client, remote, pair):
    csrf = connected(client, pair)
    remote.labels = [{'flagNo': 2, 'label': 'Gift'}]
    page = soup(client.get(BASE + '/choose'))
    assert 'Flag 2' in page.get_text(' ', strip=True) and 'Flag 2 ·' not in page.get_text(' ', strip=True)
    assert [m for m, _ in remote.calls if m == 'getUserFlagLabels'] == []
    response = choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], flag=[2])
    assert response.status_code == 302
    assert [m for m, _ in remote.calls if m == 'getUserFlagLabels'] == ['getUserFlagLabels']
    with db_of(pair) as db:
        assert brickset_fields.labels(db) == {2: 'Gift'}
    page = soup(client.get(BASE + '/choose'))
    assert 'Flag 2 · Gift' in page.get_text(' ', strip=True)
    assert [m for m, _ in remote.calls if m == 'getUserFlagLabels'] == ['getUserFlagLabels']


@pytest.mark.parametrize('failure', [base.SourceError('offline'), base.WaitingForBudget()])
def test_a_failed_label_read_leaves_the_flags_plain_and_caches_nothing(client, remote, pair, monkeypatch, failure):
    csrf = connected(client, pair)

    def fail(self):
        raise failure

    monkeypatch.setattr(adapters.BricksetUser, 'flag_labels', fail)
    response = choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], flag=[1])
    assert response.status_code == 302 and response.location.endswith(BASE)
    with db_of(pair) as db:
        assert brickset_fields.labels(db) is None
    page = soup(client.get(BASE + '/choose'))
    assert 'Flag 1' in page.get_text(' ', strip=True) and 'Flag 1 ·' not in page.get_text(' ', strip=True)


def test_a_save_with_no_ticks_stores_everything_off_and_an_empty_flag_list(client, remote, pair):
    csrf = connected(client, pair)
    choose(client, csrf, start='0', fields_posted='1')
    with db_of(pair) as db:
        saved = brickset_fields.choices(db)
    assert not any(saved['fields'].values()) and saved['flags'] == []
    page = soup(client.get(BASE + '/choose'))
    assert not page.select('input[name=field][checked]') and not page.select('input[name=flag][checked]')


def test_a_minifig_direction_is_saved_and_a_bad_choice_is_refused(client, remote, pair):
    csrf = connected(client, pair)
    choose(client, csrf, start='0', fields_posted='1', minifigs='to')
    assert soup(client.get(BASE + '/choose')).select_one('input[name=minifigs][checked]')['value'] == 'to'
    for key, value, message in (('minifigs', 'sideways', 'Choose a direction for minifigures'), ('differ', 'x', 'Choose what happens when both sides differ')):
        response = choose(client, csrf, start='0', fields_posted='1', **{key: value})
        assert response.location.endswith(BASE + '/choose')
        assert message in ' '.join(p.get_text() for p in soup(client.get(response.location)).select('.bk-banner'))
        with db_of(pair) as db:
            assert brickset_fields.choices(db)['minifigs'] == 'to'


def test_filtered_copies_the_input_and_drops_what_is_not_ticked():
    fields = {'1000-1': dict(notes='fair', flags=[1, 2, 9], rating=4, priority=5, counts=dict(new=1, used=2))}
    before = copy.deepcopy(fields)
    chosen = _choices(fields={key: key == 'notes' for key, _, _ in brickset_fields.FIELDS}, flags=[2])
    out = brickset_fields.filtered(fields, chosen, True)
    assert fields == before
    assert out['1000-1'] == dict(notes='fair', flags=[2], rating=None, priority=None, counts=None)
    chosen_counts = _choices(fields={key: key == 'counts' for key, _, _ in brickset_fields.FIELDS}, flags=[])
    assert brickset_fields.filtered(fields, chosen_counts, True)['1000-1']['counts'] == dict(new=1, used=2)


def test_the_wording_of_what_syncs():
    all_on = _choices(fields={key: True for key, _, _ in brickset_fields.FIELDS}, flags=[1])
    notes = _choices(fields={key: key == 'notes' for key, _, _ in brickset_fields.FIELDS}, flags=[])
    nothing = _choices(fields={key: False for key, _, _ in brickset_fields.FIELDS}, flags=[])
    assert brickset_fields.owned_linked(all_on, 'both') == 'Quantities. Pulled only: new and used counts, notes, rating and flags'
    assert brickset_fields.wanted_linked(all_on, 'Wanted', 'both') == 'The Wanted wishlist, with quantity and priority (pulled only)'
    assert brickset_fields.owned_linked(all_on, 'to') == 'Quantities'
    assert brickset_fields.wanted_linked(all_on, 'Wanted', 'to') == 'The Wanted wishlist, with quantity'
    assert brickset_fields.owned_linked(notes, 'into') == 'Pulled only: notes'
    assert brickset_fields.owned_linked(nothing, 'both') == 'Which sets only'
    assert brickset_fields.wanted_linked(nothing, 'Wanted', 'both') == 'The Wanted wishlist'


class _Labels:
    def __init__(self, result):
        self.result = result

    def flag_labels(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _labelled_run(db, monkeypatch, result, cached):
    values = _choices(fields={key: key == 'notes' for key, _, _ in brickset_fields.FIELDS}, flags=[2])
    with transaction(db):
        brickset_fields.save(db, values)
        if cached is not None:
            brickset_fields.store_labels(db, cached)
    monkeypatch.setattr(adapters, 'adapter', lambda db, source, http=None: _Labels(result))
    seen = []
    monkeypatch.setattr(sync_run.set_fields, 'plan', lambda db, remote, labels, **kw: seen.append(labels) or dict(rows=[]))
    return seen


@pytest.mark.parametrize('result, cached, stored, planned', [
    ({}, {2: 'Old'}, {}, {}),
    ({2: 'Gift'}, None, {2: 'Gift'}, {2: 'Gift'}),
    (base.SourceError('offline'), {2: 'Old'}, {2: 'Old'}, {2: 'Old'}),
    (base.WaitingForBudget(), None, None, {}),
])
def test_the_flag_label_read_in_a_plan_stores_and_plans_the_result(pair, monkeypatch, result, cached, stored, planned):
    fetched = (None, None, dict(fields={'1000-1': dict(notes='x', flags=[2])}))
    with db_of(pair) as db:
        seen = _labelled_run(db, monkeypatch, result, cached)
        sync_run._fields_plan(db, 'brickset', dict(owned='into', wishlist='off'), {}, fetched)
        assert brickset_fields.labels(db) == stored and seen == [planned]


@pytest.mark.parametrize('result, stored', [({}, {}), ({2: 'Gift'}, {2: 'Gift'}), (base.SourceError('offline'), None)])
def test_the_flag_label_read_once_stores_the_result_and_swallows_a_failure(pair, monkeypatch, result, stored):
    with db_of(pair) as db:
        _labelled_run(db, monkeypatch, result, None)
        assert sync_run.read_labels_once(db) is None
        assert brickset_fields.labels(db) == stored


def test_the_default_page_and_a_save_with_sets_dir(client, remote, pair):
    csrf = connected(client, pair)
    page = soup(client.get(BASE + '/choose'))
    assert {i['value'] for i in page.select('input[name=field][checked]')} == {'owned', 'wanted', 'qty_owned', 'qty_wanted'}
    assert len(page.select('input[name=flag][checked]')) == 0
    choose(client, csrf, start='0', sets_dir='into', fields_posted='1', field=['owned', 'notes'])
    with db_of(pair) as db:
        assert sync_run.directions(db, 'brickset') == dict(owned='into', wishlist='off', parts='off', lost='off')
        saved = brickset_fields.choices(db)
    assert saved['fields']['owned'] and saved['fields']['notes'] and not saved['fields']['wanted']
