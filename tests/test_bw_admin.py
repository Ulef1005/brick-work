"""Tools & Admin on the 4.0 store (M.8i part 1, issue #110): the routes and their data, values with Undo, settings with Undo, the stale-price
refresh, the instruction files and the Identify history. Invented data only, no network.

The identity admin that used to share this file (Unresolved items, resolving a link, merging) is in `tests/test_bw_admin_identity.py`."""
from contextlib import closing
import io
import json
import re
import sqlite3

from bs4 import BeautifulSoup
import pytest

from brickwork.core import admin, ledger, undo
from brickwork.core.connect import connect
from brickwork.web import admin_ops
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401  (the fixtures)
from tests.web_fixtures import signed_in_now

PAGES = ['tools', 'catalogues', 'jobs', 'refresh', 'unresolved', 'statistics', 'values', 'database', 'settings', 'appearance', 'history', 'instructions', 'about']


def token(client):
    return csrf(client)


def post(client, page, **data):
    return client.post('/manage/' + page, data={'csrf_token': token(client), **data}, follow_redirects=True)


def seed(coll):
    """The freshness rules a fresh collection gets from `brickwork setup`."""
    admin.seed_freshness(coll.db)


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_API_KEY', 'private-fixture-key')


@pytest.mark.parametrize('page', PAGES)
def test_routes_in_shell_no_keys(client, world, keyed, page):
    result = client.get('/manage/' + page)
    assert result.status_code == 200
    html = result.get_data(as_text=True)
    assert 'data-web-ui="toni"' in html and 'Tools &amp; Admin' in html
    assert 'private-fixture-key' not in html
    assert result.headers['Cache-Control'] == 'no-store'


def test_value_audit_and_rollback(coll):
    db = coll.db
    admin.value_write(db, 'tags', 'add', name='Display')
    row = admin.value_rows(db, 'tags')[0]
    assert row['name'] == 'Display' and row['count'] == 0 and row['references'][0][0] == 'copy_flag'
    assert tuple(db.execute('SELECT via,entity_kind,field FROM event ORDER BY id DESC').fetchone()) == ('app', 'collection', 'save')
    db.execute("CREATE TRIGGER reject_event BEFORE INSERT ON event BEGIN SELECT RAISE(ABORT,'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        admin.value_write(db, 'tags', 'rename', identifier=row['id'], name='Changed')
    assert admin.value_rows(db, 'tags')[0]['name'] == 'Display'


def test_value_changes_undo_and_system_values_stay(coll, world):
    db = coll.db
    event = admin.value_write(db, 'owners', 'add', name='Robin')
    owner = admin.value_rows(db, 'owners')[0]
    assert owner['name'] == 'Robin'
    rename = admin.value_write(db, 'owners', 'rename', identifier=owner['id'], name='Alex')
    assert admin.value_rows(db, 'owners')[0]['name'] == 'Alex'
    assert undo.undo_event(db, rename)['already_undone'] is False
    assert admin.value_rows(db, 'owners')[0]['name'] == 'Robin'
    with pytest.raises(ValueError, match='Confirm'):
        admin.value_write(db, 'owners', 'delete', identifier=owner['id'])
    gone = admin.value_write(db, 'owners', 'delete', identifier=owner['id'], confirmed=True)
    assert admin.value_rows(db, 'owners') == []
    undo.undo_event(db, gone)
    assert [r['name'] for r in admin.value_rows(db, 'owners')] == ['Robin']
    undo.undo_event(db, event)                                                        # the creation is archived, never deleted
    assert admin.value_rows(db, 'owners') == [] and db.execute("SELECT count(*) FROM flag WHERE name='Robin'").fetchone()[0] == 1
    # A flag is counted by the copies, loose stock and wishes that carry it.
    tag = next(r for r in admin.value_rows(db, 'tags') if r['name'] == 'collection')
    assert tag['count'] == 1
    db.execute("UPDATE flag SET system=1 WHERE name='collection'")
    with pytest.raises(ValueError, match='Brick Work uses this value itself'):
        admin.value_write(db, 'tags', 'rename', identifier=tag['id'], name='x')
    with pytest.raises(ValueError, match='no longer available'):
        admin.value_write(db, 'tags', 'rename', identifier=owner['id'], name='x')      # wrong group: an owner is no tag


def test_places_are_values_too(coll, world):
    db = coll.db
    place = next(r for r in admin.value_rows(db, 'purchase-places') if r['name'] == 'Shop')
    assert place['count'] == 1                                                         # copy A
    admin.value_write(db, 'purchase-places', 'add', name='Flea market')
    assert [r['name'] for r in admin.value_rows(db, 'purchase-places')] == ['Flea market', 'Shop']


def test_settings_save_is_one_event_and_undo_puts_back_what_was_there(coll):
    db = coll.db
    seed(coll)
    before = [tuple(r) for r in db.execute('SELECT * FROM setting ORDER BY key')], [tuple(r) for r in db.execute('SELECT * FROM source_freshness ORDER BY source,kind')]
    config = admin.settings(db)
    assert config['retail_country'] == 'DE' and config['priority']['pictures']['part'] == ['rebrickable_dump', 'bricklink', 'rebrickable_api']
    assert admin.save_settings(db, 'DE', config['priority'], [('bricklink', 'prices', '30')]) is None      # nothing differs: nothing written
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='settings'").fetchone()[0] == 0
    priority = {**config['priority'], 'pictures': {'part': ['bricklink'], '*': ['bricklink', 'rebrickable_dump']}}
    event = admin.save_settings(db, 'US', priority, [('bricklink', 'prices', '5'), ('bricklink', 'pictures', '')])
    assert tuple(db.execute("SELECT via,entity_kind,field FROM event WHERE id=?", (event,)).fetchone()) == ('app', 'settings', 'save')
    saved = admin.settings(db)
    assert saved['retail_country'] == 'US' and saved['priority']['pictures']['part'] == ['bricklink']
    assert {(r['source'], r['kind']): r['max_age_days'] for r in saved['freshness']}[('bricklink', 'prices')] == 5
    result = undo.undo_event(db, event)
    assert result['already_undone'] is False
    after = [tuple(r) for r in db.execute('SELECT * FROM setting ORDER BY key')], [tuple(r) for r in db.execute('SELECT * FROM source_freshness ORDER BY source,kind')]
    assert after == before                                                              # a setting never stored comes back absent
    assert undo.undo_event(db, event)['already_undone'] is True


def test_a_picture_order_the_migration_left_as_3_3_wrote_it_is_shown_as_the_jobs_read_it(coll):
    db = coll.db
    seed(coll)
    coll.setting('source_priority', json.dumps({'pictures': {'*': ['bricklink', 'rebrickable'], 'part': ['rebrickable', 'bricklink']}}))
    config = admin.settings(db)
    assert config['priority']['pictures'] == {'*': ['bricklink', 'rebrickable_dump', 'rebrickable_api'], 'part': ['rebrickable_dump', 'rebrickable_api', 'bricklink']}
    assert config['priority']['metadata'] == {'set': ['brickset']}              # the steps the stored value does not name keep the defaults
    from brickwork.core import pictures
    assert pictures.order(db, 'part') == ['rebrickable_dump', 'rebrickable_api', 'bricklink']
    assert admin.save_settings(db, 'DE', config['priority'], []) is None         # saving what the page shows changes nothing stored
    assert json.loads(db.execute("SELECT value FROM setting WHERE key='source_priority'").fetchone()[0])['pictures']['part'] == ['rebrickable', 'bricklink']


def test_settings_undo_is_refused_after_a_later_change(coll):
    db = coll.db
    seed(coll)
    config = admin.settings(db)
    first = admin.save_settings(db, 'US', config['priority'], [])
    admin.save_settings(db, 'UK', config['priority'], [])
    with pytest.raises(ValueError, match='undo the later save first'):
        undo.undo_event(db, first)
    assert admin.settings(db)['retail_country'] == 'UK'


def test_settings_reject_what_does_not_fit_and_write_nothing(coll):
    db = coll.db
    seed(coll)
    config = admin.settings(db)
    with pytest.raises(ValueError):
        admin.save_settings(db, 'US', config['priority'], [('bricklink', 'prices', '-1')])
    assert admin.settings(db)['retail_country'] == 'DE'
    with pytest.raises(ValueError, match='supported retail country'):
        admin.save_settings(db, 'XX', config['priority'], [])
    with pytest.raises(ValueError, match='Unknown freshness rule'):
        admin.save_settings(db, 'US', config['priority'], [('bricklink', 'nonsense', '3')])
    with pytest.raises(ValueError, match='Unknown source'):
        admin.save_settings(db, 'US', {'pictures': {'*': ['nowhere']}}, [])
    with pytest.raises(ValueError):
        admin.save_settings(db, 'US', {'pictures': {'planet': ['bricklink']}}, [])
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='settings'").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM setting WHERE key IN ('retail_country','source_priority')").fetchone()[0] == 0


