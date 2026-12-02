"""Issue #889, part A: the zip summary reports what apply wrote, not what the plan promised."""
from contextlib import closing
import re

from brickwork.core import import_page, own_import
from brickwork.core.connect import connect
from tests.web_fixtures import ROOT
from tests.app4 import app4, client, coll, make_pair, pair, world  # noqa: F401
from tests.test_import_reimport import _create, _plan_names, _target_db, zip_data, ident_of, load_meta, no_worker, start_run, start_undo, step, token, upload  # noqa: F401


def test_zip_summary_counts_what_apply_wrote(zip_data, tmp_path, monkeypatch):
    """A planned-new row that apply skipped must not be reported as added."""
    real_apply = own_import.apply

    def apply_skipping_new(db, plan_id, **kwargs):
        result = real_apply(db, plan_id, **kwargs)
        counts = result.setdefault('counts', {})
        skipped = sum(import_page._num(counts.get(key)) for key in import_page._OWN_APPLIED_ROW_KEYS)
        for key in import_page._OWN_APPLIED_ROW_KEYS:
            counts[key] = 0
        counts['skipped'] = import_page._num(counts.get('skipped')) + skipped
        return result

    monkeypatch.setattr(own_import, 'apply', apply_skipping_new)
    with _target_db(tmp_path, zip_data, dropped=('Shelf D',)) as db:
        done = import_page.run(db, _create(db, zip_data['content'])['id'], ticks=['places'])
    assert done['counts']['new'] == 0
    assert done['counts']['same'] >= 1
    assert ' added' not in done['summary']
    assert 'same and skipped' in done['summary']


def test_zip_summary_names_only_what_was_written(zip_data, tmp_path):
    """A plain run still names the added row when apply wrote just what the plan called new."""
    with _target_db(tmp_path, zip_data, renamed=('Shelf A', 'Shelf B'), dropped=('Shelf D',)) as db:
        new_names, _diff_names = _plan_names(db, zip_data['content'])
        assert len(new_names) == 1
        done = import_page.run(db, _create(db, zip_data['content'])['id'], ticks=['places'])
    assert done['counts']['new'] == 1
    assert f"1 added ({new_names[0]})" in done['summary']
    assert done['summary'].count(new_names[0]) == 1


def test_bricklink_xml_unverified_note_names_a_real_chip():
    formats = import_page.FORMATS
    xml = formats['bricklink_xml']['unverified']
    assert '<b>Added via BrickLink file</b>' in xml and 'File import' not in xml

    rebrickable = formats['rebrickable_csv']['unverified']
    assert '<b>Added via Rebrickable file</b>' in rebrickable and 'File import' not in rebrickable

    orders = formats['bricklink_orders']['unverified']
    plain = orders.replace('<b>', '').replace('</b>', '')
    assert 'adds no Added via' in plain
    assert 'File import' not in plain


# ---- part B: the result screen and the copy on the choose step ----

def test_running_result_shows_running_and_no_undo_line(client, pair, zip_data):
    """A live run is not a result yet: it says Running and offers no Undo."""
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'export.zip', zip_data['content']))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        meta = import_page._read_meta(work)
        meta['stage'] = 'running'
        import_page._write_meta(work, meta)              # a fresh heartbeat keeps load from recovering it

    text = step(client, ident, 'result').get_data(as_text=True)
    h2 = re.search(r'data-import-card="result".*?<h2[^>]*>(.*?)</h2>', text, re.S).group(1)
    assert 'Running' in h2 and 'Imported' not in h2
    assert 'Undo takes back everything' not in text
    assert 'Running · open it again in a moment' in text
    assert 'Finished ' not in text and 'si-rule' not in text
    assert 'Undo this import' not in text


def test_done_import_shows_undo_line_only_when_undoable(client, pair, coll, zip_data):
    """The Undo note belongs to the same state as the Undo button."""
    coll.sql('UPDATE storage SET name=? WHERE id=?', ('Renamed Shelf A', zip_data['shelf_a']))
    coll.sql('DELETE FROM storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],))
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'export.zip', zip_data['content']))
    step(client, ident, 'choose')
    step(client, ident, 'preview')
    assert start_run(client, csrf, ident).status_code == 302

    text = step(client, ident, 'result').get_data(as_text=True)
    assert 'Undo takes back everything this import changed' in text
    assert 'Undo this import' in text

    assert start_undo(client, csrf, ident).status_code == 302
    text = step(client, ident, 'result').get_data(as_text=True)
    assert 'Undo this import' not in text
    assert 'Undo takes back everything' not in text


def test_done_import_that_cannot_be_undone_shows_no_undo_line_or_rule(client, pair, coll, zip_data, monkeypatch):
    """A done import whose Undo is not offered (here: the collection is not editable) shows neither the Undo note nor the rule above it."""
    coll.sql('DELETE FROM storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],))
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'export.zip', zip_data['content']))
    step(client, ident, 'choose')
    step(client, ident, 'preview')
    assert start_run(client, csrf, ident).status_code == 302

    from brickwork.web import import_page as import_view
    monkeypatch.setattr(import_view, 'bw_collection_editable', lambda: False)
    text = step(client, ident, 'result').get_data(as_text=True)
    assert 'added' in text
    assert 'Undo this import' not in text
    assert 'Undo takes back everything' not in text
    assert 'si-rule' not in text


def test_repeat_zip_import_shows_the_summary_not_the_fixed_sentence(client, pair, coll, zip_data):
    """The duplicate zip result passes the repeat advice through instead of the fixed order sentence."""
    coll.sql('UPDATE storage SET name=? WHERE id=?', ('Renamed Shelf A', zip_data['shelf_a']))
    coll.sql('DELETE FROM storage WHERE id=?', (zip_data['storages']['Shelf D']['id'],))
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickwork_zip', 'export.zip', zip_data['content']))
    step(client, ident, 'choose')
    step(client, ident, 'preview')
    assert start_run(client, csrf, ident).status_code == 302

    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        meta = import_page._read_meta(work)
        meta.pop('result', None)
        meta['stage'] = 'file'                           # same plan id: the second run takes the duplicate path
        import_page._write_meta(work, meta)
        (work / 'file').write_bytes(zip_data['content'])
    assert start_run(client, csrf, ident).status_code == 302

    summary = load_meta(pair, ident)['summary']
    assert 'already ran' in summary
    text = step(client, ident, 'result').get_data(as_text=True)
    assert summary in text
    assert 'Already imported · nothing was written.' not in text


def test_copy_pins(client, pair):
    """The choose step says no lot is made, and the retired copy does not come back."""
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'parts.csv', b'part_num,quantity,color_id\n3001,1,11\n'))
    body = step(client, ident, 'choose').get_data(as_text=True)
    assert 'No lot is made unless you pick one.' in body

    source = (ROOT / 'templates/web/toni/web/bw_sync_import.html').read_text(encoding='utf-8')
    assert 'No lot is made unless you pick one.' in source
    assert 'No lot unless you pick one' in source         # no lot is seeded in this fixture, so pin the option here
    core = (ROOT / 'brickwork/core/import_page.py').read_text(encoding='utf-8')
    for text in (source, core):
        assert 'Added via File import' not in text
        assert 'One lot per file' not in text
