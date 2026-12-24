"""#1859: 3D models for wished sets. A new wish of a set asks for its model once; an earlier wish waits for the two buttons.

The rule numbers in the docstrings are those of the issue's brief. Invented data only, no network: the adapter is never called."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import unescape
import json
import re
from types import SimpleNamespace
import uuid

from bs4 import BeautifulSoup
import pytest

from brickwork.core import add, collection, errors, model_fetch, models3d, omr_source, own_export, own_import, pipeline, sync, wishlists
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4 import jobs
from brickwork.web import catalogue_jobs
from tests.app4 import STAMP, Coll, app4, client, coll, csrf, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_bw_sync import rebrickable_ready, store  # noqa: F401
from tests.test_own_import_apply import _fresh_db

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
SETS_URL = 'https://library.ldraw.org/omr/sets'


@pytest.fixture(autouse=True)
def no_adapter(monkeypatch):
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    monkeypatch.setattr(omr_source, 'ADAPTER', None)


@pytest.fixture
def adapter(monkeypatch, no_adapter):
    """3D models set up. Queuing a lookup sends no request, so a bare object is enough."""
    monkeypatch.setattr(omr_source, 'ADAPTER', object())


@pytest.fixture(params=[True, False], ids=['set up', 'not set up'])
def ready(request, monkeypatch, no_adapter):
    """3D models set up, or not."""
    monkeypatch.setattr(omr_source, 'ADAPTER', object() if request.param else None)
    return request.param


@pytest.fixture
def db(coll):
    return coll.db


def lookups(db):
    """The sets with a queued model lookup that downloads, one entry per job."""
    rows = [(row['item_id'], json.loads(row['payload']))
            for row in db.execute("SELECT item_id, payload FROM main.job WHERE kind='item' AND item_id IS NOT NULL AND state='queued'")]
    return sorted(item for item, payload in rows if payload.get('steps') == ['omr'] and payload['download'] is True)


def none_row(db, item_id, fetched_at):
    """The answer "no model in the repository", given at `fetched_at`."""
    with transaction(db):
        models3d.put_lookup(db, item_id, {'models': [], 'omr_page': SETS_URL}, now=fetched_at)


def wish_through_add(db, number, batch):
    proposal = add.resolve(db, [{'kind': 'set', 'number': number, 'quantity': 1}], 'wishlist')
    edits = add.validate_edits(db, proposal['items'], [{}])
    return add.confirm(db, edits, batch=batch, via='app')


def set_wishes(db, item_id):
    return db.execute("SELECT count(*) FROM main.wish WHERE kind='set' AND item_id=? AND archived_at IS NULL", (item_id,)).fetchone()[0]


def second_wishlist(coll, name='Second list'):
    """Another wishlist: its own id and name, the other required columns as the default list has them."""
    required = [row[1] for row in coll.db.execute('PRAGMA main.table_info(wishlist)').fetchall() if row[3] and row[4] is None]
    columns = ['id', 'name', *(column for column in required if column not in ('id', 'name'))]
    default = coll.db.execute(f"SELECT {','.join(columns)} FROM main.wishlist WHERE id='default'").fetchone()
    identifier = uuid.uuid4().hex
    coll.sql(f"INSERT INTO main.wishlist({','.join(columns)}) VALUES({','.join('?' * len(columns))})", (identifier, name, *tuple(default)[2:]))
    return identifier


def force_column(coll, table, column, value, row_id):
    """Set one column of one row past the checks and triggers of its table: a bare state for the reader, without the writer that makes it."""
    db = coll.db
    triggers = [tuple(row) for row in db.execute("SELECT name, sql FROM main.sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchall()]
    db.execute('PRAGMA ignore_check_constraints=ON')
    try:
        for name, _ in triggers:
            db.execute(f'DROP TRIGGER main."{name}"')
        assert db.execute(f'UPDATE main.{table} SET {column}=? WHERE id=?', (value, row_id)).rowcount == 1
        for _, statement in triggers:
            db.execute(statement)
        db.commit()
    finally:
        db.execute('PRAGMA ignore_check_constraints=OFF')


def own_with_model(coll, number, tmp_path):
    """An owned set that has its model: it is not among the sets without one."""
    coll.add_copy(number)
    with transaction(coll.db):
        add_model(coll.db, coll.item('sets', number), state='ready', tmp_path=tmp_path)


def set_up(monkeypatch):
    """The set-up steps are over. Until then the Refresh block, with this card, waits for something owned (#460); a new wish loads by itself."""
    monkeypatch.setattr('brickwork.web.onboarding.skipped', lambda: ['catalogue', 'keys', 'collection', 'guide'])


def card(client):
    """The page text of Tools & Admin and the wished-only lines of its 3D models card."""
    response = client.get('/manage/tools')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    lines = [' '.join(line.get_text().split()) for line in soup.select('.bw-refresh-line[data-models-wished-only]')]
    return ' '.join(soup.get_text(' ').split()), lines


# ---------- rule 1: a new wish queues one lookup ----------

def test_add_of_a_set_new_to_the_collection_queues_one_lookup(coll, db, ready):
    """Rule 1a."""
    item = coll.item('sets', '1000-2')
    assert db.execute('SELECT count(*) FROM main.item WHERE id=?', (item,)).fetchone()[0] == 0
    wish_through_add(db, '1000-2', 'b-new')
    assert set_wishes(db, item) == 1
    assert lookups(db) == ([item] if ready else [])


def test_add_of_a_fetched_set_queues_one_lookup(coll, db, monkeypatch, ready):
    """Rule 1b."""
    monkeypatch.setattr(jobs, '_configured', lambda source: True)
    item = coll.project(coll.item('sets', '1000-2'))
    proposal = add.resolve(db, [{'kind': 'set', 'number': '9998-1', 'quantity': 1}], 'wishlist')
    edits = add.validate_edits(db, proposal['items'], [{'decision': 'fetch'}])
    [receipt] = add.confirm(db, edits, batch='b-fetch', via='app')
    assert lookups(db) == []
    with transaction(db):
        db.execute("UPDATE main.job SET state='done', item_id=? WHERE id=?", (item, receipt['fetch_job']))
    assert add.settle_fetches(db, via='app') == 1
    assert set_wishes(db, item) == 1
    assert lookups(db) == ([item] if ready else [])


def test_add_of_a_known_set_without_a_wish_or_a_copy_queues_one_lookup(coll, db, ready):
    """Rule 1c."""
    item = coll.project(coll.item('sets', '2070-1'))
    assert models3d.collection_sets(db, wished=True) == []
    wish_through_add(db, '2070-1', 'b-known')
    assert set_wishes(db, item) == 1
    assert lookups(db) == ([item] if ready else [])


def test_a_file_import_queues_one_lookup_for_its_new_wish(coll, world, tmp_path, ready):
    """Rule 1d."""
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        own_import.apply(db, own_import.plan(db, content)['id'])
        [wished] = models3d.wished_only(db, models3d.collection_sets(db, wished=True))
        assert set_wishes(db, wished) == 1
        assert lookups(db).count(wished) == (1 if ready else 0)


def test_a_pull_queues_one_lookup_for_each_set_it_brings_and_none_for_an_earlier_wish(store, ready):
    """Rules 1e and 2: every set the pull brings, as a copy or as a wish, has one lookup; a wish from before the pull has none."""
    c = Coll(store)
    earlier = c.local('set', 'Wished before the pull', born_key='wished-before-1')
    c.add_wish(earlier)
    before = set(models3d.collection_sets(store, wished=True))
    assert earlier in before
    remote = rebrickable_ready(store)
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote)['id'])
    brought = sorted(set(models3d.collection_sets(store, wished=True)) - before)
    assert brought
    assert lookups(store) == (brought if ready else [])
    assert earlier in models3d.unchecked_sets(store, wished=True)


