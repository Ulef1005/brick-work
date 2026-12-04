"""P007, #948: the tracker import reader skips an undone receipt, as the own-import reader does (tests/test_undone_readers.py). Invented data."""
from brickwork.core import own_import
from brickwork.core.importer import bricktracker
from tests.app4 import coll, pair  # noqa: F401 (fixtures)
from tests.test_undone_readers import receipt_of


def test_the_tracker_import_reader_skips_an_undone_receipt(coll):
    db = coll.db
    receipt_of(db, 'import', 'own:live', 'receipt', {'source': own_import.SOURCE, 'origin': {'own-live': 1}})
    receipt_of(db, 'import', 'own:dead', 'receipt', {'source': own_import.SOURCE, 'origin': {'own-dead': 1}}, undo_it=True)
    receipt_of(db, 'import', 'bt:live', 'receipt', {'source': 'tracker', 'origin': {'bt-live': 1}})
    receipt_of(db, 'import', 'bt:dead', 'receipt', {'source': 'tracker', 'origin': {'bt-dead': 1}}, undo_it=True)
    assert bricktracker._imported(db) == {'own-live', 'bt-live'}