def test_a_fresh_setup_seeds_the_freshness_rules_once(tmp_path, monkeypatch):
    from tests.app4 import make_pair
    path = make_pair(tmp_path)
    monkeypatch.setenv('BW_DB_PATH', str(path))
    assert admin_ops.setup()['setup'] == 'ok'
    with closing(connect(path)) as db:
        rules = {(r['source'], r['kind']): r['max_age_days'] for r in db.execute('SELECT * FROM source_freshness')}
        assert len(rules) == 15 and rules[('bricklink', 'prices')] == 30 and rules[('brickset', 'metadata')] == 365 and rules[('rebrickable', 'pictures')] is None
        db.execute("UPDATE source_freshness SET max_age_days=7 WHERE source='bricklink' AND kind='prices'")
        db.commit()
    admin_ops.setup()                                                                   # a second setup keeps the user's rules
    with closing(connect(path)) as db:
        assert db.execute("SELECT max_age_days FROM source_freshness WHERE source='bricklink' AND kind='prices'").fetchone()[0] == 7


def test_a_fresh_setup_creates_the_system_flags_and_the_setup_event_once(tmp_path, monkeypatch):
    # User journey § 1: the three statuses the app reads exist from the start, as system flags, so Box and Instructions can be marked.
    from tests.app4 import make_pair
    path = make_pair(tmp_path)
    monkeypatch.setenv('BW_DB_PATH', str(path))
    admin_ops.setup()
    admin_ops.setup()
    with closing(connect(path)) as db:
        flags = sorted(tuple(r) for r in db.execute("SELECT name, kind, system FROM flag WHERE archived_at IS NULL"))
        events = [tuple(r) for r in db.execute("SELECT entity_kind, field, via FROM event WHERE entity_kind='database'")]
    assert flags == [('Box present', 'status', 1), ('Instructions present', 'status', 1), ('Set is checked', 'status', 1)]
    assert events == [('database', 'setup', 'cli')]


def test_queue_refresh_queues_each_item_once(coll, world):
    db = coll.db
    stale = admin.stale_prices(db)
    wanted = {r['item_id'] for r in stale}
    queued = admin.queue_refresh(db, stale)
    assert len(queued) == len(wanted) and len(wanted) > 1
    job = admin.jobs(db)[0]
    assert job['steps'][0]['name'] == 'market_price' and job['steps'][0]['state'] == 'queued' and job['heading']
    assert db.execute("SELECT via FROM event WHERE field='queued' ORDER BY id DESC").fetchone()[0] == 'app'
    assert admin.queue_refresh(db, admin.stale_prices(db)) == []                       # every item has a live job now
    assert admin.count_jobs(db) == len(queued) == len(admin.jobs(db))


def test_write_routes_and_export(client, coll, world):
    assert post(client, 'values', group='owners', action='add', name='Robin').status_code == 200
    assert [r['name'] for r in admin.value_rows(coll.db, 'owners')] == ['Robin']
    response = client.get('/manage/database/export')
    assert response.status_code == 200 and response.data.startswith(b'SQLite format 3')
    with closing(sqlite3.connect(':memory:')) as snapshot:
        snapshot.deserialize(response.data)
        # #1296: the export is recorded once the snapshot passes its credential check, so the file does not hold its own record
        assert snapshot.execute("SELECT count(*) FROM event WHERE entity_kind='database' AND field='export' AND via='app'").fetchone()[0] == 0
        assert coll.db.execute("SELECT count(*) FROM event WHERE entity_kind='database' AND field='export' AND via='app'").fetchone()[0] == 1
        assert snapshot.execute('SELECT count(*) FROM copy').fetchone()[0] == 3
        assert snapshot.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('inventory','bricklink_item','item_fts')").fetchone()[0] == 0     # the catalogue is its own file


def test_missing_store_is_visible(client, tmp_path, monkeypatch):
    path = tmp_path / 'elsewhere' / 'absent.db'
    monkeypatch.setenv('BW_DB_PATH', str(path))
    response = signed_in_now(client.application).get('/manage/tools')
    assert 'database is not available' in response.get_data(as_text=True)
    assert not path.exists()


