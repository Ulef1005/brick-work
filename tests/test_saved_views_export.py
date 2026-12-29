"""#2016: saved views in own export, own import, import page and Complete export (real store4)."""
from contextlib import closing
import io
import json
import zipfile

import pytest

from brickwork.core import export_page, import_page, own_export, own_import, saved_views
from brickwork.core.connect import connect
from tests.app4 import Coll, coll, make_pair, pair  # noqa: F401 (fixtures)


def _open_zip(content):
    return zipfile.ZipFile(io.BytesIO(content))


def _jsonl(archive, member):
    return [json.loads(line) for line in archive.read(member).decode('utf-8').splitlines() if line.strip()]


def _repack(content, *, mutate=None, drop=()):
    members = {}
    with _open_zip(content) as src:
        for info in src.infolist():
            if info.filename in drop:
                continue
            data = src.read(info.filename)
            members[info.filename] = mutate(info.filename, data) if mutate else data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as dst:
        for name, data in members.items():
            dst.writestr(name, data)
    return buf.getvalue()


def _fresh_db(tmp_path, name='empty'):
    target = tmp_path / name
    target.mkdir()
    return make_pair(target, rich=True)


def _import_all(db, content):
    planned = own_import.plan(db, content)
    return own_import.apply(db, planned['id'], queue=False), planned


def _receipt(db, event_id):
    return json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()[0])


def test_export_without_live_views_has_no_views_section(coll):
    coll.add_copy('1000-1', condition='used', completeness='complete')

    built = own_export.build(coll.db)
    assert 'views' not in built['sections']
    assert 'saved_view' not in built['counts']
    with _open_zip(built['content']) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        assert 'views' not in manifest['sections']
        assert 'saved_view' not in manifest['counts']
        assert 'data/saved_view.jsonl' not in zf.namelist()

    # An archived-only view must also leave no views section.
    vid = saved_views.create(coll.db, 'Archived only', query='Castle')['id']
    saved_views.delete(coll.db, vid)
    after_archive = own_export.build(coll.db)
    assert 'views' not in after_archive['sections']
    assert 'saved_view' not in after_archive['counts']
    with _open_zip(after_archive['content']) as zf:
        assert 'data/saved_view.jsonl' not in zf.namelist()


