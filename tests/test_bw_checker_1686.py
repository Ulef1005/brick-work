"""#1686: in a missing-only walk, clamping a line's missing count at its quantity must not lose the requested gap. Invented data, no network."""
import uuid

import pytest

from brickwork.core import checker
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


def mutate(db, copy_id, action, **values):
    """One checker request as the script sends it (a fresh operation id each time)."""
    s = checker.session(db, copy_id)
    return checker.write(db, copy_id, dict(action=action, operation=uuid.uuid4().hex, session=s['id'] if s else None, **values))


def set_missing(db, part_id, missing):
    """Change the line's missing count outside the check."""
    db.execute('UPDATE copy_part SET missing=? WHERE id=?', (missing, part_id))
    db.commit()


def missing_of(db, part_id):
    return db.execute('SELECT missing FROM copy_part WHERE id=?', (part_id,)).fetchone()[0]


def test_1686_clamp_keeps_the_requested_gap(coll, copy):
    db = coll.db
    mutate(db, copy, 'start')
    state = checker.view(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    set_missing(db, part['id'], 1)
    mutate(db, copy, 'restart', scope='missing')
    mutate(db, copy, 'answer', token=part['token'], found=1)
    assert checker.session(db, copy)['gap'] == {part['token']: 0}
    set_missing(db, part['id'], 4)                              # the whole line is marked missing elsewhere

    mutate(db, copy, 'set_count', token=part['token'], found=0)
    assert checker.session(db, copy)['gap'] == {part['token']: 1}
    assert missing_of(db, part['id']) == 4                      # only the written count is clamped
    assert checker.session(db, copy)['answers'][part['token']] == 'answered'

    mutate(db, copy, 'set_count', token=part['token'], found=1)
    assert missing_of(db, part['id']) == 3
