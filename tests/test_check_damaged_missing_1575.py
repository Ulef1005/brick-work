"""#1575 slice 4: the damaged answer in a missing-only run, over the check route and checker.write, by line and by section."""
import json

import pytest

from brickwork.core import checker, models3d
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


@pytest.fixture
def lines(coll, copy, monkeypatch):
    """A model with two sections: line a (need 4) twice 2, in Main model and Tower; line b (need 2) in Main model."""
    db = coll.db
    rows = checker.rows(db, copy, images=False)
    a = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 4)
    b = next(r for r in rows if r['kind'] == 'part' and r['quantity'] == 2)
    sections = [
        {'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'}, 'lines': {(a['item_id'], a['color_id']): 2, (b['item_id'], b['color_id']): 2}},
        {'section': {'sub': 1, 'name': 'Tower', 'label': 'Tower'}, 'lines': {(a['item_id'], a['color_id']): 2}},
    ]
    item_id = checker._copy_item_id(db, copy)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': item_id} if mid == 1 else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == 1 else None)
    monkeypatch.setattr(models3d, 'main', lambda _db, _item: {'id': 1, 'state': 'ready', 'item_id': item_id})
    return dict(a=a, b=b)


class Check:
    """The check route as the script calls it: JSON posts with a fresh operation id and the running session."""

    def __init__(self, client, db, copy):
        self.client, self.db, self.copy, self.n = client, db, copy, 0
        self.token = csrf(client)
        self.url = f'/workbench/check-parts/{copy}'

    def post(self, action, **values):
        self.n += 1
        s = checker.session(self.db, self.copy)
        body = dict(action=action, operation=f'missing-damaged-{self.n}', session=s['id'] if s else None, csrf_token=self.token, **values)
        response = self.client.post(self.url, json=body)
        assert response.status_code == 200, response.text[-400:]
        return response.json['state']


def damaged(db, row):
    return db.execute('SELECT damaged FROM copy_part WHERE id=?', (row['id'],)).fetchone()[0] or 0


def stored_sections(db, copy):
    stored = db.execute('SELECT session_json FROM main.part_check WHERE copy_id=? AND copy_figure_id IS NULL', (copy,)).fetchone()[0]
    return {t: v.get('damaged', 0) for t, v in json.loads(stored)['sections'].items()}


def test_damaged_in_a_missing_only_run_by_line(coll, copy, lines, client):
    db, a, b = coll.db, lines['a'], lines['b']
    check = Check(client, db, copy)
    check.post('start', order='inventory')
    check.post('answer', token=a['token'], found=3)
    check.post('start', scope='missing')
    s = checker.session(db, copy)
    assert s['scope'] == 'missing' and s['order'] == [a['token']]
    check.post('set_damaged', token=a['token'], damaged=1)
    assert (damaged(db, a), damaged(db, b)) == (1, 0)
    check.post('undo')
    assert (damaged(db, a), damaged(db, b)) == (0, 0)
    check.post('set_damaged', token=a['token'], damaged=2)
    assert damaged(db, a) == 2
    check.post('answer', token=a['token'], found=0)
    assert damaged(db, a) == 2
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (a['id'],)).fetchone()[0] == 1


def test_damaged_in_a_missing_only_run_by_section(coll, copy, lines, client):
    db, a, b = coll.db, lines['a'], lines['b']
    main, tower = a['token'] + '@main', a['token'] + '@1'
    check = Check(client, db, copy)
    check.post('start', order='section', model=1)
    check.post('answer', token=tower, found=1)
    check.post('start', order='section', model=1, scope='missing')
    s = checker.session(db, copy)
    assert s['scope'] == 'missing' and s['order'] == [tower]
    check.post('set_damaged', token=tower, damaged=1)
    before = stored_sections(db, copy)
    assert before[tower] == 1 and all(v == 0 for t, v in before.items() if t != tower)
    assert (damaged(db, a), damaged(db, b)) == (1, 0)
    check.post('undo')
    assert stored_sections(db, copy)[tower] == 0 and damaged(db, a) == 0
    check.post('set_damaged', token=tower, damaged=1)
    assert stored_sections(db, copy)[tower] == 1 and damaged(db, a) == 1
    check.post('answer', token=tower, found=0)   # a missing-only found counts within the missing pieces, so the lower found is 0 more found and Tower keeps its earlier piece
    after = stored_sections(db, copy)
    assert after[tower] == 1 and after[main] == 0
    assert damaged(db, a) == 1
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (a['id'],)).fetchone()[0] == 1