def test_want_queues_one_lookup(coll, db, ready):
    """Rule 1f."""
    item = coll.project(coll.item('sets', '1000-2'))
    collection.want(db, item)
    assert set_wishes(db, item) == 1
    assert lookups(db) == ([item] if ready else [])


def test_want_gives_the_job_the_origin_of_the_request(coll, db, adapter, monkeypatch):
    monkeypatch.setattr(collection, 'origin', lambda: ('api', 'token-1'))
    item = coll.project(coll.item('sets', '1000-2'))
    collection.want(db, item)
    assert [tuple(r) for r in db.execute('SELECT via, actor FROM main.job WHERE item_id=?', (item,))] == [('api', 'token-1')]


# ---------- rule 2: an earlier wish is queued by the buttons only ----------

def test_find_and_download_queues_earlier_wishes(client, coll, adapter):
    """Rule 2: the button on Tools & Admin takes a wished set without an answer and one with a found model."""
    unanswered, found = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    coll.add_wish(unanswered)
    coll.add_wish(found)
    with transaction(coll.db):
        add_model(coll.db, found, state='found')
    assert lookups(coll.db) == []
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'})
    assert response.status_code in (302, 303)
    assert lookups(coll.db) == sorted([unanswered, found])


def test_download_of_a_batch_queues_an_earlier_wish(client, coll, adapter):
    """Rule 2: the download of a finished check takes the found model of a wished set."""
    item = coll.item('sets', '1000-1')
    coll.add_wish(item)
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job = pipeline.Pipeline(coll.db).queue_steps(item, ['omr'], via='app', batch=batch)
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job,))
        add_model(coll.db, item, state='found')
    response = client.post('/manage/jobs', data={'csrf_token': csrf(client), 'action': 'download_models', 'batch': batch})
    assert response.status_code in (302, 303)
    assert lookups(coll.db) == [item]


