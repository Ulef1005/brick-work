"""#524 own import plan: zip safety, classification, plan storage and CLI. Invented data."""
from contextlib import closing
import io
import json
from types import SimpleNamespace
import zipfile

import pytest

from brickwork.core import collection, errors, own_export, own_import, sync
import brickwork.core.undo as undo
from brickwork.core.connect import connect
from brickwork.web.cli import build_parser, main
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401


def _repack(content, *, mutate=None, extra=None, keep_counts=False):
    """Rewrite a zip archive with optional member edits or extra entries; the manifest counts follow the edited rows unless kept."""
    members = {}
    with zipfile.ZipFile(io.BytesIO(content)) as src:
        for info in src.infolist():
            data = src.read(info.filename)
            members[info.filename] = mutate(info.filename, data) if mutate else data
    members.update(extra or {})
    if not keep_counts and 'manifest.json' in members:
        manifest = json.loads(members['manifest.json'])
        for name, data in members.items():
            if name.startswith('data/') and name.endswith('.jsonl'):
                table = name[len('data/'):-len('.jsonl')]
                if table in (manifest.get('counts') or {}):
                    manifest['counts'][table] = len([line for line in data.splitlines() if line.strip()])
        members['manifest.json'] = json.dumps(manifest).encode('utf-8')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as dst:
        for name, data in members.items():
            dst.writestr(name, data)
    return buf.getvalue()


def test_same_install_all_here_and_plan_round_trip(coll, world):
    content = own_export.build(coll.db)['content']
    planned = own_import.plan(coll.db, content)
    assert planned['direction'] == 'brickwork_file'
    assert planned['source'] == 'file'
    assert list(planned['counts']) == list(own_import.WRITE_ORDER)
    for table, counts in planned['counts'].items():
        assert counts['new'] == 0
        assert counts['difference'] == 0
        assert counts['unresolved'] == 0
        assert counts['here'] == len(planned['tables'][table])
    loaded = sync.load_plan(coll.db, planned['id'], 'brickwork_file')
    assert loaded['id'] == planned['id']
    assert loaded['counts'] == planned['counts']
    assert loaded['tables']['copy'] == planned['tables']['copy']


def test_live_edit_and_archived_copy_report_difference(coll, world):
    content = own_export.build(coll.db)['content']
    coll.sql('UPDATE copy SET note=? WHERE id=?', ('Changed note', world.copy_a))
    edited = own_import.plan(coll.db, content, store=False)
    assert edited['counts']['copy']['difference'] == 1
    diff_row = [r for r in edited['rows']['copy'] if r['id'] == world.copy_a][0]
    assert diff_row['status'] == 'difference'
    assert diff_row['differs'] == ['note']

    # Archived rows are not live, so a matching id reports a difference on archived_at.
    coll.sql("UPDATE copy SET note='Flea market', archived_at='2026-11-01T00:00:00Z' WHERE id=?", (world.copy_a,))
    archived = own_import.plan(coll.db, content, store=False)
    assert archived['counts']['copy']['difference'] == 1
    arch_row = [r for r in archived['rows']['copy'] if r['id'] == world.copy_a][0]
    assert arch_row['status'] == 'difference'
    assert arch_row['differs'] == ['archived_at']


