"""The Set-up-3D-models hint (#1470) as rendered on Tools & Admin, the 3D full view and the 3D part panel."""
from contextlib import closing
import sqlite3

from bs4 import BeautifulSoup
import pytest

from brickwork.core import collection, models3d
from brickwork.web import catalogue_jobs, model_views, models_setup
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401 (fixtures)
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in

CATALOGUE_TEXT = 'Missing parts cannot be shown in 3D yet: your catalogue has no LDraw part numbers.'
LIBRARY_TEXT = '3D models cannot be shown yet: the LDraw parts library is not on this server.'
BOTH_TEXT = '3D models cannot be shown yet: this server has no LDraw parts library and its catalogue has no LDraw part numbers.'
SIZE_CATALOGUE = 'the Rebrickable files (about 17 MB)'
SIZE_LIBRARY = 'the parts library (about 140 MB)'
READ_ONLY_TEXT = 'This installation is read-only, so it cannot be set up here.'
FETCH_OFF_TEXT = 'Fetching 3D models is switched off on this server.'
STEPS = ['Downloading the LDraw parts library', 'Building the catalogue']
PLACES = ('hub', 'full', 'part')


def _state(name, missing, **kw):
    base = dict(name=name, missing=missing, writable=True, job=None, read_only=False, adapter=True,
                hint=True, hub_hint=True, state='missing', text='', button=None)
    base.update(kw)
    return base


STATES = [
    _state('catalogue only', ['catalogue'], text=f'{CATALOGUE_TEXT} Setting up downloads {SIZE_CATALOGUE}.', button='Set up 3D models'),
    _state('library only', ['library'], text=f'{LIBRARY_TEXT} Setting up downloads {SIZE_LIBRARY}.', button='Set up 3D models'),
    _state('both', ['catalogue', 'library'], text=f'{BOTH_TEXT} Setting up downloads {SIZE_CATALOGUE} and {SIZE_LIBRARY}.', button='Set up 3D models'),
    _state('running', ['library'], job={'kind': 'setup3d', 'state': 'running', 'steps': STEPS, 'step': 1}, state='running',
           text='3D models are being set up. Now: Building the catalogue. Missing parts and models show when it is done.'),
    _state('failed', ['catalogue'], job={'kind': 'setup3d', 'state': 'failed', 'steps': STEPS, 'step': 1}, state='failed',
           text='Setting up 3D models stopped at: Building the catalogue. It is not finished.', button='Try again'),
    _state('none missing', [], hint=False, hub_hint=False),
    _state('read-only', ['catalogue'], writable=False, read_only=True, text=f'{CATALOGUE_TEXT} {READ_ONLY_TEXT}'),
    _state('fetching off', ['catalogue'], writable=False, adapter=False, hub_hint=False, text=f'{CATALOGUE_TEXT} {FETCH_OFF_TEXT}'),
]


def _clear_ldraw(pair):
    with closing(sqlite3.connect(':memory:', isolation_level=None)) as cat:
        cat.execute('ATTACH ? AS catalogue', (str(pair.parent / 'catalogue.db'),))
        cat.execute('DELETE FROM catalogue.ldraw_part')
        cat.execute('DELETE FROM catalogue.ldraw_color')


def _apply(monkeypatch, st):
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: list(st['missing']))
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: st['writable'])
    monkeypatch.setattr('brickwork.web.models_setup.can_fetch', lambda: st['writable'])
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: st['job'])
    monkeypatch.setattr(model_views, 'read_only', lambda: st['read_only'])
    monkeypatch.setattr('brickwork.web.model_views.omr_source.adapter', lambda: object() if st['adapter'] else None)


def _url(place, coll, pair, monkeypatch):
    """Arrange the page of `place` as the tests of test_model_catalogue_hint do and return its address."""
    if place == 'hub':
        return '/manage/hub'
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    _clear_ldraw(pair)
    if place == 'full':
        monkeypatch.setattr(
            collection, 'detail',
            lambda _db, item_id, copy_id=None: {
                'item_id': item_id, 'item_type': 'S', 'wish': False, 'item_no': '1000-1', 'name': 'Test Set',
                'selected': {'entity': 'copy', 'id': copy_id or 'c1', 'completeness': 'complete'}, 'consists': [],
            },
        )
        monkeypatch.setattr(models3d, 'placements', lambda _db, _model_id: [])
        monkeypatch.setattr(models3d, 'unplaced_lines', lambda _db, _model_id: [])
        return f'/collection/item/{set_id}/3d?tab=missing&copy=c1'
    monkeypatch.setattr(
        model_views.model_instance, 'instance',
        lambda *_a, **_kw: {'tied': False, 'item_id': None, 'name': '3001.dat', 'ldraw_id': 'bwt-box', 'colour_code': 4,
                            'cause': 'no_mapping', 'printed': False},
    )
    return f'/collection/item/{set_id}/3d/part?model={model["id"]}&inst=0'


def _page(place, st, request, app4, coll, pair, monkeypatch):
    if place == 'hub':
        request.getfixturevalue('world')                 # the hub shows its cells for a collection that has sets
    url = _url(place, coll, pair, monkeypatch)
    _apply(monkeypatch, st)
    response = logged_in(app4).get(url)
    assert response.status_code == 200
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def _text(node):
    return ' '.join(node.get_text().split())


@pytest.mark.parametrize('place', PLACES)
@pytest.mark.parametrize('st', STATES, ids=[s['name'] for s in STATES])
def test_setup3d_hint_states(place, st, request, app4, coll, pair, monkeypatch):
    soup = _page(place, st, request, app4, coll, pair, monkeypatch)
    hints = soup.select('.bm-setup3d')
    expected = st['hub_hint'] if place == 'hub' else st['hint']
    if not expected:
        assert hints == []
        assert soup.select('[data-setup3d-start]') == []
        return

    assert len(hints) == 1
    hint = hints[0]
    assert hint['data-setup3d'] == st['state']
    assert _text(hint.select_one('p.bm-note')) == st['text']

    buttons = hint.select('[data-setup3d-start]')
    if st['button'] is None:
        assert buttons == []
        assert hint.select('form') == []
        return
    assert len(buttons) == 1
    assert _text(buttons[0]) == st['button']
    form = hint.select_one('form')
    assert form['method'] == 'post'
    assert form['action'].endswith('/manage/catalogue')
    assert form.select_one('input[name="action"]')['value'] == 'setup3d'
    assert form.select_one('input[name="csrf_token"]') is not None


def test_hub_hint_sits_in_the_3d_models_cell(request, app4, coll, pair, monkeypatch):
    soup = _page('hub', STATES[0], request, app4, coll, pair, monkeypatch)
    hint = soup.select_one('.bm-setup3d')
    assert hint is not None
    cell = next((p for p in hint.parents if 'Find and download 3D models' in p.get_text()), None)
    assert cell is not None and cell.name not in ('body', 'html', '[document]')


def test_setup3d_form_post_is_accepted(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append(kind))
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 302
    assert r.headers['Location'].endswith('/manage/catalogue')
    assert calls == ['setup3d']