def test_set_up_queues_an_earlier_wish(coll, db, ready):
    """Rule 2: Set up 3D models."""
    item = coll.item('sets', '1000-1')
    coll.add_wish(item)
    batch, queued = model_fetch.queue_missing(db, via='app')
    assert batch.startswith('models-setup')
    assert len(queued) == (1 if ready else 0)
    assert lookups(db) == ([item] if ready else [])


def test_the_set_up_job_itself_queues_an_earlier_wish(coll, pair, adapter, monkeypatch):
    """Rule 2: the step the button's background job runs, not only the function below it."""
    item = coll.item('sets', '1000-1')
    coll.add_wish(item)
    monkeypatch.setattr(catalogue_jobs, 'connect', lambda *_: connect(pair))
    monkeypatch.setattr(catalogue_jobs, '_step', lambda *_: None)
    paths = SimpleNamespace(collection=None, catalogue=None)
    out = catalogue_jobs._setup3d(paths, {'plan': ['Queueing the 3D models']}, None)
    assert out['models']['queued'] == 1 and lookups(coll.db) == [item]


@pytest.mark.parametrize('copy', [True, False], ids=['copy', 'move'])
def test_a_copy_or_move_between_lists_queues_nothing(coll, db, adapter, copy):
    """Rule 2, negative: the wish is not new, though the set has no answer yet."""
    item = coll.item('sets', '1000-1')
    wish = coll.add_wish(item)
    target = second_wishlist(coll)
    wishlists.transfer(db, [wish], target, copy=copy)
    assert db.execute('SELECT count(*) FROM main.wish WHERE wishlist_id=? AND item_id=? AND archived_at IS NULL', (target, item)).fetchone()[0] == 1
    assert models3d.unchecked_sets(db, wished=True) == [item]
    assert lookups(db) == []


def test_wanting_a_wished_set_again_is_refused_and_queues_nothing(coll, db, monkeypatch):
    """Rule 2, negative: the first wish came before 3D models were set up; the second one is refused, as the set is on the wishlist."""
    item = coll.project(coll.item('sets', '1000-2'))
    collection.want(db, item)
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    with pytest.raises(errors.Conflict, match='Already on the wishlist'):
        collection.want(db, item)
    assert set_wishes(db, item) == 1
    assert models3d.unchecked_sets(db, wished=True) == [item]
    assert lookups(db) == []


def test_a_second_add_of_the_same_wish_queues_nothing(coll, db, monkeypatch):
    """Rule 2, negative: the first add came before 3D models were set up, the second one finds the wish there."""
    item = coll.item('sets', '1000-2')
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    wish_through_add(db, '1000-2', 'b-first')
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    with pytest.raises(ValueError, match='Already owned or wished'):
        wish_through_add(db, '1000-2', 'b-second')
    assert set_wishes(db, item) == 1
    assert models3d.unchecked_sets(db, wished=True) == [item]
    assert lookups(db) == []


# ---------- rule 3: the 28-day recheck ----------

def test_the_recheck_takes_a_wished_set_only_with_an_old_answer(coll, db, adapter):
    """Rules 2 and 3: an old `none` answer is asked again; a recent one and a set without an answer are not."""
    old, recent, unanswered = (coll.item('sets', number) for number in ('1000-1', '1000-2', '2070-1'))
    for item in (old, recent, unanswered):
        coll.add_wish(item)
    none_row(db, old, NOW - timedelta(days=29))
    none_row(db, recent, NOW - timedelta(days=27))
    assert len(models3d.queue_due(db, now=NOW)) == 1
    assert lookups(db) == [old]
    assert unanswered in models3d.unchecked_sets(db, now=NOW, wished=True)