def test_empty_install_new_unresolved_local_and_line_unmatched(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def add_edge_cases(name, data):
        if name == 'data/stock.jsonl':
            rows = [json.loads(line) for line in data.decode('utf-8').splitlines() if line]
            rows.append({
                'id': 'stock-missing-cat', 'kind': 'part',
                'item': {'provider': 'rebrickable', 'namespace': 'parts', 'key': '999999', 'local': False, 'kind': 'part', 'name': 'Missing Part'},
                'color': {'provider': 'rebrickable', 'key': '4', 'name': 'Red'},
                'quantity': 1, 'condition': 'used', 'storage_id': None, 'lot_id': None, 'place_id': None,
                'purchase_date': None, 'purchase_price': None, 'purchase_currency': None, 'note': None,
                'missing': None, 'damaged': None, 'checked': None, 'list_source': None,
                'added_via': None, 'created_at': '2026-10-26T12:00:00Z', 'updated_at': '2026-10-26T12:00:00Z',
                'flags': [], 'lines': [],
            })
            return ('\n'.join(json.dumps(r) for r in rows) + '\n').encode('utf-8')
        if name == 'data/copy.jsonl':
            rows = [json.loads(line) for line in data.decode('utf-8').splitlines() if line]
            for r in rows:
                if r['id'] == world.copy_b:
                    r['lines']['parts'].append({
                        'item': {'provider': 'rebrickable', 'namespace': 'parts', 'key': '888888', 'local': False, 'kind': 'part', 'name': 'Ghost'},
                        'color': {'provider': 'rebrickable', 'key': '4', 'name': 'Red'},
                        'figure': None, 'quantity': 1, 'missing': 0, 'damaged': 0, 'checked': False, 'spare': False,
                    })
            rows.append({
                'id': 'copy-wrong-kind',
                'item': {'provider': 'rebrickable', 'namespace': 'parts', 'key': '3001', 'local': False, 'kind': 'part', 'name': 'Brick 2x4'},
                'list_source': 'rebrickable', 'condition': 'used', 'completeness': None, 'completeness_source': None,
                'storage_id': None, 'place_id': None, 'purchase_date': None, 'purchase_price': None,
                'purchase_currency': None, 'note': None, 'current_value': None, 'current_value_currency': None,
                'pinned': False, 'added_via': None, 'created_at': '2026-10-26T12:00:00Z', 'updated_at': '2026-10-26T12:00:00Z',
                'flags': [], 'lines': {'figures': [], 'parts': []},
            })
            return ('\n'.join(json.dumps(r) for r in rows) + '\n').encode('utf-8')
        return data

    patched = _repack(content, mutate=add_edge_cases)
    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    empty_path = make_pair(empty_dir, rich=True)
    with closing(connect(empty_path, read_only=True)) as db:
        planned = own_import.plan(db, patched, store=False)
    assert planned['counts']['storage']['new'] == 1
    assert planned['counts']['place']['new'] == 1
    assert planned['counts']['lot']['new'] == 1
    assert planned['counts']['wishlist']['here'] == 1
    assert planned['counts']['copy']['new'] == 3
    assert planned['counts']['copy']['unresolved'] == 1
    assert planned['counts']['copy']['lines_unmatched'] == 1
    assert planned['counts']['stock']['new'] == 4
    assert planned['counts']['stock']['unresolved'] == 4
    assert planned['counts']['wish']['new'] == 2
    stock_rows = {r['id']: r for r in planned['rows']['stock']}
    assert stock_rows[world.stock_local]['status'] == 'unresolved'
    assert stock_rows[world.stock_local]['reason'] == 'No number to find it by'
    assert stock_rows[world.stock_mystery]['status'] == 'unresolved'
    assert stock_rows[world.stock_mystery]['reason'] == 'No number to find it by'
    assert stock_rows['stock-missing-cat']['status'] == 'unresolved'
    assert '999999' in stock_rows['stock-missing-cat']['reason']
    copy_rows = {r['id']: r for r in planned['rows']['copy']}
    assert copy_rows['copy-wrong-kind']['status'] == 'unresolved'
    assert world.copy_b not in copy_rows


def test_zip_validation_errors(coll, world):
    valid = own_export.build(coll.db)['content']
    with pytest.raises(errors.ValidationFailed, match='not a Brick Work export file'):
        own_import.read_zip(b'not a zip archive')
    with pytest.raises(errors.ValidationFailed):
        own_import.read_zip(_repack(valid, extra={'extra.txt': b'hello'}))
    with pytest.raises(errors.ValidationFailed):
        own_import.read_zip(_repack(valid, extra={'../escape.jsonl': b'{}\n'}))

    def wrong_format(name, data):
        if name == 'manifest.json':
            m = json.loads(data)
            m['format'] = 'other-format'
            return json.dumps(m).encode('utf-8')
        return data

    with pytest.raises(errors.ValidationFailed, match='not a Brick Work export file'):
        own_import.read_zip(_repack(valid, mutate=wrong_format))

    def newer_version(name, data):
        if name == 'manifest.json':
            m = json.loads(data)
            m['format_version'] = own_export.FORMAT_VERSION + 1
            return json.dumps(m).encode('utf-8')
        return data

    with pytest.raises(errors.ValidationFailed, match='newer Brick Work'):
        own_import.read_zip(_repack(valid, mutate=newer_version))

    def bad_line(name, data):
        if name == 'data/copy.jsonl':
            return data + b'[1, 2, 3]\n'
        return data

    with pytest.raises(errors.ValidationFailed, match=r'data/copy\.jsonl line 4'):
        own_import.read_zip(_repack(valid, mutate=bad_line))

    places_only = own_export.build(coll.db, sections=['places'])['content']
    with pytest.raises(errors.ValidationFailed):
        own_import.plan(coll.db, places_only, sections=['collection'], store=False)


def test_cli_import_file_reads_without_writing(app4, coll, world, pair, tmp_path, capsys):
    target = tmp_path / 'export.zip'
    target.write_bytes(own_export.build(coll.db)['content'])
    before = {t: coll.db.execute(f'SELECT count(*) FROM main.{t}').fetchone()[0] for t in ('copy', 'stock', 'storage')}
    help_text = build_parser().format_help()
    assert 'with --apply it adds the new rows' in ' '.join(help_text.split())

    assert main(['import-file', str(target)]) == 0
    out = capsys.readouterr().out
    assert 'copy: 0 new, 3 here, 0 difference, 0 unresolved' in out
    assert 'storage: 0 new, 1 here, 0 difference, 0 unresolved' in out

    assert main(['import-file', str(target), '--json']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['counts']['copy']['here'] == 3
    assert 'tables' not in payload

    after = {t: coll.db.execute(f'SELECT count(*) FROM main.{t}').fetchone()[0] for t in ('copy', 'stock', 'storage')}
    assert after == before
    assert not list((pair.parent / 'data' / 'sync').glob('*.json'))

    bad = tmp_path / 'bad.zip'
    bad.write_bytes(b'not a zip')
    assert main(['import-file', str(bad)]) == 1
    assert 'This is not a Brick Work export file' in capsys.readouterr().err


def test_plan_refuses_a_missing_table_a_wrong_count_and_names_a_duplicate_or_impossible_row(coll, world):
    valid = own_export.build(coll.db)['content']
    with zipfile.ZipFile(io.BytesIO(valid)) as zf:
        names = zf.namelist()
    assert 'data/copy.jsonl' in names
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid)) as src, zipfile.ZipFile(buf, 'w') as dst:
        for info in src.infolist():
            if info.filename != 'data/copy.jsonl':
                dst.writestr(info.filename, src.read(info.filename))
    with pytest.raises(errors.ValidationFailed, match=r'missing data/copy\.jsonl'):
        own_import.plan(coll.db, buf.getvalue(), store=False)

    def cut(name, data):
        if name == 'data/copy.jsonl':
            return b''
        return data

    with pytest.raises(errors.ValidationFailed, match='the manifest says'):
        own_import.plan(coll.db, _repack(valid, mutate=cut, keep_counts=True), store=False)

    def twice(name, data):
        if name == 'data/stock.jsonl':
            return data + data
        return data

    def counts_follow(name, data):
        if name == 'manifest.json':
            m = json.loads(data)
            m['counts'].pop('stock', None)
            return json.dumps(m).encode('utf-8')
        return twice(name, data)

    planned = own_import.plan(coll.db, _repack(valid, mutate=counts_follow), store=False)
    assert planned['counts']['stock']['unresolved'] >= 1
    assert any(r.get('reason') == 'The same id twice in the file' for r in planned['rows']['stock'])
    assert own_import._value_problem('stock', {'kind': 'part', 'quantity': -1, 'color': {'key': 1}}) == 'Quantity must be a whole number'
    assert own_import._value_problem('stock', {'kind': 'part', 'quantity': 2, 'missing': 3, 'color': {'key': 1}}) == 'Missing is more than the quantity'
    assert own_import._value_problem('wish', {'kind': 'set', 'quantity': 1, 'color': {'key': 1}}) == 'Only a part has a colour'
    assert own_import._value_problem('copy', {'purchase_price': 5, 'purchase_currency': None}) == 'A price needs its currency'


