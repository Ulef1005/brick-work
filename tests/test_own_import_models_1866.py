"""#1866 a set's own models in the complete export's import: listed for the person, never written. Invented data."""
from contextlib import closing
import io
import json
import zipfile

import pytest

from brickwork.core import errors, import_page, own_export, own_import, undo
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401
from tests.test_own_export import add_own_model
from tests.test_own_import import _fresh_db, _repack

MEMBER = 'data/set_model.jsonl'
REASON = "The file is not in the export. Add it again on the set's page."


def _entry(**changes):
    entry = {
        'item': {'provider': 'rebrickable', 'namespace': 'sets', 'key': '1000-1', 'local': False, 'kind': 'set', 'name': 'Invented set'},
        'name': 'Watchtower', 'builder': None, 'licence': None, 'link': None, 'file_name': 'tower.ldr',
    }
    entry.update(changes)
    return entry


def _lines(*entries):
    return ''.join(json.dumps(e) + '\n' for e in entries).encode('utf-8')


def _with_models(coll, world, count=2):
    for number in range(1, count + 1):
        add_own_model(coll, world.copy_a, f'own-{number:02}', title=f'Tower {number:02}', position=number)
    return own_export.build(coll.db)['content']


def _without_member(content, count=None):
    """The zip without the own-model member; `count` replaces what the manifest declares for it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as src, zipfile.ZipFile(buf, 'w') as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == MEMBER:
                continue
            if info.filename == 'manifest.json' and count is not None:
                manifest = json.loads(data)
                manifest['counts']['set_model'] = count
                data = json.dumps(manifest).encode('utf-8')
            dst.writestr(info.filename, data)
    return buf.getvalue()


def _state(db, path):
    """The set_model and item rows and the files of the models folder."""
    tables = {t: sorted(repr(tuple(r)) for r in db.execute(f'SELECT * FROM main.{t}')) for t in ('set_model', 'item')}
    folder = path.parent / 'data' / 'models'
    files = sorted((str(p.relative_to(folder)), p.read_bytes()) for p in folder.rglob('*') if p.is_file()) if folder.exists() else []
    return tables, files


def _plans(path):
    return list((path.parent / 'data' / 'sync').glob('*.json'))


def test_plan_lists_every_own_model_with_label_and_reason(coll, world):
    content = _with_models(coll, world)
    planned = own_import.plan(coll.db, content, store=False)
    assert planned['counts']['set_model'] == {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 2}
    assert planned['rows']['set_model'] == [
        {'id': None, 'name': f'Tower {n:02} (1000-1)', 'status': 'unresolved', 'reason': REASON} for n in (1, 2)
    ]
    assert len(planned['tables']['set_model']) == 2


def test_label_falls_back_to_file_name_and_item_name(coll, world):
    content = _with_models(coll, world, 1)
    entry = _entry(name=None, item={'provider': None, 'namespace': None, 'key': None, 'local': True, 'kind': 'set', 'name': 'My own set'})
    planned = own_import.plan(coll.db, _repack(content, extra={MEMBER: _lines(entry)}), store=False)
    assert planned['rows']['set_model'][0]['name'] == 'tower.ldr (My own set)'


def test_apply_rerun_and_undo_write_nothing_for_own_models(coll, world, pair):
    content = _with_models(coll, world)
    before = _state(coll.db, pair)
    planned = own_import.plan(coll.db, content)
    applied = own_import.apply(coll.db, planned['id'], queue=False)
    assert applied['already_applied'] is False and applied['counts']['unresolved'] == 2
    assert _state(coll.db, pair) == before
    again = own_import.apply(coll.db, planned['id'], queue=False)
    assert again['already_applied'] is True and again['event_id'] == applied['event_id']
    undo.undo_event(coll.db, applied['event_id'])
    assert _state(coll.db, pair) == before


def test_a_file_with_own_models_only(coll, world, tmp_path):
    add_own_model(coll, world.copy_a, 'own-1')
    content = own_export.build(coll.db, sections=['collection'])['content']
    only = _repack(content, mutate=lambda name, data: data if name in ('manifest.json', MEMBER) else b'')
    target = _fresh_db(tmp_path)
    with closing(connect(target)) as db:
        before = _state(db, target)
        planned = own_import.plan(db, only)
        applied = own_import.apply(db, planned['id'], queue=False)
        assert applied['counts']['unresolved'] == 1 and applied['counts']['copies'] == 0
        assert _state(db, target) == before
        assert own_import.apply(db, planned['id'], queue=False)['already_applied'] is True
        undo.undo_event(db, applied['event_id'])
        assert _state(db, target) == before


@pytest.mark.parametrize('changes', [
    {'item': None},
    {'item': ['1000-1']},
    {'item': {'key': ['1000-1']}},
    {'item': {'key': '1000-1', 'name': True}},
    {'item': {}},
    {'item': {'key': '', 'name': ''}},
    {'item': {'key': 5, 'name': None}},
    {'name': 5},
    {'name': '\ud800'},
    {'builder': ['x']},
    {'licence': {'x': 1}},
    {'link': 1.5},
    {'file_name': 7},
    {'file_name': None},
    {'file_name': ''},
])
def test_a_malformed_entry_refuses_the_file_and_stores_no_plan(coll, world, pair, changes):
    content = _with_models(coll, world, 1)
    bad = _repack(content, extra={MEMBER: _lines(_entry(), _entry(**changes))})
    with pytest.raises(errors.ValidationFailed, match=r'data/set_model\.jsonl line 2: not a valid own model'):
        own_import.plan(coll.db, bad)
    assert not _plans(pair)


def test_wrong_and_missing_counts(coll, world, pair):
    content = _with_models(coll, world, 1)
    longer = _repack(content, extra={MEMBER: _lines(_entry(), _entry())}, keep_counts=True)
    with pytest.raises(errors.ValidationFailed, match=r'data/set_model\.jsonl holds 2 rows and the manifest says 1'):
        own_import.plan(coll.db, longer)
    with pytest.raises(errors.ValidationFailed, match=r'Export file is missing data/set_model\.jsonl'):
        own_import.plan(coll.db, _without_member(content))
    assert not _plans(pair)
    assert 'set_model' not in own_import.plan(coll.db, _without_member(content, count=0), store=False)['counts']


def test_the_member_is_ignored_without_the_collection_section(coll, world):
    content = _with_models(coll, world, 1)
    bad = _repack(content, extra={MEMBER: _lines(_entry(file_name=None))})
    planned = own_import.plan(coll.db, bad, sections=['places'], store=False)
    assert 'set_model' not in planned['counts'] and 'set_model' not in planned['tables']


def _page(path, content):
    with closing(connect(path)) as db:
        meta = import_page.create(db, 'brickwork_zip', 'export.zip', data=content)
        shown = import_page.preview(db, meta['id'])
        return shown, import_page.run(db, meta['id'])


def _ghost_rows(name, data):
    if name != 'data/stock.jsonl':
        return data
    return data + _lines(*(
        {'id': f'ghost-{i}', 'kind': 'part', 'quantity': 1, 'condition': 'used',
         'item': {'provider': 'rebrickable', 'namespace': 'parts', 'key': f'9990{i:02}', 'local': False, 'kind': 'part', 'name': 'Ghost'},
         'color': {'provider': 'rebrickable', 'key': '4', 'name': 'Red'}}
        for i in range(12)
    ))


def test_import_page_lists_all_own_models_beside_the_other_unresolved_rows(coll, world, pair):
    content = _repack(_with_models(coll, world, 12), mutate=_ghost_rows)
    shown, result = _page(pair, content)
    own = [row for row in shown['items'] if row['where'] == 'Own model']
    assert [row['label'] for row in own] == [f'Tower {n:02} (1000-1)' for n in range(1, 13)]
    assert {row['state'] for row in own} == {'file not included'}
    assert shown['counts']['not_matched'] == 24
    assert result['counts']['not_matched'] == 24
    assert '12 not matched and skipped' in result['summary']
    assert '12 own models listed without their files' in result['summary']
    lines = result['unresolved_lines']
    assert len(lines) == 23 and lines[10] == 'and 2 more'
    assert lines[11:] == [f'Tower {n:02} (1000-1) · {REASON}' for n in range(1, 13)]


def test_import_page_with_one_own_model_does_not_call_it_not_matched(coll, world, pair):
    _shown, result = _page(pair, _with_models(coll, world, 1))
    assert '1 own model listed without its file' in result['summary']
    assert 'not matched' not in result['summary']
    assert result['unresolved_lines'] == [f'Tower 01 (1000-1) · {REASON}']


def test_import_page_counts_the_own_models_over_the_row_cap(coll, world, pair, monkeypatch):
    content = _with_models(coll, world, 3)
    monkeypatch.setattr(own_import, 'ROW_CAP', 2)
    _shown, result = _page(pair, content)
    assert '3 own models listed without their files' in result['summary']
    assert result['unresolved_lines'] == [
        f'Tower 01 (1000-1) · {REASON}', f'Tower 02 (1000-1) · {REASON}', 'and 1 more own models',
    ]