# ---------- rule 4: the page of a wished set ----------

def test_a_wished_set_with_a_model_shows_can_i_build_it_and_its_3d_view(client, coll, tmp_path):
    """Rule 4."""
    item = coll.item('sets', '1000-1')
    coll.add_wish(item)
    with transaction(coll.db):
        add_model(coll.db, item, state='ready', tmp_path=tmp_path)
    assert models3d.wished_only(coll.db, [item]) == [item]
    response = client.get(f'/collection/item/{item}')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Can I build it?' in html
    link = re.search(rf'href="([^"]*/collection/item/{item}/3d[^"]*)"', html)
    assert link is not None
    assert client.get(unescape(link.group(1))).status_code == 200


# ---------- rules 5 and 6: which sets count ----------

def test_an_archived_wish_is_left_out(coll, db):
    """Rule 5."""
    live, archived = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    coll.add_wish(live)
    wish = coll.add_wish(archived)
    assert models3d.collection_sets(db, wished=True) == sorted([live, archived])
    coll.sql('UPDATE main.wish SET archived_at=? WHERE id=?', (STAMP, wish))
    assert models3d.collection_sets(db, wished=True) == [live]
    assert models3d.sets_without_model(db, wished=True) == [live]


def test_a_wish_on_an_archived_wishlist_is_left_out(coll, db):
    """Rule 5."""
    live, archived = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    coll.add_wish(live)
    wishlist = second_wishlist(coll)
    coll.add_wish(archived, wishlist=wishlist)
    assert models3d.collection_sets(db, wished=True) == sorted([live, archived])
    force_column(coll, 'wishlist', 'archived_at', STAMP, wishlist)
    assert models3d.collection_sets(db, wished=True) == [live]
    assert models3d.sets_without_model(db, wished=True) == [live]


def test_a_merged_set_is_left_out(coll, db):
    """Rule 5."""
    live = coll.item('sets', '1000-1')
    coll.add_wish(live)
    merged = coll.local('set', 'Merged set', born_key='merged-1')
    coll.add_wish(merged)
    assert models3d.collection_sets(db, wished=True) == sorted([live, merged])
    force_column(coll, 'item', 'merged_into', live, merged)
    assert models3d.collection_sets(db, wished=True) == [live]
    assert models3d.sets_without_model(db, wished=True) == [live]


def test_wished_parts_and_minifigures_are_left_out(coll, db):
    """Rule 5: the copy brings the part's colour into the collection, so that the part can be wished in it."""
    coll.add_copy('1000-1')
    owned, wished = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    coll.add_wish(wished)
    coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'))
    coll.add_wish(coll.item('minifigs', 'fig-000004'))
    kinds = sorted(row[0] for row in db.execute('SELECT kind FROM main.wish WHERE archived_at IS NULL'))
    assert kinds == ['minifigure', 'part', 'set']
    assert models3d.collection_sets(db, wished=True) == sorted([owned, wished])
    assert models3d.sets_without_model(db, wished=True) == sorted([owned, wished])


def test_owned_and_wished_counts_once_as_owned(coll, db):
    """Rule 6."""
    both, wished = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    coll.add_copy('1000-1')
    coll.add_wish(both)
    coll.add_wish(wished)
    assert models3d.collection_sets(db, wished=True) == sorted([both, wished])
    assert models3d.collection_sets(db) == [both]
    assert models3d.wished_only(db, [wished, both, wished]) == [wished]


# ---------- rules 7 and 8: the card ----------

def wish_checked_sets(coll, tmp_path):
    """Three wished sets, all checked: two have no model in the repository, one has its model. Returns the first two."""
    first, second, with_model = (coll.item('sets', number) for number in ('1000-1', '1000-2', '2070-1'))
    for item in (first, second, with_model):
        coll.add_wish(item)
    for item in (first, second):
        none_row(coll.db, item, datetime.now(timezone.utc) - timedelta(days=1))
    with transaction(coll.db):
        add_model(coll.db, with_model, state='ready', tmp_path=tmp_path)
    return sorted([first, second])