def test_collection_only_export_skips_absent_place_and_storage_diffs(coll, world):
    coll.sql('UPDATE lot SET storage_id=?, place_id=?', (world.shelf, world.shop))
    coll.sql('UPDATE copy SET storage_id=?, place_id=?', (world.shelf, world.shop))
    coll.sql('UPDATE stock SET storage_id=?, place_id=?', (world.shelf, world.shop))
    content = own_export.build(coll.db, sections=['collection'])['content']

    planned = own_import.plan(coll.db, content, store=False)
    for table in ('lot', 'copy', 'stock'):
        assert planned['counts'][table]['difference'] == 0
        assert planned['counts'][table]['here'] == len(planned['tables'][table])
        assert all(r['status'] != 'difference' for r in planned['rows'][table])

    coll.sql('UPDATE copy SET note=? WHERE id=?', ('Changed note', world.copy_a))
    edited = own_import.plan(coll.db, content)
    assert edited['counts']['lot']['difference'] == 0
    assert edited['counts']['stock']['difference'] == 0
    assert edited['counts']['copy']['difference'] == 1
    diff_rows = [r for r in edited['rows']['copy'] if r['status'] == 'difference']
    assert len(diff_rows) == 1
    assert diff_rows[0]['id'] == world.copy_a
    assert diff_rows[0]['differs'] == ['note']

    applied = own_import.apply(coll.db, edited['id'], queue=False)
    assert applied['counts']['differences'] == 1
    assert applied['counts']['copies'] == 0
    live = coll.db.execute('SELECT storage_id, place_id, note FROM main.copy WHERE id=?', (world.copy_a,)).fetchone()
    assert live['storage_id'] == world.shelf
    assert live['place_id'] == world.shop
    assert live['note'] == 'Changed note'


