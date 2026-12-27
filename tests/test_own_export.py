"""#524 own export: zip builder, API v2 route and CLI command. Invented data."""
import hashlib
import io
import re
from pathlib import Path
import json
import zipfile

import pytest

from brickwork.core import errors, own_export, tokens
from brickwork.store4 import origins
from brickwork.web import custom_set_views
from brickwork.web.cli import main
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401

FORBIDDEN_COPY_KEYS = {
    'inventory_source', 'inventory_version', 'fetched_inventory_id', 'inventory_digest',
    'inventory_pending', 'pending_job_id', 'materialised_at', 'item_id',
}
ITEM_REF_KEYS = {'provider', 'namespace', 'key', 'local', 'kind', 'name'}
COLOR_REF_KEYS = {'provider', 'key', 'name'}


def _open(content):
    return zipfile.ZipFile(io.BytesIO(content))


def _jsonl(archive, name):
    text = archive.read(name).decode('utf-8')
    return [json.loads(line) for line in text.splitlines() if line]


OWN_MODEL_KEYS = {'item', 'name', 'builder', 'licence', 'link', 'file_name'}


def _own_checksum(ident):
    return hashlib.sha256(ident.encode()).hexdigest()


def add_own_model(coll, copy_id, ident, *, title='Watchtower', position=0, removed_at=None, file_name='tower.ldr'):
    """Insert one own set_model row, with a stored path and checksum, for the set of a copy."""
    item_id = coll.db.execute('SELECT item_id FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]
    checksum = _own_checksum(ident)
    row = {
        'item_id': item_id, 'origin': 'own', 'omr_file': f'own/{checksum}', 'title': title, 'author': 'A. Builder', 'licence': 'CC BY 4.0',
        'link': 'https://example.invalid/tower', 'file_name': file_name, 'position': position, 'removed_at': removed_at,
        'flags': '["alternate"]', 'state': 'pending', 'source_path': f'data/models/own/{checksum}.ldr', 'fetched_at': '2026-12-01T00:00:00.000Z',
    }
    coll.sql(f"INSERT INTO set_model({', '.join(row)}) VALUES({', '.join('?' * len(row))})", tuple(row.values()))


def _shape(built):
    with _open(built['content']) as zf:
        return sorted(zf.namelist()), json.loads(zf.read('manifest.json'))['counts']


def test_no_live_own_model_leaves_members_and_counts_as_before(coll, world, read):
    with read() as db:
        before = _shape(own_export.build(db))
    add_own_model(coll, world.copy_a, 'own-removed', removed_at='2026-12-02T00:00:00.000Z')
    with read() as db:
        after = _shape(own_export.build(db))
    assert after == before
    assert 'data/set_model.jsonl' not in after[0] and 'set_model' not in after[1]


def test_live_own_models_are_named_without_their_files(coll, world, read):
    add_own_model(coll, world.copy_a, 'own-2', title='Gatehouse', position=2, file_name='gate.mpd')
    add_own_model(coll, world.copy_a, 'own-1', title='Watchtower', position=1)
    add_own_model(coll, world.copy_a, 'own-gone', title='Gone', removed_at='2026-12-02T00:00:00.000Z')
    with read() as db:
        built = own_export.build(db)
        other = own_export.build(db, sections=['places', 'flags', 'wishes'])
    assert built['counts']['set_model'] == 2
    with _open(built['content']) as zf:
        raw = zf.read('data/set_model.jsonl').decode('utf-8')
        rows = _jsonl(zf, 'data/set_model.jsonl')
    assert [r['name'] for r in rows] == ['Watchtower', 'Gatehouse']
    assert all(set(r) == OWN_MODEL_KEYS and set(r['item']) == ITEM_REF_KEYS for r in rows)
    assert rows[0]['builder'] == 'A. Builder' and rows[0]['file_name'] == 'tower.ldr' and rows[0]['item']['key'] == '1000-1'
    assert 'data/models' not in raw
    assert _own_checksum('own-1') not in raw and _own_checksum('own-2') not in raw
    assert 'set_model' not in other['counts']
    with _open(other['content']) as zf:
        assert 'data/set_model.jsonl' not in zf.namelist()


def test_credential_in_an_own_model_name_refuses_export(coll, world, read, monkeypatch):
    secret = ''.join(('synthetic', '-export-', 'value-0004'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    add_own_model(coll, world.copy_a, 'own-leak', title=f'Tower {secret}')
    with read() as db:
        with pytest.raises(errors.Conflict, match='Export contains credential material'):
            own_export.build(db, sections=['collection'])


def test_build_manifest_tables_lines_and_refs(coll, world, read):
    child = coll.storage('Bin A', id='0000-child', type='Bin', parent_id=world.shelf)
    archived_copy = coll.add_copy('1000-2')
    coll.sql("UPDATE copy SET archived_at='2026-10-27T00:00:00.000Z' WHERE id=?", (archived_copy,))
    coll.retire_line(world.copy_b, '3023', '15')
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (world.copy_c,))
    with read() as db:
        built = own_export.build(db)
        schema = db.execute("SELECT value FROM main.meta WHERE key='schema_version'").fetchone()[0]
    expected_members = {
        'manifest.json', 'data/storage.jsonl', 'data/place.jsonl', 'data/flag.jsonl',
        'data/lot.jsonl', 'data/copy.jsonl', 'data/stock.jsonl', 'data/wishlist.jsonl', 'data/wish.jsonl',
    }
    with _open(built['content']) as zf:
        assert set(zf.namelist()) == expected_members
        manifest = json.loads(zf.read('manifest.json'))
        assert manifest['format'] == 'brickwork-export' and manifest['format_version'] == 1
        assert manifest['schema'] == schema and manifest['created_at'].endswith('Z')
        assert manifest['sections'] == ['places', 'flags', 'collection', 'wishes']
        assert manifest['counts'] == built['counts']
        storages = _jsonl(zf, 'data/storage.jsonl')
        ids = [r['id'] for r in storages]
        assert ids.index(world.shelf) < ids.index(child)
        assert all('short_id' not in r for r in storages)
        flags = _jsonl(zf, 'data/flag.jsonl')
        assert {r['name'] for r in flags} == {'collection', 'Set is checked'}
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
        assert archived_copy not in copies
        copy_a = copies[world.copy_a]
        assert FORBIDDEN_COPY_KEYS.isdisjoint(copy_a)
        assert copy_a['list_source'] == 'rebrickable'
        assert [copies[i]['build_state'] for i in (world.copy_a, world.copy_b, world.copy_c)] == [None, None, 'built']      # #1819: copy B is sealed
        assert copies[world.copy_b]['completeness'] == 'sealed'
        assert set(copy_a['item']) == ITEM_REF_KEYS and copy_a['item']['key'] == '1000-1'
        assert copy_a['flags'] == ['Set is checked', 'collection']
        figs, parts = copy_a['lines']['figures'], copy_a['lines']['parts']
        assert len(figs) == 1 and set(figs[0]['item']) == ITEM_REF_KEYS and figs[0]['item']['key'] == 'fig-000004'
        assert all('id' not in line and 'item_id' not in line for line in figs)
        assert all(set(line['item']) == ITEM_REF_KEYS and set(line['color']) == COLOR_REF_KEYS for line in parts)
        assert all('id' not in line and 'item_id' not in line and 'color_id' not in line for line in parts)
        assert any(line['item']['key'] == '3001' and line['missing'] == 1 and not line['spare'] for line in parts)
        assert any(line['item']['key'] == '3023' and line['spare'] for line in parts)
        assert not any(line['item']['key'] == '3023' and line['color']['key'] == '15' for line in copies[world.copy_b]['lines']['parts'])
        stocks = {r['id']: r for r in _jsonl(zf, 'data/stock.jsonl')}
        assert stocks[world.stock_local]['item']['key'] and stocks[world.stock_local]['item']['local'] is True
        assert stocks[world.stock_local]['item']['name'] == 'Only on BrickLink'
        assert stocks[world.stock_mystery]['item']['key'] is None
        assert stocks[world.stock_mystery]['item']['kind'] == 'gear'
        assert all('inventory_source' not in s and 'item_id' not in s for s in stocks.values())
        assert all('id' not in line and 'item_id' not in line for line in stocks[world.stock_figure]['lines'])


def test_sections_filter_and_unknown_section(coll, world, read):
    with read() as db:
        built = own_export.build(db, sections=['places'])
        with pytest.raises(errors.ValidationFailed):
            own_export.build(db, sections=['nope'])
    assert built['sections'] == ['places']
    with _open(built['content']) as zf:
        assert set(zf.namelist()) == {'manifest.json', 'data/storage.jsonl', 'data/place.jsonl'}
        assert 'data/copy.jsonl' not in zf.namelist()


def test_note_redacts_stored_credential(coll, world, read, monkeypatch):
    secret = 'synthetic-env-credential-value'
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    coll.sql('UPDATE copy SET note=? WHERE id=?', (f'api {secret} note', world.copy_a))
    with read() as db:
        built = own_export.build(db, sections=['collection'])
    with _open(built['content']) as zf:
        raw = zf.read('data/copy.jsonl').decode('utf-8')
        assert secret not in raw
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
        assert copies[world.copy_a]['note'] == 'api [set] note'


def test_storage_name_with_credential_refuses_export(coll, world, read, monkeypatch):
    secret = ''.join(('synthetic', '-export-', 'value-0001'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    coll.storage(f'Bin {secret}', id='0000-leak', type='Bin', parent_id=world.shelf)
    with read() as db:
        with pytest.raises(errors.Conflict, match='Export contains credential material'):
            own_export.build(db, sections=['places'])


def test_checked_by_with_credential_refuses_export(coll, world, read, monkeypatch):
    secret = ''.join(('synthetic', '-export-', 'value-0001'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    real = own_export._copy_rows
    def leaky(db, items, colors, secrets):
        rows = real(db, items, colors, secrets)
        for row in rows:
            row['checked_by'] = secret
        return rows
    monkeypatch.setattr(own_export, '_copy_rows', leaky)
    with read() as db:
        with pytest.raises(errors.Conflict, match='Export contains credential material'):
            own_export.build(db, sections=['collection'])


def test_note_with_credential_still_exports_redacted(coll, world, read, monkeypatch):
    secret = ''.join(('synthetic', '-export-', 'value-0001'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    coll.sql('UPDATE copy SET note=? WHERE id=?', (f'api {secret} note', world.copy_a))
    with read() as db:
        built = own_export.build(db, sections=['collection'])
    with _open(built['content']) as zf:
        raw = zf.read('data/copy.jsonl').decode('utf-8')
        assert secret not in raw
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
        assert copies[world.copy_a]['note'] == 'api [set] note'


def test_export_succeeds_when_password_matches_manifest_format(coll, world, read, monkeypatch):
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'brickwork')
    with read() as db:
        built = own_export.build(db, sections=['places', 'collection'])
    with _open(built['content']) as zf:
        manifest = json.loads(zf.read('manifest.json'))
    assert manifest['format'] == 'brickwork-export'


def test_secret_matching_json_key_word_does_not_refuse_export(coll, world, read, monkeypatch):
    secret = ''.join(('purch', 'ase_price'))
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    with read() as db:
        assert secret in own_export.known_secrets(db)
    with read() as db:
        built = own_export.build(db, sections=['places', 'collection'])
    with _open(built['content']) as zf:
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
    assert secret in copies[world.copy_a]
    assert copies[world.copy_a][secret] == '12.50'


def test_system_vocabulary_password_does_not_refuse_added_via_copy(coll, world, read, monkeypatch):
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'brickwork')
    with origins.adding('brickwork_export'):
        copy_id = coll.add_copy('1000-2')
    with read() as db:
        built = own_export.build(db, sections=['collection'])
    with _open(built['content']) as zf:
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
    assert copy_id in copies
    assert copies[copy_id]['added_via'] == 'brickwork_export'


def test_system_vocabulary_password_does_not_refuse_list_source_export(coll, world, read, monkeypatch):
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'rebrickable')
    with read() as db:
        built = own_export.build(db, sections=['places', 'collection'])
    with _open(built['content']) as zf:
        manifest = json.loads(zf.read('manifest.json'))
    assert manifest['format'] == 'brickwork-export'


def test_a_password_that_is_a_build_state_does_not_refuse_the_export(coll, world, read, monkeypatch):
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', 'in_progress')
    copy_id = coll.add_copy('1000-1', completeness='complete', build_state='in_progress')
    with read() as db:
        built = own_export.build(db, sections=['collection'])
    with _open(built['content']) as zf:
        rows = [json.loads(line) for line in zf.read('data/copy.jsonl').splitlines()]
    assert next(r for r in rows if r['id'] == copy_id)['build_state'] == 'in_progress'


def test_secret_inside_non_vocabulary_string_still_refuses(coll, world, read, monkeypatch):
    secret = ''.join(('brick', 'work'))
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', secret)
    suffix = ''.join(('stash-', '0002'))
    coll.storage(f'Bin {secret}-{suffix}', id='0000-non-vocab', type='Bin', parent_id=world.shelf)
    with read() as db:
        with pytest.raises(errors.Conflict, match='Export contains credential material'):
            own_export.build(db, sections=['places'])


@pytest.mark.parametrize('column', ['added_via', 'list_source', 'build_state'])
def test_secret_in_off_list_value_of_exempt_column_still_refuses(coll, world, read, monkeypatch, column):
    secret = ''.join(('brick', 'work'))
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', secret)
    real = own_export._copy_rows
    def odd(db, items, colors, secrets):
        rows = real(db, items, colors, secrets)
        for row in rows:
            row[column] = secret + '_export2'           # not a member of the column's list: scanned as usual
        return rows
    monkeypatch.setattr(own_export, '_copy_rows', odd)
    with read() as db:
        with pytest.raises(errors.Conflict, match='Export contains credential material'):
            own_export.build(db, sections=['collection'])


def test_exempt_lists_match_the_schema():
    sql = (Path(own_export.__file__).parents[1] / 'store4' / 'brickwork.sql').read_text()
    def listed(column):
        found = set()
        for values in re.findall(column + r" TEXT[^,]*?CHECK\(" + column + r"(?: IS NULL OR " + column + r")? IN \(([^)]*)\)", sql):
            found |= set(re.findall(r"'([^']*)'", values))
        return found
    assert listed('inventory_source') == own_export.LIST_SOURCES
    assert listed('born_provider') == own_export.PROVIDERS
    assert listed('build_state') == own_export.BUILD_STATES


@pytest.mark.parametrize('table, column, exempt', [
    ('custom_item_line', 'state', own_export.LINE_STATES),
    ('custom_item_version', 'made_from', own_export.MADE_FROM),
])
def test_exempt_custom_set_lists_match_the_schema(coll, table, column, exempt):
    sql = coll.db.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    check = rf'CHECK\s*\(\s*(?:{column}\s+IS\s+NULL\s+OR\s+)?{column}\s+IN\s*\(([^)]*)\)'       # `state` is a column of other tables too
    assert {value for values in re.findall(check, sql) for value in re.findall(r"'([^']*)'", values)} == exempt


def test_exempt_raw_providers_match_the_column_comment():
    sql = (Path(own_export.__file__).parents[1] / 'store4' / 'custom_items.sql').read_text()     # no CHECK: the code checks them
    words = re.search(r'\braw_provider TEXT NOT NULL,\s*--\s*(.+?), checked by the code', sql)[1]
    assert set(re.split(r',\s*|\s+or\s+', words)) == own_export.RAW_PROVIDERS


def test_exempt_parts_formats_match_the_formats_of_the_page():
    assert set(custom_set_views._FORMATS) == own_export.PARTS_FORMATS


def test_env_with_lone_surrogate_does_not_fail_export(coll, world, read, monkeypatch):
    secret = 'abcdefgh' + '\udcff' + 'ijk'
    try:
        monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    except (ValueError, OSError):
        pytest.skip('environment rejects a lone surrogate')
    with read() as db:
        built = own_export.build(db, sections=['places', 'collection'])
    with _open(built['content']) as zf:
        manifest = json.loads(zf.read('manifest.json'))
    assert manifest['format'] == 'brickwork-export'


def test_api_route_and_cli(app4, coll, world, tmp_path, capsys):
    secret = tokens.create(coll.db, 'x', ['read'])[0]['secret']
    api = app4.test_client()
    headers = {'Authorization': f'Bearer {secret}'}
    ok = api.get('/api/v2/export/brickwork.zip', headers=headers)
    assert ok.status_code == 200 and ok.mimetype == 'application/zip'
    assert ok.headers['Content-Disposition'].startswith('attachment; filename=brickwork-export-')
    with _open(ok.data) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        assert int(ok.headers['X-Brickwork-Exported']) == sum(manifest['counts'].values())
    assert api.get('/api/v2/export/brickwork.zip?sections=nope', headers=headers).status_code == 422
    assert main(['export-all']) == 1
    assert 'Give --output FILE' in capsys.readouterr().err
    target = tmp_path / 'export.zip'
    assert main(['export-all', '--output', str(target)]) == 0
    summary = json.loads(capsys.readouterr().err)
    assert target.is_file() and summary['counts'] == manifest['counts']
    with _open(target.read_bytes()) as zf:
        assert 'data/copy.jsonl' in zf.namelist()


def test_export_route_refuses_credential_with_409(app4, coll, world, monkeypatch):
    token = tokens.create(coll.db, 'x', ['read'])[0]['secret']
    secret = ''.join(('synthetic', '-export-', 'value-0003'))  # built at runtime: a literal trips gitleaks
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', secret)
    coll.storage(f'Bin {secret}', id='0000-leak-route', type='Bin', parent_id=world.shelf)
    api = app4.test_client()
    headers = {'Authorization': f'Bearer {token}'}
    assert api.get('/api/v2/export/brickwork.zip', headers=headers).status_code == 409


def test_a_reference_to_an_archived_parent_is_written_as_null_and_the_wishlist_has_no_bricklink_id(app4, coll, world):
    lot = coll.db.execute('SELECT lot_id FROM stock WHERE lot_id IS NOT NULL LIMIT 1').fetchone()
    assert lot is not None
    coll.sql('UPDATE lot SET archived_at=? WHERE id=?', ('2026-11-01T00:00:00Z', lot[0]))
    data = own_export.build(coll.db, 'collection')
    with zipfile.ZipFile(io.BytesIO(data['content'])) as zf:
        assert all(r['lot_id'] != lot[0] for r in _jsonl(zf, 'data/stock.jsonl'))
    wishes = own_export.build(coll.db, 'wishes')
    with zipfile.ZipFile(io.BytesIO(wishes['content'])) as zf:
        assert all('bricklink_id' not in r for r in _jsonl(zf, 'data/wishlist.jsonl'))


def test_a_section_left_out_leaves_no_dangling_ids_and_a_parent_loop_is_cut(app4, coll, world):
    data = own_export.build(coll.db, 'collection')
    with zipfile.ZipFile(io.BytesIO(data['content'])) as zf:
        assert all(r.get('storage_id') is None and r.get('place_id') is None for r in _jsonl(zf, 'data/copy.jsonl'))
        assert all(r.get('storage_id') is None and r.get('place_id') is None for r in _jsonl(zf, 'data/stock.jsonl'))
    coll.sql('UPDATE storage SET parent_id=? WHERE id=?', (world.shelf, world.shelf))
    again = own_export.build(coll.db, 'places')
    with zipfile.ZipFile(io.BytesIO(again['content'])) as zf:
        rows = {r['id']: r for r in _jsonl(zf, 'data/storage.jsonl')}
    assert rows[world.shelf]['parent_id'] is None


def test_parent_loop_breaks_only_cycle_row_not_descendant(coll, world, read):
    a = coll.storage('Loop A', id='A-loop', type='Shelf')
    b = coll.storage('Loop B', id='B-loop', type='Shelf', parent_id=a)
    c = coll.storage('Child C', id='0000-c', type='Bin', parent_id=a)
    coll.sql('UPDATE storage SET parent_id=? WHERE id=?', (b, a))
    with read() as db:
        built = own_export.build(db, sections=['places'])
    with _open(built['content']) as zf:
        storages = _jsonl(zf, 'data/storage.jsonl')
    by_id = {r['id']: r for r in storages}
    order = {r['id']: idx for idx, r in enumerate(storages)}
    assert by_id[c]['parent_id'] == a
    assert sum(1 for row_id in (a, b, c) if by_id[row_id]['parent_id'] is None) == 1
    assert all(order[r['parent_id']] < order[r['id']] for r in storages if r['parent_id'] is not None)


def test_export_nests_stand_ins(coll, world, read):
    lines = coll.db.execute(
        '''SELECT cp.id, cp.item_id, cp.color_id, cp.is_spare
           FROM main.copy_part cp
           WHERE cp.copy_id=? AND cp.retired_at IS NULL AND cp.copy_figure_id IS NULL
           ORDER BY cp.id''',
        (world.copy_a,),
    ).fetchall()
    distinct, seen = [], set()
    for row in lines:
        key = (row['item_id'], row['color_id'], row['is_spare'])
        if key not in seen:
            seen.add(key)
            distinct.append(row)
    assert len(distinct) >= 2
    line_a, line_b = distinct[0], distinct[1]
    color_b = coll.db.execute(
        'SELECT id, name, born_provider, born_key FROM main.color WHERE id!=? ORDER BY id LIMIT 1',
        (line_a['color_id'],),
    ).fetchone()
    assert color_b is not None
    coll.sql(
        'INSERT INTO copy_part_substitute (copy_part_id, item_id, color_id, quantity) VALUES (?, ?, ?, ?)',
        (line_a['id'], line_a['item_id'], color_b['id'], 1),
    )
    def item_ref(item_id):
        r = coll.db.execute(
            'SELECT origin, kind, name, born_provider, born_namespace, born_key FROM main.item WHERE id=?',
            (item_id,),
        ).fetchone()
        return {
            'provider': r['born_provider'], 'namespace': r['born_namespace'], 'key': r['born_key'],
            'local': r['origin'] == 'local', 'kind': r['kind'], 'name': r['name'],
        }
    def color_ref(color_id):
        r = coll.db.execute('SELECT name, born_provider, born_key FROM main.color WHERE id=?', (color_id,)).fetchone()
        return {'provider': r['born_provider'], 'key': r['born_key'], 'name': r['name']}
    with read() as db:
        built = own_export.build(db, sections=['collection'])
    with _open(built['content']) as zf:
        copies = {r['id']: r for r in _jsonl(zf, 'data/copy.jsonl')}
    parts = copies[world.copy_a]['lines']['parts']
    part_a = next(p for p in parts if p['figure'] is None and p['item'] == item_ref(line_a['item_id']) and p['color'] == color_ref(line_a['color_id']) and p['spare'] == bool(line_a['is_spare']))
    part_b = next(p for p in parts if p['figure'] is None and p['item'] == item_ref(line_b['item_id']) and p['color'] == color_ref(line_b['color_id']) and p['spare'] == bool(line_b['is_spare']))
    assert set(part_a['item']) == ITEM_REF_KEYS
    assert part_a['substitutes'] == [{'item': part_a['item'], 'color': color_ref(color_b['id']), 'quantity': 1}]
    assert set(part_a['substitutes'][0]['color']) == COLOR_REF_KEYS
    assert part_b['substitutes'] == []
