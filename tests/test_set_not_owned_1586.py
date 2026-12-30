"""The page of a set nobody owns or wishes (#1586, slice 2, #1980). Invented data only, no network."""
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import build_scout, site_builds
from brickwork.core.media import media_root
from tests import model3d_helpers
from tests.app4 import STAMP, app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_model3d_build_full_view import STOCK_MARK, _stock_box, _stock_number
from tests.test_model_on_tap_1586 import (  # noqa: F401 (fixtures)
    BUTTON, CANCELLED, FAILED, FOUND, LOOKING, NO_NUMBER, SENTENCES, UNFINISHED,
    _ago, _count, _custom, _end, _queue, _read_only, _row, keep, source, workers,
)
from tests.test_model_parts import _library
from tests.test_model_state import ties_env  # noqa: F401 (fixture)
from tests.test_own_models import AS
from tests.test_site_build_load import PAGE, _io, _seed, _use
from tests.test_site_builds import _build

PENDING = 'This 3D model is still being converted.'
NOT_HELD = 'Not in your collection or on your wishlist'
NO_MODEL = 'No 3D model of this set yet'
ADD_FILE = 'Add a model from a file'

# case: (the sentence of the page, whether it offers the button)
CASES = {
    'not_asked': (None, True),
    'looking': (LOOKING, False),
    'pending': (PENDING, False),
    'ready': (None, False),
    'none_recent': (None, False),
    'none_old': (None, True),
    'found': (FOUND, True),
    'failed': (FAILED, False),
    'lookup_failed': (UNFINISHED, True),
    'lookup_cancelled': (CANCELLED, True),
    'no_number': (NO_NUMBER, False),
    'read_only': (None, False),
    'custom': (None, False),
    'no_source': (None, False),
    'no_source_none': (None, False),
}


def _arrange(case, coll, keep, monkeypatch):
    """Bring a set into the state `case`; returns its id."""
    if case in ('lookup_failed', 'lookup_cancelled', 'no_number'):
        return _end(coll, monkeypatch, case, keep)
    if case == 'custom':
        return _custom(coll)
    if case == 'looking':
        _queue(coll, keep)
    elif case in ('pending', 'ready', 'found', 'failed'):
        _row(coll, keep, case)
    elif case == 'none_recent':
        _row(coll, keep, 'none', fetched_at=_ago(days=0))
    elif case in ('none_old', 'no_source_none'):
        _row(coll, keep, 'none', fetched_at=_ago(days=40))
    elif case == 'read_only':
        _read_only(monkeypatch)
    return keep


def _get(client, address):
    answer = client.get(address)
    assert answer.status_code == 200
    return BeautifulSoup(answer.data, 'html.parser'), answer.text


def _forms(soup, item_id):
    return soup.select(f'form[method="post"][action="/collection/item/{item_id}/3d/look-up"]')


@pytest.mark.parametrize('case', list(CASES))
def test_every_state_says_its_own_and_offers_the_button_only_when_it_can(request, client, coll, keep, monkeypatch, case):
    if not case.startswith('no_source'):
        request.getfixturevalue('source')
    item = _arrange(case, coll, keep, monkeypatch)
    sentence, button = CASES[case]
    soup, text = _get(client, f'/collection/item/{item}')
    assert soup.select('.bm-split')
    for line in (*SENTENCES, PENDING):
        assert text.count(line) == (1 if line == sentence else 0), line
    forms = _forms(soup, item)
    assert len(forms) == (1 if button else 0)
    assert text.count(BUTTON) == (1 if button else 0)
    if button:
        assert forms[0].select_one('input[name="csrf_token"]')['value']
        assert forms[0].select_one('button[type="submit"]').get_text(strip=True) == BUTTON
    else:
        assert '/3d/look-up' not in text
    assert (NO_MODEL in text) == case.startswith('none')


def test_the_form_of_the_page_works(source, client, coll, keep):
    soup, _text = _get(client, f'/collection/item/{keep}')
    [form] = _forms(soup, keep)
    token = form.select_one('input[name="csrf_token"]')['value']
    answer = client.post(form['action'], data={'csrf_token': token})
    assert answer.status_code == 302
    soup, text = _get(client, answer.headers['Location'])
    assert LOOKING in text
    assert not _forms(soup, keep) and BUTTON not in text


def test_a_failed_tap_is_said(source, client, coll, keep):
    soup, _text = _get(client, f'/collection/item/{keep}?lookup_failed=1')
    alert = soup.select_one('.bm-on-tap p[role="alert"]')
    assert alert.get_text(strip=True) == 'The search could not be started · try again'


def _adds(soup):
    found = []
    for link in soup.select('.bc-adds a'):
        address = urlsplit(link['href'])
        found.append((link.get_text(strip=True), address.path, parse_qs(address.query)))
    return found


def _both_adds(item_id):
    return [(label, '/manage/add', {'item': [str(item_id)], 'where': [where]})
            for label, where in (('Add to wishlist', 'wishlist'), ('Add to collection', 'owned'))]


def test_the_line_and_the_add_links_of_a_set_nobody_holds(source, client, coll, keep):
    soup, text = _get(client, f'/collection/item/{keep}')
    assert NOT_HELD in text and 'Not owned' not in text
    assert _adds(soup) == _both_adds(keep)


def test_each_add_link_draws_its_plus_icon(source, client, coll, keep):
    soup, _text = _get(client, f'/collection/item/{keep}')
    links = soup.select('a.bc-add-link')
    assert len(links) == 2
    assert all(link.select_one('svg') is not None for link in links)


