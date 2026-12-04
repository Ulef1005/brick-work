"""#1306: the own-file import splits a data file on newlines only, so a note holding U+2028, U+2029 or U+0085 (which the export writes
raw) survives the round trip, and a manifest whose counts are not an object is a bad file. Invented data."""
from contextlib import closing
import json

import pytest

from brickwork.core import errors, own_export, own_import
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401
from tests.test_own_import import _fresh_db, _repack


@pytest.mark.parametrize('separator', [' ', ' ', '\u0085'])
def test_a_note_with_a_unicode_line_separator_round_trips(coll, world, tmp_path, separator):
    note = f'top shelf{separator}left side'
    coll.db.execute('UPDATE main.copy SET note=? WHERE id=?', (note, world.copy_a))
    coll.db.commit()
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)                       # before #1306: "data/copy.jsonl line N: not a JSON object"
        own_import.apply(db, planned['id'], queue=False)
        assert note in {r[0] for r in db.execute('SELECT note FROM main.copy')}


@pytest.mark.parametrize('counts', [[1], 'x', 3])
def test_manifest_counts_that_are_not_an_object_are_a_bad_file(coll, world, tmp_path, counts):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name != 'manifest.json':
            return data
        manifest = json.loads(data)
        manifest['counts'] = counts
        return json.dumps(manifest).encode()
    patched = _repack(content, mutate=mutate, keep_counts=True)
    with closing(connect(_fresh_db(tmp_path))) as db:
        with pytest.raises(errors.ValidationFailed, match='This is not a Brick Work export file'):
            own_import.plan(db, patched, store=False)