def test_admin_pages_open_before_a_catalogue_exists(tmp_path, monkeypatch):
    """Catalogues & keys is where the missing catalogue is named, so no admin page needs the catalogue to render."""
    from brickwork.app import setup_app
    from flask import Flask
    from tests.web_fixtures import ROOT, logged_in
    path = tmp_path / 'brickwork.db'
    monkeypatch.setenv('BW_DB_PATH', str(path))
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'synthetic-password')
    admin_ops.setup()
    assert not (tmp_path / 'catalogue.db').exists()
    app = Flask('nocat', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(app)
    app.config.update(TESTING=True, SECRET_KEY='synthetic-session')
    client = logged_in(app)
    for page in ('tools', 'catalogues', 'settings', 'database', 'jobs', 'values', 'tokens'):
        response = client.get('/manage/' + page)
        assert response.status_code == 200 and 'database is not available' not in response.get_data(as_text=True), page
    html = client.get('/manage/catalogues').get_data(as_text=True)
    assert 'Not loaded' in html and 'catalogue download' in html and 'catalogue import' in html
    assert client.get('/manage/database/export').status_code == 200


def test_route_data_is_new_store(client, coll, world, keyed):
    assert '1 of 3 copies are incomplete' in client.get('/manage/statistics').get_data(as_text=True)
    assert 'Syn Castle Keep' in client.get('/manage/refresh').get_data(as_text=True)
    coll.sql("""INSERT INTO job(source,kind,state,error,via,created_at,updated_at) VALUES('brickset','item','failed','private-fixture-key','app',
                '2026-10-12T00:00:00.000Z','2026-10-12T00:00:00.000Z')""")
    html = client.get('/manage/catalogues').get_data(as_text=True)
    assert 'private-fixture-key' not in html and '[set]' in html


def test_catalogue_card_names_what_is_loaded_and_the_fix(client, coll, world):
    soup = BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser')
    card = soup.find(id='catalogues')
    text = ' '.join(card.get_text(' ').split())
    assert 'Loaded' in text and '18 items' in text and 'BrickLink item lists not loaded' in text
    # The fixture catalogue is activated but never reconciled: the page says so and names the command.
    fix = card.select_one('[data-catalogue-fix]').get_text(' ')
    assert 'catalogue reconcile' in fix and 'has not been reconciled' in fix and 'not activated' not in fix
    coll.sql("UPDATE catalogue_build SET reconciled_at='2026-10-27T10:00:00.000Z'")
    card = BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser').find(id='catalogues')
    assert not card.select_one('[data-catalogue-fix]') and 'catalogue download' in card.select_one('[data-catalogue-update]').get_text()
    assert 'Last reconciled' in card.get_text()
    coll.db.execute('PRAGMA foreign_keys=OFF')                                          # an activation that never happened
    coll.sql('DELETE FROM catalogue_build')
    banner = BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser').select('.bk-banner')
    assert any('not activated' in b.get_text() for b in banner)
    card = BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser').find(id='catalogues')
    assert 'not activated in your collection yet' in card.select_one('[data-catalogue-fix]').get_text(' ') and 'Activate the catalogue' in card.get_text(' ')


def test_a_newer_catalogue_build_the_collection_has_not_activated_names_the_fix(client, coll, world, pair):
    # Codex review (M.8i part 1): an update that published a build but stopped before activation must not read as "Loaded".
    coll.sql("UPDATE catalogue_build SET reconciled_at='2026-10-27T10:00:00.000Z'")
    assert not BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser').find(id='catalogues').select_one('[data-catalogue-fix]')
    from pathlib import Path
    with closing(sqlite3.connect(Path(pair).parent / 'catalogue.db')) as catalogue:          # an update that built but never activated
        catalogue.execute('CREATE TEMP TABLE newer AS SELECT * FROM build WHERE id=(SELECT max(id) FROM build)')
        catalogue.execute('UPDATE newer SET id=id+1')
        catalogue.execute('INSERT INTO build SELECT * FROM newer')
        catalogue.commit()
    card = BeautifulSoup(client.get('/manage/catalogues').data, 'html.parser').find(id='catalogues')
    assert 'Activate the catalogue' in card.get_text(' ') and 'catalogue reconcile' in card.select_one('[data-catalogue-fix]').get_text(' ')


def test_jobs_retry_and_resume_take_a_fetch_job_to_its_own_runner(client, coll, world):
    # Codex review (M.8i part 1): a failed Fetch from Rebrickable is retried from Jobs, as from Add.
    from brickwork.store4 import jobs as fetch_jobs
    job = fetch_jobs.queue(coll.db, 'rebrickable_set', payload='9999-1', via='app')
    coll.sql("UPDATE job SET state='failed', error='Rebrickable key is missing', attempts=3 WHERE id=?", (job,))
    post(client, 'jobs', job=str(job), step='fetch')
    assert tuple(coll.db.execute('SELECT state, error, attempts FROM job WHERE id=?', (job,)).fetchone()) == ('queued', None, 0)
    coll.sql("UPDATE job SET state='waiting_for_budget' WHERE id=?", (job,))
    assert post(client, 'jobs', job=str(job), step='fetch', action='resume').status_code == 200
    assert 'Job is not interrupted' not in client.get('/manage/jobs').get_data(as_text=True)

def test_storage_delete_requires_empty_location_and_archives(coll, world):
    db = coll.db
    admin.value_write(db, 'storages', 'add', name='Box one')
    identifier = next(r['id'] for r in admin.value_rows(db, 'storages') if r['name'] == 'Box one')
    db.execute('UPDATE copy SET storage_id=? WHERE id=?', (identifier, world.copy_b))
    db.commit()
    assert next(r for r in admin.value_rows(db, 'storages') if r['id'] == identifier)['count'] == 1
    with pytest.raises(ValueError):
        admin.value_write(db, 'storages', 'delete', identifier=identifier)
    assert db.execute('SELECT storage_id FROM copy WHERE id=?', (world.copy_b,)).fetchone()[0] == identifier
    with pytest.raises(ValueError, match='Move the items'):
        admin.value_write(db, 'storages', 'delete', identifier=identifier, confirmed=True)
    ledger.move(db, None, [dict(entity='copy', id=world.copy_b)])
    event = admin.value_write(db, 'storages', 'delete', identifier=identifier, confirmed=True)
    assert db.execute('SELECT archived_at FROM storage WHERE id=?', (identifier,)).fetchone()[0]
    ledger.undo(db, event)
    assert db.execute('SELECT archived_at FROM storage WHERE id=?', (identifier,)).fetchone()[0] is None
    assert db.execute('SELECT storage_id FROM copy WHERE id=?', (world.copy_b,)).fetchone()[0] is None


# ---------- instruction files ----------

def upload(client, number, label='Booklet one', *, kind='S', content=b'%PDF-1.4\nsynthetic fixture'):
    return client.post('/manage/instructions', data={'csrf_token': token(client), 'action': 'upload', 'item_type': kind, 'item_no': number,
                                                   'label': label, 'file': (io.BytesIO(content), 'booklet.pdf')})


def test_instruction_upload_rename_download_and_rollback(client, coll, world, pair):
    result = upload(client, '1000-1')
    assert result.status_code == 302
    row = coll.db.execute('SELECT * FROM instruction_file').fetchone()
    assert row['item_id'] == world.keep and row['label'] == 'Booklet one' and row['path'].startswith('data/instructions/')
    assert coll.db.execute("SELECT via FROM event WHERE field='attach'").fetchone()[0] == 'app'
    admin.instruction_rename(coll.db, row['id'], 'Booklet two')
    event = coll.db.execute("SELECT old_value,new_value FROM event WHERE field='label'").fetchone()
    assert tuple(event) == ('Booklet one', 'Booklet two')
    assert client.get(f"/manage/instructions/{row['id']}/download").data == b'%PDF-1.4\nsynthetic fixture'
    coll.db.execute("CREATE TRIGGER reject_event BEFORE INSERT ON event BEGIN SELECT RAISE(ABORT,'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        admin.instruction_upload(coll.db, pair.parent, 'S', '1000-1', 'Fail', b'%PDF-1.4\nnew fixture')
    assert coll.db.execute('SELECT count(*) FROM instruction_file').fetchone()[0] == 1
    assert len(list((pair.parent / 'data/instructions').glob('*.pdf'))) == 1


def test_instruction_upload_refuses_what_is_not_one_item_or_not_a_pdf(client, coll, world, pair):
    for number, kind, content in (('nonesuch', 'S', b'%PDF-1.4\nx'), ('1000-1', 'Z', b'%PDF-1.4\nx'), ('1000-1', 'S', b'not a pdf'), ('', 'S', b'%PDF-1.4\nx')):
        assert upload(client, number, kind=kind, content=content).status_code == 302
    assert coll.db.execute('SELECT count(*) FROM instruction_file').fetchone()[0] == 0
    assert not (pair.parent / 'data/instructions').exists() or not list((pair.parent / 'data/instructions').glob('*.pdf'))


def test_instruction_upload_names_a_catalogue_item_and_projects_it(client, coll, pair):
    """A set only the catalogue knows is joined to the collection by the upload, as any first reference is."""
    assert coll.db.execute("SELECT count(*) FROM item WHERE born_key='2070-1'").fetchone()[0] == 0
    assert upload(client, '2070-1').status_code == 302
    assert coll.db.execute("SELECT count(*) FROM item WHERE born_key='2070-1'").fetchone()[0] == 1
    assert coll.db.execute('SELECT count(*) FROM instruction_file').fetchone()[0] == 1


def test_history_presents_candidates_without_raw_json(client, coll, world):
    coll.db.execute("""INSERT INTO identification(id,created_at,has_thumb,candidates,missing_count) VALUES('identify','2026-10-12T00:00:00.000Z',0,?,0)""",
                    (json.dumps([{'id': 'candidate', 'type': 'minifig', 'score': 0.92, 'name': 'Candidate figure'}]),))
    coll.db.commit()
    html = client.get('/manage/history').get_data(as_text=True)
    assert 'Candidate figure' in html and '0.92 match' in html
    assert '<pre>' not in html


def test_history_names_candidates_by_item_and_shows_the_cached_picture(client, coll, world):
    coll.db.execute("INSERT INTO picture(item_id,color_id,source,kind,local_path,fetched_at) VALUES(?,NULL,'bricklink','photo','data/images/p.png','2026-10-01T00:00:00.000Z')", (world.figure,))
    coll.db.execute("INSERT INTO identification(id,created_at,has_thumb,candidates,missing_count) VALUES('i1','2026-10-12T10:00:00.000Z',0,?,1)",
                    (json.dumps([{'item_id': world.figure, 'score': 0.5}, {'item_id': world.brick, 'name': 'Brick named here', 'score': 0.4}, 'junk', {'nothing': 1}]),))
    coll.db.commit()
    row, = admin.history(coll.db)
    figure, brick = row['candidates']
    assert figure['item_id'] == world.figure and figure['item_no'] == 'fig-000004' and figure['name'] and figure['image'] is not None
    assert brick['item_no'] == '3001' and brick['name'] == 'Brick named here' and brick['image'] is None
    assert 'fig-000004' in client.get('/manage/history').get_data(as_text=True)


def test_history_dates_are_short_stamps_not_iso(client, coll, world):
    coll.db.execute("INSERT INTO identification(id,created_at,has_thumb,candidates,missing_count) VALUES('i2','2026-10-04T14:41:00.400Z',0,'[]',0)")
    coll.db.commit()
    html = client.get('/manage/history').get_data(as_text=True)
    visible = BeautifulSoup(html, 'html.parser').select_one('main').get_text(' ')
    assert not re.search(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', visible)
    assert '4 Oct · 14:41' in html or '04 Oct · 14:41' in html


def test_stale_freshness_and_archives(coll, world):
    from datetime import timedelta
    from brickwork.core.sources.base import now
    seed(coll)
    db = coll.db
    keep = lambda: [r for r in admin.stale_prices(db) if r['item_id'] == world.keep]
    # The set is held used (copy A) and new (copy B); only the used one gets a recent price. The world's own date is fixed and ages out.
    coll.price(world.keep, '30.00', condition='used', observed=(now() - timedelta(days=2)).isoformat())
    assert [r['condition'] for r in keep()] == ['new']
    two_days = (now() - timedelta(days=2)).isoformat()
    coll.price(world.keep, '30.00', condition='used', observed=two_days)
    coll.price(world.keep, '40.00', condition='new', observed=two_days)
    assert keep() == []                                                                 # fresh within the 30 days of the seeded rule
    db.execute("UPDATE source_freshness SET max_age_days=0 WHERE source='bricklink' AND kind='prices'")             # nothing is ever fresh enough
    assert sorted(r['condition'] for r in keep()) == ['new', 'used']
    db.execute("UPDATE copy SET archived_at='2026-10-12T00:00:00.000Z'")
    assert keep() == []


ROWS = [('Money and prices', [('currencies', 'Display currency and rates'), ('retail-country', 'Country for retail prices')]),
        ('Sets and parts', [('part-list-grouping', 'Group parts by'), ('part-lists', 'Part list for a new set')]),
        ('Labels', [('labels-address', 'Address on printed labels')]),
        ('Sync', []),
        ('Where data comes from for experts', [('pictures', 'Pictures you have'), ('picture-priority', 'Where pictures come from'),
                                               ('source-priority', 'Where set details and prices come from'), ('freshness', 'When data counts as out of date')])]


def test_settings_is_five_sections_of_nine_exclusive_rows_with_their_summaries(client, coll, world):
    seed(coll)
    soup = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
    groups = soup.select('.bw-set-groups > .bw-set-group')
    assert [(g.select_one('h2').get_text(' ', strip=True), [(d['id'], d.select_one('.bw-set-title').get_text()) for d in g.select('details.bw-set')]) for g in groups] == ROWS
    assert [g.get('id') for g in groups[:4]] == ['set-money', 'set-parts', 'set-labels', 'set-sync'] and soup.select_one('details#set-sources') and not soup.select_one('details#set-sources').has_attr('open')
    assert not soup.select('#refresh, [data-picture-open], [data-picture-dialog]') and 'Refresh prices' not in soup.get_text()          # the refreshes are on Tools & Admin
    rows = soup.select('details.bw-set')
    assert len(rows) == 9 and {d['name'] for d in rows} == {'bw-settings'} and not [d for d in rows if d.has_attr('open')]
    assert len(soup.select('form#bw-settings-form')) == 1
    summary = admin_ops.settings_summaries({**admin_ops.tools_read('settings'), 'currency': {'display': 'EUR', 'rates': []}, 'labels_address': ''})
    shown = {d['id']: d.select_one('.bw-set-value').get_text() for d in rows}
    assert shown['currencies'] == 'EUR · no rates yet' and shown['retail-country'] == 'DE' and shown['labels-address'] == 'Uses the request address'
    assert shown['part-lists'] == "Rebrickable's list first" and shown['part-list-grouping'] == 'Grouped categories'
    assert re.fullmatch(r'[\d,]+ with a picture · [\d,]+ without', shown['pictures'])
    assert shown['picture-priority'] == 'Rebrickable catalogue, BrickLink, Rebrickable API' and shown['source-priority'] == 'Default order'
    assert shown['freshness'] == summary['freshness']
    assert not soup.select('input[name=rebrickable_lost_parts_rule]')                    # the Lost Parts rule moved to the Rebrickable page (#519)
    pointer = soup.select_one('#set-sync a')                                              # Settings keeps one pointer row to Workbench · Sync
    assert pointer['href'].endswith('/workbench/sync') and 'Keys and sync rules are on each site' in pointer.get_text()
    assert set(summary) == {d['id'] for d in rows}
    text = soup.get_text(' ')
    assert 'metadata' not in text.lower() and 'market price' not in text.lower()          # visible words: set details, prices


def test_settings_summaries_from_the_data():
    data = dict(currency={'display': 'USD', 'rates': [{'currency': 'GBP', 'as_of': '2026-11-07', 'source': 'manual'}, {'currency': 'CHF', 'as_of': '2026-11-14', 'source': 'ecb'}, {'currency': 'JPY', 'as_of': None, 'source': 'manual'}]},
                labels_address='https://bricks.example', retail_country='US', bricklink_list={'on': True, 'key': True}, part_list_grouping='none',
                pictures={'summary': [{'with_picture': 4800, 'missing': 2}, {'with_picture': 12, 'missing': 10}]}, official_download_limit_mb=40,
                priority={'pictures': {'part': ['bricklink', 'rebrickable_api'], '*': []}, 'metadata': {'set': ['brickset']}, 'market_price': {'*': ['bricklink']}},
                freshness=[{'source': 'bricklink', 'kind': 'prices', 'max_age_days': 30}, {'source': 'brickset', 'kind': 'metadata', 'max_age_days': 365},
                           {'source': 'bricklink', 'kind': 'pictures', 'max_age_days': None}, {'source': 'x', 'kind': 'prices', 'max_age_days': 1}])
    summary = admin_ops.settings_summaries(data)
    assert summary['currencies'] == 'USD · 3 rates, ECB 14 Nov' and summary['retail-country'] == 'US'
    assert summary['part-lists'] == "BrickLink's list preferred" and summary['part-list-grouping'] == 'No grouping' and summary['labels-address'] == 'https://bricks.example'
    assert summary['pictures'] == '4,812 with a picture · 12 without' and summary['picture-priority'] == 'BrickLink, Rebrickable API'
    assert summary['source-priority'] == 'Default order'
    assert summary['freshness'] == 'Prices 1 to 30 days · set details 365 days'
    data['priority'] = {**data['priority'], 'metadata': {'set': ['bricklink'], 'part': ['brickset']}, 'market_price': {'*': ['brickset']}}
    assert admin_ops.settings_summaries(data)['source-priority'] == 'Changed for 3 kinds'
    data['priority'] = {**data['priority'], 'metadata': {'set': ['brickset']}, 'market_price': {'*': ['bricklink']}}
    data['part_list_grouping'], data['part_group_overrides'] = 'grouped', {'Plate, Round': 'Bricks', 'Tile': 'Bricks'}
    assert admin_ops.settings_summaries(data)['part-list-grouping'] == 'Grouped categories · 2 moved'
    data['currency'] = {'display': 'EUR', 'rates': [{'currency': 'USD', 'as_of': '2026-11-14', 'source': 'ecb'}]}
    assert admin_ops.settings_summaries(data)['currencies'] == 'EUR · 1 rate, ECB 14 Nov'


def test_settings_rows_keep_the_ids_links_point_to(client, coll, world):
    soup = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
    for anchor, row in {'currencies': 'currencies', 'labels-address': 'labels-address', 'pictures': 'pictures', 'part-lists': 'part-lists',
                        'part-list-grouping': 'part-list-grouping', 'edit-grouping': 'part-list-grouping', 'picture-priority': 'picture-priority',
                        'freshness': 'freshness', 'retail-country': 'retail-country',
                        'source-priority': 'source-priority'}.items():
        assert soup.select_one('details.bw-set#' + row).select_one('#' + anchor) or anchor == row
    for anchor in ('currencies', 'labels-address', 'pictures', 'part-lists', 'part-list-grouping', 'edit-grouping', 'picture-priority', 'freshness',
                   'set-money', 'set-parts', 'set-sync', 'set-labels', 'set-sources'):
        assert len(soup.select('[id="' + anchor + '"]')) == 1, anchor               # every anchor a link points to is on the page once
    assert soup.select_one('#pictures a[href="#picture-priority"]')
    assert soup.select_one('#pictures a[href$="/manage/tools#refresh"]')           # Refresh pictures now lives on Tools & Admin
    assert [r.find_parent('details', id='set-sources')['id'] for r in soup.select('details.bw-set') if r['id'] in ('pictures', 'picture-priority', 'source-priority', 'freshness')] == ['set-sources'] * 4


def test_settings_big_form_saves_from_a_row_and_opens_that_row_again(client, coll, world):
    seed(coll)
    soup = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
    form = soup.select_one('form#bw-settings-form')
    assert form and not form.select('select, [name=retail_country]')              # the rows own the fields, the form is the target
    owned = [f for f in soup.select('[form=bw-settings-form]') if not f.find_parent('form')]
    names = {f.get('name') for f in owned}
    assert {'retail_country', 'part_list_grouping', 'priority:pictures:part', 'priority:pictures:*', 'priority:metadata:set', 'freshness', 'days:1', 'edit_grouping'} <= names
    assert not soup.select('form form') and all(b.get('form') == 'bw-settings-form' for b in soup.select('details.bw-set > .bw-set-body button') if b.get_text() == 'Save settings')
    assert len(soup.select('button[form=bw-settings-form]')) >= 6
    data = {'csrf_token': form.select_one('[name=csrf_token]')['value'], 'row': 'retail-country'}
    for f in owned:
        if f.name == 'button' or not f.get('name'):
            continue
        if f.get('type') in ('radio', 'checkbox') and not f.has_attr('checked'):
            continue
        if f.name == 'select':
            data[f['name']] = (f.select_one('option[selected]') or f.select_one('option'))['value']
        else:
            data[f['name']] = f.get('value', '')
    data['retail_country'] = 'US'
    response = client.post('/manage/settings', data=data)
    assert response.status_code == 302 and re.search(r'\?saved=\d+#retail-country$', response.location)
    assert admin.settings(coll.db)['retail_country'] == 'US'
    page = BeautifulSoup(client.get('/manage/settings?saved=' + re.search(r'saved=(\d+)', response.location).group(1)).data, 'html.parser')
    assert page.select_one('[data-settings-saved]') and page.select_one('[data-settings-saved] input[name=action][value=undo]')
    event = re.search(r'saved=(\d+)', response.location).group(1)
    assert client.post('/manage/settings', data={'csrf_token': data['csrf_token'], 'action': 'undo', 'event': event}).status_code == 302
    assert admin.settings(coll.db)['retail_country'] == 'DE'
    data['row'] = 'not-a-row'
    assert '#' not in client.post('/manage/settings', data=data).location


def test_settings_own_form_row_saves_and_offers_undo(client, coll, world):
    response = client.post('/manage/settings', data={'csrf_token': token(client), 'action': 'labels_address', 'labels_address': 'https://bricks.example'})
    assert response.status_code == 302 and response.location.endswith('#labels-address') and 'saved=' in response.location
    page = BeautifulSoup(client.get('/manage/settings?' + response.location.split('?')[1].split('#')[0]).data, 'html.parser')
    assert page.select_one('[data-settings-saved] input[value=undo]')
    assert page.select_one('#labels-address .bw-set-value').get_text() == 'https://bricks.example'
    event = re.search(r'saved=(\d+)', response.location).group(1)
    assert client.post('/manage/settings', data={'csrf_token': token(client), 'action': 'undo', 'event': event}).status_code == 302
    assert BeautifulSoup(client.get('/manage/settings').data, 'html.parser').select_one('#labels-address .bw-set-value').get_text() == 'Uses the request address'


def test_settings_read_only_shows_the_rows_without_forms(app4, client, coll, world):
    app4.config['BW_READ_ONLY'] = True
    try:
        soup = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
        assert len(soup.select('details.bw-set')) == 9 and soup.select_one('#currencies .bw-set-value').get_text()
        assert not soup.select('form#bw-settings-form') and not soup.select('button[form=bw-settings-form]')
        assert [f['class'] for f in soup.select('details.bw-set form')] == [['bwc-switch-form']]              # the part-list switch, as before, with its controls disabled
        assert all(c.has_attr('disabled') for c in soup.select('details.bw-set form button, details.bw-set form input[type=checkbox]'))
    finally:
        app4.config['BW_READ_ONLY'] = False


def test_refresh_pictures_queues_one_job_per_item_and_checks_the_estimate(client, coll, world):
    from brickwork.core import pictures
    matrix = pictures.matrix(coll.db)
    sets = matrix['set']['missing']
    assert sets['count'] == 3 and sets['unresolved'] == 0 and matrix['gear']['all']['unresolved'] == 1 and matrix['?']['all'] == dict(count=0, unresolved=0, unknown_colour=0)
    soup = BeautifulSoup(client.get('/manage/tools').data, 'html.parser')
    assert json.loads(soup.select_one('[data-picture-counts]').string)['set']['all']['count'] == 3
    assert soup.select_one('[data-picture-form]')['action'].endswith('/manage/hub')
    assert {i['value'] for i in soup.select('input[name=types]')} >= {'set', 'part', 'minifigure'}
    # A stale estimate is refused whole; nothing is queued.
    response = post(client, 'hub', action='pictures', scope='missing', types=['set'], expected_count='99')
    assert 'Picture refresh · 3 items now match, not 99' in response.get_data(as_text=True)
    assert coll.db.execute('SELECT count(*) FROM job').fetchone()[0] == 0
    response = post(client, 'hub', action='pictures', scope='missing', types=['set'], expected_count='3')
    assert 'picture jobs queued for 3 items' in response.get_data(as_text=True)
    jobs = coll.db.execute("SELECT j.id,s.name FROM job j JOIN job_step s ON s.job_id=j.id WHERE j.kind='item'").fetchall()
    assert len(jobs) == 3 and {j['name'] for j in jobs} == {'pictures'}
    post(client, 'hub', action='pictures', scope='missing', types=['set'])
    assert coll.db.execute('SELECT count(*) FROM job').fetchone()[0] == 3          # each item has a live pictures job: none is queued twice
    assert post(client, 'hub', action='pictures', scope='all', types=[]).status_code == 200
    assert coll.db.execute('SELECT count(*) FROM job').fetchone()[0] == 3


def test_the_3d_models_card_has_one_line_for_sets_without_a_repository_model(client, coll, world, monkeypatch):
    """#1811: one line replaces the split in "not in the repository" and "a page there, but no model yet"."""
    from brickwork.core import models3d

    def card():
        soup = BeautifulSoup(client.get('/manage/tools').data, 'html.parser')
        assert not soup.select('[data-models-not-repository], [data-models-no-page]')
        return [' '.join(line.get_text().split()) for line in soup.select('.bw-refresh-line[data-models-none-yet]')]

    assert card() == []                                                                 # no set was looked up yet: nothing is known, so no line
    coll.sql("INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
             " VALUES(?, 0, NULL, 'https://library.ldraw.org/omr/set/1000-1', NULL, '[]', 'none', '2026-10-12T00:00:00.000Z')", (world.keep,))
    assert card() == ['1 has no 3D model in the repository yet.']
    monkeypatch.setattr(models3d, 'sets_without_repository_model', lambda db, **__: [1, 2])
    assert card() == ['2 have no 3D model in the repository yet.']


def test_post_rejects_cross_origin_and_auth(app4, client, world):
    assert app4.test_client().post('/manage/values', data={}).status_code == 302
    assert client.post('/manage/values', headers={'Origin': 'https://other.invalid'}, data={}).status_code == 403


def test_phone_tap_targets_on_complete_sets_and_used_in():
    from pathlib import Path
    planning = Path('static/web/toni/bw-planning.css').read_text()
    collection = Path('static/web/toni/bw-collection.css').read_text()
    assert '.bp-complete-sets .bp-select,#bw-planning .bp-complete-sets [data-bp-pin] { min-height:44px' in planning
    assert '.bc-used-identity a { min-height:44px' in collection


def test_wishlist_price_refresh_preserves_colour_and_condition(coll, world):
    """The stale list names each wished (colour, condition) of a part and the pipeline asks for the colours held or wanted."""
    from brickwork.core import items
    from brickwork.core.sources.base import now
    db = coll.db
    part = coll.item('parts', '3023')
    black, red = coll.colour('0'), coll.colour('4')
    coll.add_wish(part, colour=black, condition='used', quantity=1)
    coll.add_wish(part, colour=red, condition='new', quantity=1)
    coll.price(part, '1.00', colour=black, condition='used', observed=now().isoformat())
    stale = [r for r in admin.stale_prices(db) if r['item_id'] == part]
    assert {(r['color_id'], r['condition']) for r in stale} >= {(red, 'new')} and (black, 'used') not in {(r['color_id'], r['condition']) for r in stale}
    assert {black, red} <= set(items.colours_held(db, part))
    coll.price(part, '1.00', colour=red, condition='new', observed=now().isoformat())
    assert not [r for r in admin.stale_prices(db) if r['item_id'] == part and r['color_id'] in (black, red)]


@pytest.mark.parametrize(('page', 'form', 'operation', 'label'), [
    ('catalogues', {'action': 'source', 'source': 'bricklink'}, 'source', 'Source toggle'),
    ('refresh', {}, 'refresh', 'Price refresh'),
])
def test_source_failure_names_action(client, world, monkeypatch, page, form, operation, label):
    from brickwork.core.sources.base import SourceError

    def fail(actual, **kwargs):
        assert actual == operation
        raise SourceError('Source is unavailable')
    monkeypatch.setattr(admin_ops, 'tools_write', fail)
    response = post(client, page, **form)
    assert label + ' · Source is unavailable' in response.get_data(as_text=True)


@pytest.mark.parametrize('error', [ValueError, KeyError, TypeError])
def test_admin_internal_validation_message_stays_private(client, world, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error('private-internal-detail')
    monkeypatch.setattr(admin_ops, 'tools_write', fail)
    html = post(client, 'catalogues', action='source', source='bricklink').get_data(as_text=True)
    assert 'Nothing was saved. Check the values and try again.' in html
    assert 'private-internal-detail' not in html


def test_the_removed_catalogue_and_colour_loads_are_not_actions_any_more(client, coll, world):
    before = coll.db.execute('SELECT count(*) FROM event').fetchone()[0]
    for action in ('load', 'colours'):
        assert post(client, 'catalogues', action=action).status_code == 400
    assert coll.db.execute('SELECT count(*) FROM event').fetchone()[0] == before


# ---------- the Instruction files page (4.9e) ----------

def booklets(coll, *names, sets=()):
    """Local booklet items (numbered by BrickLink); a number in `sets` also gets the local set a PDF can be attached to (a PDF belongs to a set)."""
    ids = [coll.local('instructions', name, born_key=number) for number, name in names]
    for number in sets:
        coll.local('set', 'Set ' + number, born_key=number)
    return ids


def soup_of(client, path='/manage/instructions'):
    return BeautifulSoup(client.get(path).get_data(as_text=True), 'html.parser')


def test_49e_instruction_files_list_every_booklet_identity(client, coll, pair):
    booklets(coll, ('b-1', 'Booklet one'), ('b-2', 'Booklet two'), ('b-3', 'Booklet three'), ('b-4', 'Booklet four'))
    html = client.get('/manage/instructions').get_data(as_text=True)
    soup = BeautifulSoup(html, 'html.parser')
    assert soup.select_one('.bw-page-head h1').get_text() == '0 of 4 booklets have a PDF'
    rows = soup.select('[data-bw-rows] .bw-booklet')
    assert [r.select_one('.bw-booklet-no').get_text() for r in rows] == ['b-1', 'b-2', 'b-3', 'b-4']
    assert [r.select_one('.bw-booklet-name').get_text() for r in rows][0] == 'Booklet one'
    assert all(r.select_one('.bw-booklet-pill').get_text() == 'No PDF' for r in rows)
    assert 'No instruction files attached yet' not in html
    # w22, w23: no breadcrumb row and no helper paragraph.
    assert not soup.select('nav.breadcrumb, .breadcrumb')
    assert 'Coverage counts recorded booklet identities' not in html
    # Find instructions above Upload a PDF; summary restyled past the disclosure chevron rules.
    actions = soup.select_one('.bw-instructions-actions')
    assert [e.get_text() for e in actions.select('a.bw-instructions-fetch, summary')] == ['Find instructions', 'Upload a PDF']
    assert not actions.select('summary.button')


def test_49e_instruction_booklet_with_pdf_and_fetch_missing(client, coll, pair):
    one, two = booklets(coll, ('b-1', 'Booklet one'), ('b-2', 'Booklet two'), sets=('b-1',))
    assert upload(client, 'b-1', 'Booklet', kind='I').status_code == 302               # a booklet's PDF is attached to the set with its number
    soup = soup_of(client)
    assert soup.select_one('.bw-page-head h1').get_text() == '1 of 2 booklets have a PDF'
    pills = {r.select_one('.bw-booklet-no').get_text(): r.select_one('.bw-booklet-pill').get_text() for r in soup.select('.bw-booklet')}
    assert pills == {'b-1': 'PDF available', 'b-2': 'No PDF'}
    assert soup.select_one('.bw-booklet a.button').get_text() == 'Download PDF'
    # Fetch missing queues the identity step for booklets without a PDF only.
    assert post(client, 'instructions', action='fetch_missing').status_code == 200
    jobs = [tuple(r) for r in coll.db.execute("SELECT item_id,state FROM job WHERE source='import' AND kind!='instruction_thumbnail'")]   # the PDF upload queued its own preview job
    assert jobs == [(two, 'queued')]
    assert [r[0] for r in coll.db.execute("SELECT name FROM job_step WHERE name!='thumbnail'")] == ['identity']
    assert coll.db.execute('SELECT count(*) FROM instruction_file').fetchone()[0] == 1
    assert coll.db.execute('SELECT s.born_key FROM instruction_file f JOIN item s ON s.id=f.item_id').fetchone()[0] == 'b-1'


def test_49e_instruction_page_query_count_is_flat(coll, pair, monkeypatch):
    booklets(coll, *[(f'q-{n:03}', f'Booklet {n}') for n in range(300)])
    statements = []
    original = admin.connect

    def traced(*args, **kwargs):
        db = original(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db
    monkeypatch.setattr(admin, 'connect', traced)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    data = admin_ops.tools_read('instructions', 'owners')
    assert data['coverage']['total'] == 300
    assert len([s for s in statements if s.lstrip().upper().startswith('SELECT')]) < 10


def test_49e_instruction_css_values():
    css = open('static/web/toni/bw-admin.css').read()
    for value in ['.bw-booklet-row{display:flex;align-items:center;gap:12px;min-height:80px}',
                  '.bw-booklet-name{font:600 15px/20px var(--tw-font)}',
                  '.bw-booklet-no{font:400 12px/16px var(--tw-mono);color:var(--tw-text-muted)}',
                  'height:24px;padding:0 10px;border-radius:999px;background:var(--tw-success-soft);font:500 12px var(--tw-font)',
                  'height:56px;min-height:56px;padding:0 16px;border-radius:10px;border:.5px solid var(--tw-accent)']:
        assert value in css


def test_49e_fetch_missing_skips_unidentified_booklets_and_flashes_info(client, coll, pair):
    good = booklets(coll, ('good-1', 'Good one'), ('good-2', 'Good two'))
    coll.local('instructions', 'Nameless booklet')                                      # no number from any provider
    assert client.post('/manage/instructions', data={'csrf_token': token(client), 'action': 'fetch_missing'}).status_code == 302
    assert sorted(r[0] for r in coll.db.execute("SELECT item_id FROM job WHERE source='import'")) == sorted(good)
    with client.session_transaction() as session:
        category, message = session['_flashes'][-1]
    assert category == 'info'
    assert message.startswith('Queued 2 identity refreshes, 1 skipped (no number: ')
    assert 'no PDFs are downloaded' in message


def test_49e_fetch_missing_refused_when_read_only(app4, client, coll, pair):
    booklets(coll, ('b-1', 'One'))
    csrf_token = token(client)
    app4.config['BW_READ_ONLY'] = True
    try:
        assert client.post('/manage/instructions', data={'csrf_token': csrf_token, 'action': 'fetch_missing'}).status_code == 403
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert coll.db.execute("SELECT count(*) FROM job WHERE source='import'").fetchone()[0] == 0


def test_49e_zero_booklets_shows_no_fetch_button_and_search_finds_fallback_name(client, coll, pair):
    soup = soup_of(client)
    assert soup.select_one('.bw-page-head h1').get_text() == '0 of 0 booklets have a PDF'
    assert not soup.select('button.bw-instructions-fetch')
    link = soup.select_one('a.bw-instructions-fetch')
    assert link.get_text() == 'Find instructions'
    assert link['href'] == '/manage/instructions/find'
    coll.sql("""INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at)
                VALUES(1000000900,'local','instructions','bricklink','','bricklink','I','nameless','2026-10-26T00:00:00.000Z','2026-10-26T00:00:00.000Z')""")
    row = soup_of(client).select_one('.bw-booklet')
    assert row.select_one('.bw-booklet-name').get_text() == 'Instructions' and row['data-name'] == 'nameless Instructions'


def test_49e_booklet_picture_ignores_own_photos(client, coll, pair):
    one, = booklets(coll, ('b-1', 'One'))
    coll.sql("INSERT INTO picture(item_id,source,kind,local_path,fetched_at) VALUES(?,'bricklink','booklet','data/images/cat.jpg','2026-01-01T00:00:00.000Z')", (one,))
    catalogue = coll.db.execute('SELECT max(id) FROM picture').fetchone()[0]
    copy = coll.add_copy('1000-1')
    coll.sql("""INSERT INTO photo(id,item_id,copy_id,local_path,created_at) VALUES('0a1b2c3d4e5f60718293a4b5c6d7e8f9',?,?,'data/images/own/own.jpg','2026-02-01T00:00:00.000Z')""",
             (one, copy))
    img = soup_of(client).select_one('.bw-booklet img')
    assert img['src'].split('?')[0].endswith(f'/{catalogue}') and img['loading'] == 'lazy' and img.has_attr('data-bw-fallback')


def test_settings_save_leaves_the_lost_parts_rule_to_the_rebrickable_page(client, coll, world):
    """#457, #519: the rule lives on the Rebrickable page now; the one settings form neither shows nor changes it."""
    seed(coll)
    soup = BeautifulSoup(client.get('/manage/settings').data, 'html.parser')
    data = {i['name']: i.get('value', '') for i in soup.select('input[form=bw-settings-form], select[form=bw-settings-form]')
            if i.get('name') and i.get('type') not in ('radio', 'checkbox')}
    for i in soup.select('input[form=bw-settings-form][type=radio][checked], input[form=bw-settings-form][type=checkbox][checked]'):
        data.setdefault(i['name'], i.get('value', 'on'))
    for s in soup.select('select[form=bw-settings-form]'):
        chosen = s.select_one('option[selected]') or s.select_one('option')
        data[s['name']] = chosen.get('value', chosen.get_text()) if chosen else ''
    assert 'rebrickable_lost_parts_rule' not in data
    response = client.post('/manage/settings', data={**data, 'csrf_token': token(client)}, follow_redirects=False)
    assert response.status_code in (302, 303) and '#sync' not in response.headers['Location']
    assert admin.settings(coll.db)['rebrickable_lost_parts_rule'] == 'per_part'


def test_history_reads_every_shape_of_the_candidates_value(coll):
    shapes = {'a-items': json.dumps({'items': [{'number': '3001', 'name': 'From items'}, 'junk']}),
              'b-candidates': json.dumps({'candidates': [{'id': 'x-1', 'name': 'From candidates'}]}),
              'c-list': json.dumps([{'part_num': 'p-2', 'name': 'From list', 'confidence': 0.7}, 4, {'name': 'no number'}]),
              'd-broken': '{not json', 'e-scalar': json.dumps(7), 'f-empty': '', 'g-dict-scalar': json.dumps({'items': 'text'}),
              'h-number': json.dumps([{'number': 12, 'type': 'set'}, {'number': ['x']}, {'item_no': 'n-3', 'type': 'minifig'}])}
    for identifier, value in shapes.items():
        coll.db.execute("INSERT INTO identification(id,created_at,has_thumb,candidates,missing_count) VALUES(?,'2026-10-12T00:00:00.000Z',0,?,0)", (identifier, value))
    coll.db.commit()
    found = {row['id']: row['candidates'] for row in admin.history(coll.db)}
    brief = lambda key: [(c['item_id'], c['item_no'], c['item_type'], c['name'], c['score'], c['image']) for c in found[key]]
    assert brief('a-items') == [(None, '3001', 'part', 'From items', None, None)]
    assert brief('b-candidates') == [(None, 'x-1', 'part', 'From candidates', None, None)]
    assert brief('c-list') == [(None, 'p-2', 'part', 'From list', 0.7, None)]
    assert found['d-broken'] == found['e-scalar'] == found['f-empty'] == found['g-dict-scalar'] == []
    assert brief('h-number') == [(None, '12', 'set', 'Name not recorded', None, None), (None, 'n-3', 'minifigure', 'Name not recorded', None, None)]


def test_value_write_refusals_come_in_their_order_and_write_nothing(coll):
    db = coll.db
    events = lambda: db.execute('SELECT count(*) FROM event').fetchone()[0]
    storage = ledger.storage_save(db, None, 'Shelf')[0]
    before = (events(), db.execute('SELECT name FROM storage WHERE id=?', (storage,)).fetchone()[0])
    for group, identifier in (('owners', None), ('purchase-places', None), ('storages', None), ('storages', storage)):
        for name in (None, '', '   ', 'x' * 121, ' ' + 'x' * 121 + ' '):
            with pytest.raises(ValueError, match='Enter a name of up to 120 characters'):
                admin.value_write(db, group, 'rename' if identifier else 'add', identifier=identifier, name=name)
    assert admin.value_write(db, 'owners', 'add', name='  ' + 'y' * 120 + '  ')
    assert admin.value_rows(db, 'owners')[0]['name'] == 'y' * 120
    with pytest.raises(ValueError, match='Confirm deletion'):
        admin.value_write(db, 'storages', 'delete', identifier=storage)
    with pytest.raises(ValueError, match='Unknown value action'):
        admin.value_write(db, 'nope', 'add', name='x')
    with pytest.raises(ValueError, match='Unknown value action'):
        admin.value_write(db, 'storages', 'merge', name='x')
    assert db.execute('SELECT name FROM storage WHERE id=?', (storage,)).fetchone()[0] == before[1]
    assert events() == before[0] + 1                                                        # only the owner was written
    assert admin.value_write(db, 'storages', 'rename', identifier=storage, name='  Rack  ')
    assert db.execute('SELECT name FROM storage WHERE id=?', (storage,)).fetchone()[0] == 'Rack'


def test_the_jobs_listing_keeps_a_number_and_drops_any_other_payload_value(coll, world):
    db = coll.db
    for number in ('5', '["a"]', 'null', '"1234-1"', 'not json'):
        coll.sql("INSERT INTO job(source,kind,state,payload,via,created_at,updated_at) VALUES('bricklink','bricklink_subsets','failed',?,'cli',"
                 "'2026-01-01T00:00:00.000Z','2026-01-01T00:00:00.000Z')", (number if number == 'not json' else '{"number": %s}' % number,))
    headings = {j['heading'] for j in admin.jobs(db)}
    assert headings == {'BrickLink part list 5', 'BrickLink part list', 'BrickLink part list 1234-1'}


def test_a_malformed_payload_does_not_break_the_unbatched_listing_or_its_count(coll, world):
    db = coll.db
    for payload in ('not json', '{"batch": "b1"}', '{}'):
        coll.sql("INSERT INTO job(source,kind,state,payload,via,created_at,updated_at) VALUES('bricklink','bricklink_subsets','failed',?,'cli',"
                 "'2026-01-01T00:00:00.000Z','2026-01-01T00:00:00.000Z')", (payload,))
    shown = admin.jobs(db, batches=False)
    assert len(shown) == admin.count_jobs(db, batches=False) == 2 and admin.count_jobs(db) == 3