def test_checked_wished_sets_are_not_looked_up_but_still_count(coll, db, tmp_path):
    """Rule 7: the lists behind the card, in a collection with only wished sets."""
    without = wish_checked_sets(coll, tmp_path)
    assert models3d.collection_sets(db) == []
    assert models3d.unchecked_sets(db, wished=True) == []
    assert models3d.sets_without_model(db, wished=True) == without
    assert model_fetch.idle_reason(db) == 'checked'


def test_the_card_counts_wished_sets_that_are_all_checked(client, coll, adapter, tmp_path):
    """Rule 7: the only owned set has its model, so every set the card counts is wished."""
    wish_checked_sets(coll, tmp_path)
    coll.add_copy('2070-1')
    assert models3d.unchecked_sets(coll.db, wished=True) == []
    text, lines = card(client)
    assert '2 sets without a 3D model' in text
    assert 'No sets without a 3D model' not in text
    assert lines == ['All of them are only on your wishlist.']


def test_the_card_counts_wished_sets_in_a_collection_without_copies(client, coll, adapter, tmp_path, monkeypatch):
    """Rule 7: only wished sets, nothing owned."""
    wish_checked_sets(coll, tmp_path)
    set_up(monkeypatch)
    text, lines = card(client)
    assert '2 sets without a 3D model' in text
    assert 'No sets without a 3D model' not in text
    assert lines == ['All of them are only on your wishlist.']


def test_the_card_without_any_set_says_0_sets(client, coll, adapter, monkeypatch):
    """Rules 7 and 8: no set at all."""
    set_up(monkeypatch)
    text, lines = card(client)
    assert '0 sets without a 3D model' in text
    assert 'No sets without a 3D model' not in text
    assert lines == []


def test_the_card_says_0_sets_when_every_set_has_a_model(client, coll, adapter, tmp_path):
    """Rule 8: the count line for none."""
    own_with_model(coll, '2070-1', tmp_path)
    text, lines = card(client)
    assert '0 sets without a 3D model' in text
    assert 'No sets without a 3D model' not in text
    assert lines == []


@pytest.mark.parametrize(('owned', 'wished', 'count', 'line'), [
    ((), ('1000-1',), '1 set without a 3D model', ['It is only on your wishlist.']),
    ((), ('1000-1', '1000-2'), '2 sets without a 3D model', ['All of them are only on your wishlist.']),
    (('1000-1', '1000-2'), ('2070-1',), '3 sets without a 3D model', ['1 of them is only on your wishlist.']),
    (('1000-1',), ('1000-2', '2070-1'), '3 sets without a 3D model', ['2 of them are only on your wishlist.']),
    (('1000-1',), ('1000-1',), '1 set without a 3D model', []),
    (('1000-1', '1000-2'), (), '2 sets without a 3D model', []),
])
def test_the_card_words_with_real_sets(client, coll, adapter, tmp_path, owned, wished, count, line):
    """Rule 8: `owned` are the owned sets without a model; the last two cases have no set that is only wished, so no second line."""
    if not owned:
        own_with_model(coll, '2070-1', tmp_path)
    for number in owned:
        coll.add_copy(number)
    for number in wished:
        coll.add_wish(coll.item('sets', number))
    text, lines = card(client)
    assert count in text
    assert lines == line


@pytest.mark.parametrize(('missing', 'wished', 'count', 'line'), [
    (41, 6, '41 sets without a 3D model', ['6 of them are only on your wishlist.']),
    (41, 1, '41 sets without a 3D model', ['1 of them is only on your wishlist.']),
    (41, 41, '41 sets without a 3D model', ['All of them are only on your wishlist.']),
    (41, 0, '41 sets without a 3D model', []),
    (1, 1, '1 set without a 3D model', ['It is only on your wishlist.']),
    (0, 0, '0 sets without a 3D model', []),
])
def test_the_card_words_with_the_approved_numbers(client, coll, adapter, monkeypatch, missing, wished, count, line):
    """Rule 8: the numbers of the approved frame."""
    coll.add_copy('2070-1')
    monkeypatch.setattr(models3d, 'sets_without_model', lambda db, **__: list(range(1, missing + 1)))
    monkeypatch.setattr(models3d, 'wished_only', lambda db, item_ids: list(item_ids)[:wished])
    text, lines = card(client)
    assert count in text
    assert lines == line