def test_view_survives_export_and_import_into_empty_collection_and_rebound_tag(coll, tmp_path):
    shelf = coll.storage('Shelf A')
    shop = coll.place('Corner Shop', kind='Shop')
    lot = coll.lot('Estate Lot', storage=shelf, place=shop)
    tag = coll.flag('vintage', 'tag')
    unused_tag = coll.flag('unattached', 'tag')
    status_flag = coll.flag('checked', 'status')
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete', storage=shelf, place=shop)
    coll.tag('copy', copy_id, tag)
    coll.tag('copy', copy_id, status_flag)

    saved_views.create(
        coll.db,
        'Castle finds',
        query='Castle',
        filters={'storage': shelf, 'place': shop, 'lot': lot, 'tag': tag, 'flag': status_flag, 'condition': 'used'},
        sort='year',
        direction='desc',
    )
    saved_views.create(
        coll.db,
        'Unused tag view',
        filters={'tag': unused_tag},
    )
    archived = saved_views.create(coll.db, 'Old view', query='2070-1')['id']
    saved_views.delete(coll.db, archived)

    built = own_export.build(coll.db)
    assert 'views' in built['sections']
    assert built['counts']['saved_view'] == 2
    with _open_zip(built['content']) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        assert 'views' in manifest['sections']
        assert manifest['counts']['saved_view'] == 2
        exported_views = {r['name']: r for r in _jsonl(zf, 'data/saved_view.jsonl')}
        assert set(exported_views) == {'Castle finds', 'Unused tag view'}
        castle = exported_views['Castle finds']
        assert set(castle) == {'name', 'query', 'filters', 'sort', 'direction'}
        assert castle['query'] == 'Castle'
        assert castle['sort'] == 'year'
        assert castle['direction'] == 'desc'
        assert castle['filters'] == {
            'storage': 'Shelf A',
            'place': 'Corner Shop',
            'lot': 'Estate Lot',
            'tag': 'vintage',
            'flag': 'checked',
            'condition': 'used',
        }
        flag_names = {r['name'] for r in _jsonl(zf, 'data/flag.jsonl')}
        assert {'vintage', 'unattached', 'checked'} <= flag_names

    # Import into an empty collection.
    with closing(connect(_fresh_db(tmp_path, 'empty1'))) as db_empty:
        applied, _ = _import_all(db_empty, built['content'])
        assert applied['counts']['views'] == 2
        listed = {v['name']: v for v in saved_views.listing(db_empty)}
        assert set(listed) == {'Castle finds', 'Unused tag view'}
        view = listed['Castle finds']
        assert view['has_gone'] is False
        assert view['filters']['tag'] == 'vintage'
        assert view['filters']['condition'] == 'used'
        assert view['sort'] == 'year'
        assert view['direction'] == 'desc'
        unused_view = listed['Unused tag view']
        assert unused_view['has_gone'] is False
        assert unused_view['filters'] == {'tag': 'unattached'}

    # Import into a collection where the tag already exists under a different id.
    with closing(connect(_fresh_db(tmp_path, 'other_tag'))) as db_other:
        other_coll = Coll(db_other)
        other_tag_id = other_coll.flag('vintage', 'tag')
        assert other_tag_id != tag
        other_unused_id = other_coll.flag('unattached', 'tag')
        assert other_unused_id != unused_tag

        applied, _ = _import_all(db_other, built['content'])
        assert applied['counts']['views'] == 2
        listed = {v['name']: v for v in saved_views.listing(db_other)}
        castle = listed['Castle finds']
        assert castle['has_gone'] is False
        assert castle['stored_filters']['tag'] == other_tag_id
        assert castle['filters']['tag'] == 'vintage'
        unused = listed['Unused tag view']
        assert unused['has_gone'] is False
        assert unused['stored_filters']['tag'] == other_unused_id
        assert unused['filters']['tag'] == 'unattached'
        # Only one live copy exists and it carries the pre-existing tag id.
        tagged_copy = db_other.execute('SELECT id FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
        copy_flag_ids = {r[0] for r in db_other.execute('SELECT flag_id FROM main.copy_flag WHERE copy_id=?', (tagged_copy,)).fetchall()}
        assert other_tag_id in copy_flag_ids
        assert db_other.execute(
            'SELECT count(*) FROM main.flag WHERE name=? AND archived_at IS NULL', ('vintage',)
        ).fetchone()[0] == 1


def test_views_only_export_carries_needed_rows_and_imports_into_empty_collection(coll, tmp_path):
    used_shelf = coll.storage('Used Shelf')
    coll.storage('Unused Shelf')
    used_place = coll.place('Used Shop', kind='Shop')
    coll.place('Unused Shop', kind='Shop')
    used_lot = coll.lot('Used Lot', storage=used_shelf, place=used_place)
    coll.lot('Unused Lot')
    used_tag = coll.flag('rare', 'tag')
    coll.flag('ignored', 'tag')

    saved_views.create(
        coll.db,
        'Targeted',
        query='1000-1',
        filters={'storage': used_shelf, 'place': used_place, 'lot': used_lot, 'tag': used_tag},
    )

    built = own_export.build(coll.db, sections=['views'])
    assert built['sections'] == ['views']
    with _open_zip(built['content']) as zf:
        assert {r['name'] for r in _jsonl(zf, 'data/storage.jsonl')} == {'Used Shelf'}
        assert {r['name'] for r in _jsonl(zf, 'data/place.jsonl')} == {'Used Shop'}
        assert {r['name'] for r in _jsonl(zf, 'data/lot.jsonl')} == {'Used Lot'}
        assert {r['name'] for r in _jsonl(zf, 'data/flag.jsonl')} == {'rare'}
        assert 'data/copy.jsonl' not in zf.namelist()

    with closing(connect(_fresh_db(tmp_path, 'views_only_empty'))) as db_empty:
        applied, _ = _import_all(db_empty, built['content'])
        assert applied['counts']['views'] == 1
        view = saved_views.listing(db_empty)[0]
        assert view['name'] == 'Targeted'
        assert view['has_gone'] is False
        assert view['filters']['tag'] == 'rare'


def test_views_only_import_reuses_existing_storage_and_place_by_name(coll, tmp_path):
    shelf = coll.storage('Shelf A')
    place = coll.place('Corner Shop', kind='Shop')
    lot = coll.lot('Lot One', storage=shelf, place=place)
    saved_views.create(coll.db, 'Lot view', filters={'storage': shelf, 'place': place, 'lot': lot})
    built = own_export.build(coll.db, sections=['views'])

    with closing(connect(_fresh_db(tmp_path, 'existing_names'))) as db_target:
        tc = Coll(db_target)
        existing_shelf = tc.storage('Shelf A')
        existing_place = tc.place('Corner Shop', kind='Shop')
        applied, _ = _import_all(db_target, built['content'])
        assert applied['counts']['views'] == 1
        assert applied['counts']['storages'] == 0
        assert applied['counts']['places'] == 0
        assert applied['counts']['lots'] == 1
        view = saved_views.listing(db_target)[0]
        assert view['has_gone'] is False
        assert view['stored_filters']['storage'] == existing_shelf
        assert view['stored_filters']['place'] == existing_place


def test_file_without_views_section_and_unknown_section_or_column_still_import(coll, tmp_path):
    coll.add_copy('1000-1', condition='used', completeness='complete')
    legacy = own_export.build(coll.db)['content']
    with _open_zip(legacy) as zf:
        assert 'views' not in json.loads(zf.read('manifest.json'))['sections']

    # Older export without views section imports cleanly.
    with closing(connect(_fresh_db(tmp_path, 'legacy'))) as db_legacy:
        applied, _ = _import_all(db_legacy, legacy)
        assert applied['counts']['copies'] == 1
        assert 'views' not in applied['counts']

    # Newer export with an unknown manifest section and extra column on a view row imports cleanly.
    saved_views.create(coll.db, 'Future view', query='Castle')
    with_view = own_export.build(coll.db)['content']

    def add_unknowns(name, data):
        if name == 'manifest.json':
            m = json.loads(data)
            m['sections'].append('future_section')
            return json.dumps(m).encode('utf-8')
        if name == 'data/saved_view.jsonl':
            rows = [json.loads(line) for line in data.decode('utf-8').splitlines() if line.strip()]
            for r in rows:
                r['future_column'] = 'ignored'
            return ('\n'.join(json.dumps(r) for r in rows) + '\n').encode('utf-8')
        return data

    patched = _repack(with_view, mutate=add_unknowns)
    with closing(connect(_fresh_db(tmp_path, 'future'))) as db_future:
        applied, _ = _import_all(db_future, patched)
        assert applied['counts']['views'] == 1
        assert saved_views.listing(db_future)[0]['name'] == 'Future view'


def test_duplicate_name_casefold_is_not_overwritten_and_listed_with_reason(coll, tmp_path):
    saved_views.create(coll.db, 'äpfel', query='New query', sort='year', direction='desc')
    saved_views.create(coll.db, 'Birnen', query='2070-1')
    built = own_export.build(coll.db, sections=['views'])

    with closing(connect(_fresh_db(tmp_path, 'dup'))) as db_target:
        existing_id = saved_views.create(db_target, 'Äpfel', query='Original query', sort='name', direction='asc')['id']

        planned = own_import.plan(db_target, built['content'])
        assert planned['counts']['saved_view']['new'] == 1
        assert planned['counts']['saved_view']['unresolved'] == 1
        skipped_row = planned['rows']['saved_view'][0]
        assert skipped_row['name'] == 'äpfel'
        assert skipped_row['status'] == 'unresolved'
        assert skipped_row['reason'] == saved_views.NAME_TAKEN

        applied = own_import.apply(db_target, planned['id'], queue=False)
        assert applied['counts']['views'] == 1
        assert applied['counts']['unresolved'] == 1

        # Existing view is untouched.
        kept = saved_views.get(db_target, existing_id)
        assert (kept['name'], kept['query'], kept['sort'], kept['direction']) == ('Äpfel', 'Original query', 'name', 'asc')
        assert {v['name'] for v in saved_views.listing(db_target)} == {'Äpfel', 'Birnen'}

    # Import page reports the skipped view with its reason.
    with closing(connect(_fresh_db(tmp_path, 'dup_page'))) as db_page:
        saved_views.create(db_page, 'Äpfel', query='Original query')
        job = import_page.create(db_page, 'brickwork_zip', 'export.zip', data=built['content'])
        preview = import_page.preview(db_page, job['id'])
        skipped_items = [item for item in preview['items'] if item['where'] == 'View' and item['name'] == 'äpfel']
        assert len(skipped_items) == 1
        assert skipped_items[0]['state'] == 'not imported'
        result = import_page.run(db_page, job['id'])
        assert '1 view not imported' in result['summary']
        assert f'äpfel · {saved_views.NAME_TAKEN}' in result['unresolved_lines']


def test_unmatched_targets_stay_as_filters_and_view_is_empty(coll, tmp_path):
    coll.add_copy('1000-1', condition='used', completeness='complete')
    saved_views.create(coll.db, 'Ghost storage', filters={'storage': 'null'})
    built = own_export.build(coll.db, sections=['views'])

    def replace_filters(name, data):
        if name == 'data/saved_view.jsonl':
            row = {
                'name': 'Missing targets',
                'query': '',
                'filters': {
                    'storage': 'Ghost Shelf',
                    'place': 'Ghost Shop',
                    'lot': 'Ghost Lot',
                    'flag': 'Ghost Flag',
                    'tag': 'Ghost Tag',
                },
                'sort': 'number',
                'direction': 'asc',
            }
            return (json.dumps(row) + '\n').encode('utf-8')
        return data

    patched = _repack(built['content'], mutate=replace_filters)
    with closing(connect(_fresh_db(tmp_path, 'unmatched'))) as db_target:
        tc = Coll(db_target)
        tc.add_copy('1000-1', condition='used', completeness='complete')
        applied, _ = _import_all(db_target, patched)
        assert applied['counts']['views'] == 1
        view = saved_views.listing(db_target)[0]
        assert view['name'] == 'Missing targets'
        assert view['filters'] == {
            'storage': 'Ghost Shelf',
            'place': 'Ghost Shop',
            'lot': 'Ghost Lot',
            'flag': 'Ghost Flag',
            'tag': 'Ghost Tag',
        }
        assert view['has_gone'] is True
        assert all(view['gone'].values())
        assert view['count'] == 0
        assert saved_views.sets(db_target, view['id']) == {'rows': [], 'count': 0}


def test_undo_import_archives_added_views_and_refuses_when_changed(coll, tmp_path):
    shelf = coll.storage('Shelf A')
    saved_views.create(coll.db, 'Undo me', query='Castle', filters={'storage': shelf})
    built = own_export.build(coll.db, sections=['views'])

    # Clean Undo archives the added view.
    with closing(connect(_fresh_db(tmp_path, 'undo_ok'))) as db_ok:
        applied, _ = _import_all(db_ok, built['content'])
        vid = _receipt(db_ok, applied['event_id'])['views'][0]
        assert [v['id'] for v in saved_views.listing(db_ok)] == [vid]

        own_import.undo(db_ok, applied['event_id'])
        assert saved_views.listing(db_ok) == []
        assert saved_views.get(db_ok, vid, include_archived=True)['archived_at'] is not None

    # Changed view refuses Undo with saved_views.UNDO_CHANGED.
    with closing(connect(_fresh_db(tmp_path, 'undo_refused'))) as db_changed:
        applied, _ = _import_all(db_changed, built['content'])
        vid = _receipt(db_changed, applied['event_id'])['views'][0]
        saved_views.rename(db_changed, vid, 'Changed name')

        with pytest.raises(ValueError) as exc:
            own_import.undo(db_changed, applied['event_id'])
        assert str(exc.value) == saved_views.UNDO_CHANGED
        assert saved_views.get(db_changed, vid)['name'] == 'Changed name'
        assert db_changed.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is None


def test_complete_export_offers_views_only_when_one_is_live(coll):
    choices_none = export_page.choices(coll.db, 'complete')
    assert [c['id'] for c in choices_none] == ['collection', 'places', 'flags', 'wishes']
    assert 'Views' not in [c['name'] for c in choices_none]
    assert 'views' not in [ident for ident, _ in export_page.complete_sections(coll.db)]

    vid = saved_views.create(coll.db, 'My sets', query='Castle')['id']
    choices_one = export_page.choices(coll.db, 'complete')
    assert [c['id'] for c in choices_one] == ['collection', 'places', 'flags', 'wishes', 'views']
    views_choice = choices_one[-1]
    assert views_choice['name'] == 'Views'
    assert views_choice['count'] == 1
    assert views_choice['count_text'] == '1'
    assert ('views', 'Views') in export_page.complete_sections(coll.db)

    built = export_page.build(coll.db, 'complete', ['collection', 'views'], 'zip')
    assert 'views' in built['sections']
    with _open_zip(built['content']) as zf:
        assert 'views' in json.loads(zf.read('manifest.json'))['sections']
        assert len(_jsonl(zf, 'data/saved_view.jsonl')) == 1

    # Archiving the only live view removes Views from Complete export again.
    saved_views.delete(coll.db, vid)
    choices_after = export_page.choices(coll.db, 'complete')
    assert [c['id'] for c in choices_after] == ['collection', 'places', 'flags', 'wishes']
    assert 'Views' not in [c['name'] for c in choices_after]