def test_collection_only_import_of_a_places_and_collection_file_still_reports_storage_differences(coll, world):
    other = coll.storage('Bin Other', id='0000-other-shelf', type='Bin', parent_id=world.shelf)
    content = own_export.build(coll.db, sections=['places', 'collection'])['content']
    coll.sql('UPDATE copy SET storage_id=? WHERE id=?', (other, world.copy_a))
    planned = own_import.plan(coll.db, content, sections=['collection'], store=False)
    assert planned['counts']['copy']['difference'] == 1
    diff_rows = [r for r in planned['rows']['copy'] if r['id'] == world.copy_a]
    assert len(diff_rows) == 1
    assert diff_rows[0]['status'] == 'difference'
    assert 'storage_id' in diff_rows[0]['differs']


def _fresh_db(tmp_path):
    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    return make_pair(empty_dir, rich=True)


def _receipt(db, event_id):
    row = db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
    return json.loads(row[0])


def _edit_jsonl(data, edit):
    rows = [json.loads(line) for line in data.decode('utf-8').splitlines() if line]
    edit(rows)
    return ('\n'.join(json.dumps(r) for r in rows) + '\n').encode('utf-8')


def test_problem_rows_money_pairs(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_price'] = '-1.00'
                    elif r['id'] == world.copy_b:
                        r['current_value'] = '25.00'
            return _edit_jsonl(data, edit)
        if name == 'data/stock.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.stock_brick:
                        r['purchase_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        if name == 'data/wish.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.wish_part:
                        r['max_price_currency'] = 'eur'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-bad-price', 'name': 'Bad Lot', 'purchase_price': '-5', 'purchase_currency': 'EUR'}
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        copy_rows = {r['id']: r for r in planned['rows']['copy']}
        assert copy_rows[world.copy_a]['status'] == 'unresolved'
        assert copy_rows[world.copy_a]['reason'] == 'Price must be zero or more'
        assert world.copy_b not in copy_rows
        stock_rows = {r['id']: r for r in planned['rows']['stock']}
        assert stock_rows[world.stock_brick]['status'] == 'unresolved'
        assert stock_rows[world.stock_brick]['reason'] == 'A currency needs its price'
        wish_rows = {r['id']: r for r in planned['rows']['wish']}
        assert wish_rows[world.wish_part]['status'] == 'unresolved'
        assert wish_rows[world.wish_part]['reason'] == 'Currency must be 3 to 8 capital letters'
        lot_rows = {r['id']: r for r in planned['rows']['lot']}
        assert lot_rows['lot-bad-price']['status'] == 'unresolved'
        assert lot_rows['lot-bad-price']['reason'] == 'Price must be zero or more'

        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        assert applied['counts']['copies'] == 2
        assert applied['counts']['stock_lines'] == 3
        assert applied['counts']['wishes'] == 1
        assert applied['counts']['lots'] == 1


def test_problem_rows_currency_code(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_currency'] = 'EUROPEANX'
            return _edit_jsonl(data, edit)
        if name == 'data/stock.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.stock_brick:
                        r['purchase_price'] = '1.00'
                        r['purchase_currency'] = 'US'
            return _edit_jsonl(data, edit)
        if name == 'data/wish.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.wish_part:
                        r['max_price_boxed'] = '2.00'
                        r['max_price_boxed_currency'] = '123'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-lower-currency', 'name': 'Lower Currency Lot',
                 'purchase_price': '5.00', 'purchase_currency': 'eur'}
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        assert {r['id']: r for r in planned['rows']['copy']}[world.copy_a]['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['copy']}[world.copy_a]['reason'] == 'Currency must be 3 to 8 capital letters'
        assert {r['id']: r for r in planned['rows']['stock']}[world.stock_brick]['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['stock']}[world.stock_brick]['reason'] == 'Currency must be 3 to 8 capital letters'
        assert {r['id']: r for r in planned['rows']['wish']}[world.wish_part]['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['wish']}[world.wish_part]['reason'] == 'Currency must be 3 to 8 capital letters'
        assert {r['id']: r for r in planned['rows']['lot']}['lot-lower-currency']['reason'] == 'Currency must be 3 to 8 capital letters'

        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        assert applied['counts']['copies'] == 2
        assert applied['counts']['stock_lines'] == 3
        assert applied['counts']['wishes'] == 1


def test_problem_rows_purchase_date(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_date'] = '2026-02-30'
                    elif r['id'] == world.copy_b:
                        r['purchase_date'] = '2024-01-05T10:00:00Z'
            return _edit_jsonl(data, edit)
        if name == 'data/stock.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.stock_brick:
                        r['purchase_date'] = '2026-5-1'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-bad-date', 'name': 'Bad Date Lot', 'purchase_date': 'not-a-date'}
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        assert {r['id']: r for r in planned['rows']['copy']}[world.copy_a]['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['copy']}[world.copy_a]['reason'] == 'Purchase date is not a valid date'
        assert world.copy_b not in {r['id']: r for r in planned['rows']['copy']}
        assert {r['id']: r for r in planned['rows']['stock']}[world.stock_brick]['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['stock']}[world.stock_brick]['reason'] == 'Purchase date is not a valid date'
        assert {r['id']: r for r in planned['rows']['lot']}['lot-bad-date']['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['lot']}['lot-bad-date']['reason'] == 'Purchase date is not a valid date'

        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        copy_id = _receipt(db, applied['event_id'])['origin'][world.copy_b]
        assert db.execute('SELECT purchase_date FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0] == '2024-01-05T10:00:00Z'
        assert applied['counts']['copies'] == 2
        assert applied['counts']['stock_lines'] == 3
        assert applied['counts']['wishes'] == 2
        assert applied['counts']['lots'] == 1


def test_minus_zero_price_is_normalised(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_price'] = '-0'
                        r['purchase_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched)
        copy_rows = {r['id']: r for r in planned['rows']['copy']}
        assert world.copy_a not in copy_rows
        applied = own_import.apply(db, planned['id'], queue=False)
        assert applied['counts']['copies'] == 3
        copy_id = _receipt(db, applied['event_id'])['origin'][world.copy_a]
        assert db.execute('SELECT purchase_price FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0] == '0'


def test_lot_price_without_currency_imports_and_is_dropped(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-price-only', 'name': 'Price Only Lot',
                 'purchase_price': '5', 'purchase_currency': None}
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        assert 'lot-price-only' not in {r['id']: r for r in planned['rows']['lot']}
        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        lot_row = next(r for r in _receipt(db, applied['event_id'])['rows']['lot'] if r['id'] == 'lot-price-only')
        assert lot_row['purchase_price'] is None
        assert db.execute('SELECT purchase_price FROM main.lot WHERE id=?', (lot_row['id'],)).fetchone()[0] is None


def test_problem_rows_completeness(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['completeness'] = 'broken'
                    elif r['id'] == world.copy_b:
                        r['completeness_source'] = 'guessed'
            return _edit_jsonl(data, edit)
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        copy_rows = {r['id']: r for r in planned['rows']['copy']}
        assert copy_rows[world.copy_a]['status'] == 'unresolved'
        assert copy_rows[world.copy_a]['reason'] == 'Completeness must be sealed, complete or incomplete'
        assert copy_rows[world.copy_b]['status'] == 'unresolved'
        assert copy_rows[world.copy_b]['reason'] == 'Completeness source must be manual or derived'

        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        assert applied['counts']['copies'] == 1
        assert applied['counts']['stock_lines'] == 4
        assert applied['counts']['wishes'] == 2


def test_problem_rows_checked_by(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['checked_by'] = 'bricklink'
                    elif r['id'] == world.copy_b:
                        r['checked_by'] = 'rebrickable'
            return _edit_jsonl(data, edit)
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        copy_rows = {r['id']: r for r in planned['rows']['copy']}
        assert copy_rows[world.copy_a]['status'] == 'unresolved'
        assert copy_rows[world.copy_a]['reason'] == 'Checked by must be rebrickable'
        assert world.copy_b not in copy_rows

        saved = own_import.plan(db, patched)
        applied = own_import.apply(db, saved['id'], queue=False)
        assert applied['counts']['copies'] == 2
        assert applied['counts']['stock_lines'] == 4
        assert applied['counts']['wishes'] == 2


def test_undo_refused_when_imported_storage_renamed(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        storage_id = _receipt(db, applied['event_id'])['storages'][0]

        db.execute("UPDATE main.storage SET name='Renamed Shelf' WHERE id=?", (storage_id,))
        db.commit()
        with pytest.raises(ValueError, match='Something from this import has changed since · undo the later change first'):
            undo.undo_event(db, applied['event_id'])
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is None


def test_undo_succeeds_when_imported_storage_unchanged(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        storage_id = _receipt(db, applied['event_id'])['storages'][0]

        undo.undo_event(db, applied['event_id'])
        assert db.execute('SELECT archived_at FROM main.storage WHERE id=?', (storage_id,)).fetchone()[0] is not None


def test_undo_succeeds_when_imported_lot_was_archived(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        lot_id = _receipt(db, applied['event_id'])['rows']['lot'][0]['id']

        db.execute('UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=?',
                   ('2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z', lot_id))
        db.commit()
        undo.undo_event(db, applied['event_id'])
        assert db.execute('SELECT archived_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()[0] is not None


def test_undo_succeeds_on_old_style_receipt_without_rows(coll, world, tmp_path, monkeypatch):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        storage_id = _receipt(db, applied['event_id'])['storages'][0]

        db.execute("UPDATE main.storage SET name='Renamed Shelf' WHERE id=?", (storage_id,))
        db.commit()
        # main.event is append-only by trigger (event_no_update/event_no_delete),
        # so strip 'rows' from the receipt JSON when undo_receipt reads it.
        real_loads = json.loads

        def strip_rows(text, *args, **kwargs):
            data = real_loads(text, *args, **kwargs)
            if isinstance(data, dict) and data.get('source') == own_import.SOURCE:
                data.pop('rows', None)
            return data

        monkeypatch.setattr(own_import, 'json', SimpleNamespace(loads=strip_rows, dumps=json.dumps, JSONDecodeError=json.JSONDecodeError))
        undo.undo_event(db, applied['event_id'])
        assert db.execute('SELECT archived_at FROM main.storage WHERE id=?', (storage_id,)).fetchone()[0] is not None


def test_unbounded_and_non_canonical_prices_are_problem_rows(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    bad_prices = [
        ('lot-exp', '1e999999999'),
        ('lot-space', ' 5'),
        ('lot-arabic', '١٢'),
        ('lot-float', 12.5),
    ]

    def mutate(name, data):
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.extend(
                {**rows[0], 'id': row_id, 'name': row_id, 'purchase_price': price, 'purchase_currency': 'EUR'}
                for row_id, price in bad_prices
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)
        lot_rows = {r['id']: r for r in planned['rows']['lot']}
        for row_id, _ in bad_prices:
            assert lot_rows[row_id]['status'] == 'unresolved'
            assert lot_rows[row_id]['reason'] == 'Price must be zero or more'


def test_prices_are_normalised_when_stored(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_price'] = '12.50'
                        r['purchase_currency'] = 'EUR'
                        r['current_value'] = '025.00'
                        r['current_value_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        if name == 'data/stock.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.stock_brick:
                        r['purchase_price'] = 12
                        r['purchase_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-leading-zero', 'name': 'Leading Zero Lot',
                 'purchase_price': '012.50', 'purchase_currency': 'EUR'}
            ))
        if name == 'data/wish.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.wish_part:
                        r['max_price'] = '005.50'
                        r['max_price_currency'] = 'EUR'
            return _edit_jsonl(data, edit)
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched)
        applied = own_import.apply(db, planned['id'], queue=False)
        origin_map = _receipt(db, applied['event_id'])['origin']
        copy_row = db.execute('SELECT purchase_price, current_value FROM main.copy WHERE id=?', (origin_map[world.copy_a],)).fetchone()
        assert copy_row['purchase_price'] == collection._price('12.50')
        assert copy_row['current_value'] == collection._price('025.00')
        stock_price = db.execute('SELECT purchase_price FROM main.stock WHERE id=?', (origin_map[world.stock_brick],)).fetchone()[0]
        assert stock_price == collection._price(12)
        lot_price = db.execute('SELECT purchase_price FROM main.lot WHERE id=?', ('lot-leading-zero',)).fetchone()[0]
        assert lot_price == collection._price('012.50')
        wish_price = db.execute('SELECT max_price FROM main.wish WHERE id=?', (origin_map[world.wish_part],)).fetchone()[0]
        assert wish_price == collection._price('005.50')


def test_compact_and_week_dates_are_problem_rows(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            def edit(rows):
                for r in rows:
                    if r['id'] == world.copy_a:
                        r['purchase_date'] = '20240105'
                    elif r['id'] == world.copy_b:
                        r['purchase_date'] = '2024-01-05T10:00:00Z'
            return _edit_jsonl(data, edit)
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append(
                {**rows[0], 'id': 'lot-week-date', 'name': 'Week Date Lot', 'purchase_date': '2024-W01-1'}
            ))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched)
        copy_rows = {r['id']: r for r in planned['rows']['copy']}
        assert world.copy_a not in copy_rows
        assert world.copy_b not in copy_rows
        assert {r['id']: r for r in planned['rows']['lot']}['lot-week-date']['status'] == 'unresolved'
        assert {r['id']: r for r in planned['rows']['lot']}['lot-week-date']['reason'] == 'Purchase date is not a valid date'
        applied = own_import.apply(db, planned['id'], queue=False)
        origin_map = _receipt(db, applied['event_id'])['origin']
        assert db.execute('SELECT purchase_date FROM main.copy WHERE id=?', (origin_map[world.copy_a],)).fetchone()[0] == '2024-01-05'
        assert db.execute('SELECT purchase_date FROM main.copy WHERE id=?', (origin_map[world.copy_b],)).fetchone()[0] == '2024-01-05T10:00:00Z'


def test_replan_after_lot_orphan_money_pair_reports_here(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/lot.jsonl':
            return _edit_jsonl(data, lambda rows: rows.extend([
                {**rows[0], 'id': 'lot-orphan-price', 'name': 'Orphan Price', 'purchase_price': '5', 'purchase_currency': None},
                {**rows[0], 'id': 'lot-orphan-curr', 'name': 'Orphan Currency', 'purchase_price': None, 'purchase_currency': 'EUR'},
            ]))
        return data

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched)
        own_import.apply(db, planned['id'], queue=False)
        replan = own_import.plan(db, patched, store=False)
        assert replan['counts']['lot']['difference'] == 0
        lot_rows = {r['id']: r for r in replan['rows']['lot']}
        assert lot_rows['lot-orphan-price']['status'] == 'here'
        assert lot_rows['lot-orphan-curr']['status'] == 'here'


def test_undo_after_archiving_lot_via_collection_save_keeps_timestamps(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        lot_id = _receipt(db, applied['event_id'])['rows']['lot'][0]['id']

        collection.save(db, 'lot', [lot_id], {}, archive=True)
        before = db.execute('SELECT archived_at, updated_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()
        assert before['archived_at'] is not None

        undo.undo_event(db, applied['event_id'])
        after = db.execute('SELECT archived_at, updated_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()
        assert after['archived_at'] == before['archived_at']
        assert after['updated_at'] == before['updated_at']


def test_undo_refused_when_live_imported_lot_updated_at_changed(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        lot_id = _receipt(db, applied['event_id'])['rows']['lot'][0]['id']

        db.execute("UPDATE main.lot SET updated_at='2099-01-01T00:00:00Z' WHERE id=?", (lot_id,))
        db.commit()
        with pytest.raises(ValueError, match=own_import.CHANGED_ERROR):
            undo.undo_event(db, applied['event_id'])
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is None


def test_print_import_plan_caps_issues_at_twenty_with_remainder(capsys):
    from brickwork.web.cli import _print_import_plan

    rows = [
        {'id': f'lot-{i}', 'name': f'Lot {i}', 'status': 'unresolved', 'reason': 'No number to find it by'}
        for i in range(1, 24)
    ]
    result = {
        'counts': {'lot': {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 23}},
        'rows': {'lot': rows},
    }
    _print_import_plan(result)
    lines = capsys.readouterr().out.splitlines()
    issue_lines = [line for line in lines if line.startswith('  unresolved lot ')]
    assert len(issue_lines) == 20
    assert issue_lines[0] == '  unresolved lot Lot 1: No number to find it by'
    assert issue_lines[-1] == '  unresolved lot Lot 20: No number to find it by'
    assert lines[-1] == '  and 3 more'

    exact = {
        'counts': {'lot': {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 20}},
        'rows': {'lot': rows[:20]},
    }
    _print_import_plan(exact)
    exact_lines = capsys.readouterr().out.splitlines()
    assert len([line for line in exact_lines if line.startswith('  unresolved lot ')]) == 20
    assert not any(' more' in line for line in exact_lines)


def test_1652_stand_in_list_rejects_falsy_non_lists():
    for v in (False, 0, '', 'x', {}):
        assert own_import._stand_in_list({'substitutes': v}) == ([], 1)
    assert own_import._stand_in_list({}) == ([], 0)
    assert own_import._stand_in_list({'substitutes': None}) == ([], 0)
    assert own_import._stand_in_list({'substitutes': []}) == ([], 0)
    subs = [{'quantity': 1}]
    got, bad = own_import._stand_in_list({'substitutes': subs})
    assert got is subs and bad == 0