def test_the_catalogue_links_stand_once_after_the_add_links(source, client, coll, keep):
    soup, _text = _get(client, f'/collection/item/{keep}')
    navs = soup.select('nav.bc-external-links')
    assert len(navs) == 1
    classes = navs[0].get('class', [])
    assert 'bc-phone-links' not in classes and 'bc-desktop-links' not in classes
    adds = soup.select_one('.bc-adds')
    assert adds is not None
    assert any(el is navs[0] for el in adds.find_all_next('nav'))


def test_an_owned_set_has_them_only_after_its_copy_is_archived(source, client, coll, keep):
    copy = coll.add_copy('1000-1')
    soup, text = _get(client, f'/collection/item/{keep}')
    assert NOT_HELD not in text and not _adds(soup)
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, copy))
    soup, text = _get(client, f'/collection/item/{keep}')
    assert NOT_HELD in text
    assert _adds(soup) == _both_adds(keep)


def test_a_wished_set_has_neither(source, client, coll, keep):
    coll.add_wish(keep)
    soup, text = _get(client, f'/collection/item/{keep}')
    assert NOT_HELD not in text and not _adds(soup)


def test_the_part_name_leads_in_the_markup_beside_the_model(source, client, coll, keep):
    """In the two-column header the name stands above colour and number, and the reading order must be the one on the screen (#1607)."""
    soup, _ = _get(client, f'/collection/item/{keep}')
    rows = soup.select('.bm-split .bc-inventory-row .bc-identity')
    assert rows and all(row.find(True).name == 'strong' for row in rows)


def test_read_only_shows_the_line_without_the_links(source, client, coll, keep, monkeypatch):
    _read_only(monkeypatch)
    soup, text = _get(client, f'/collection/item/{keep}')
    assert NOT_HELD in text
    assert not soup.select('.bc-adds') and not soup.select('.bc-add-link')


def test_a_loaded_fan_build_is_not_called_no_model(source, client, coll, keep, monkeypatch):
    _row(coll, keep, 'none', fetched_at=_ago(days=40), position=1)
    _soup, text = _get(client, f'/collection/item/{keep}')
    assert NO_MODEL in text

    monkeypatch.setenv('BW_OMR_FETCH', '1')
    root = Path(media_root(coll.db))
    model3d_helpers._require_temp_media_root(root)
    _library(root)
    _seed(monkeypatch, SimpleNamespace(db=coll.db, root=root), _build(sets=['1000-1']))
    _use(monkeypatch, _io())
    model_id, _event = site_builds.load(coll.db, root, keep, PAGE, **AS)
    coll.sql(
        "UPDATE main.set_model SET state='ready', glb_path=?, converter_version='1.0', library_version='2025-01',"
        " triangles=12, converted_at=fetched_at WHERE id=?",
        (f'data/models/own/{model_id}.glb', model_id),
    )

    soup, text = _get(client, f'/collection/item/{keep}')
    assert NO_MODEL not in text
    assert len(_forms(soup, keep)) == 1
    assert text.count(BUTTON) == 1

    # Nor does the page say that the model failed when only the repository's did.
    coll.sql("UPDATE main.set_model SET state='failed', omr_file='1000-1.mpd' WHERE item_id=? AND id<>?", (keep, model_id))
    _soup, text = _get(client, f'/collection/item/{keep}')
    assert FAILED not in text


def test_the_model_picker_and_convert_again_keep_the_way_back_to_add(source, client, coll, keep):
    for position in (1, 2):
        _row(coll, keep, 'ready', position=position)
    for query, expected in (('', None), ('?from=add', ['add'])):
        soup, _text = _get(client, f'/collection/item/{keep}{query}')
        options = [option['value'] for option in soup.select('select[data-bm-model-select] option')]
        assert len(options) == 2
        assert all(parse_qs(urlsplit(option).query).get('from') == expected for option in options)
    for query, expected in (('', None), ('?from=add', ['add'])):
        answer = client.post(f'/collection/item/{keep}/3d/convert-again{query}', data={'csrf_token': csrf(client)})
        assert answer.status_code == 302
        assert parse_qs(urlsplit(answer.headers['Location']).query).get('from') == expected


def test_a_model_file_can_be_added_unless_read_only(source, client, coll, keep, monkeypatch):
    _soup, text = _get(client, f'/collection/item/{keep}')
    assert ADD_FILE in text
    _read_only(monkeypatch)
    _soup, text = _get(client, f'/collection/item/{keep}')
    assert ADD_FILE not in text


@pytest.mark.parametrize('case', ['not_asked', 'found', 'ready'])
def test_opening_the_page_fetches_no_picture(source, client, coll, keep, monkeypatch, case):
    _arrange(case, coll, keep, monkeypatch)
    before = _count(coll, 'picture'), _count(coll, 'job')
    soup, _text = _get(client, f'/collection/item/{keep}')
    assert (_count(coll, 'picture'), _count(coll, 'job')) == before
    for image in soup.select('img'):
        for name in ('src', 'data-src', 'srcset'):
            assert not image.get(name, '').startswith(('http:', 'https:', '//'))


def test_the_ready_model_opens_in_the_full_view_without_a_copy(source, ties_env, client):
    build_scout._SCOUTS.clear()
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    number = _stock_number(db, model_id)

    soup, _text = _get(client, f'/collection/item/{set_id}')
    link = soup.select_one(f'a[href^="/collection/item/{set_id}/3d?"]')
    full, _text = _get(client, link['href'])
    assert full.select_one('a[data-bm-build-switch]')

    _full, body = _get(client, f'/collection/item/{set_id}/3d?tab=steps&build=stock&model={model_id}')
    assert 'bm-steps' in body
    assert f'<b>First missing part, here at step {number}.</b>' in _stock_box(body)
    assert STOCK_MARK in body
    build_scout._SCOUTS.clear()
