"""#1875: the page of a custom set."""
import re
import sqlite3
from pathlib import Path

from flask import render_template_string
import pytest

from brickwork.core import build_scout, custom_items, custom_match, errors
from brickwork.store4 import custom_items as store, fetched
from brickwork.store4.connect import now
from brickwork.web import custom_set_page
from brickwork.web.formatting import short_date
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_custom_items_files import _jpeg
from tests.test_custom_set_add_page import CSV, HEADER, _add, _item_id, _ok, _text, env  # noqa: F401
from tests.test_custom_version_screen import LIST_B, _archive, _copies, _import, _second_copy, _set
from tests.test_own_model_view import web  # noqa: F401

LINK = 'https://example.org/lighthouse'
KNOWN = dict(designer='Kim Sample', link=LINK, licence='CC BY 4.0')
NO_LIST = 'This custom set has no parts list yet.'
# one matched line and two to confirm, none left once they are confirmed
CONFIRMABLE = '\n'.join((HEADER, '3001,,4,2,False', '2456x,,4,3,False', 'old77,,4,1,False', '')).encode()
UNKNOWN = '\n'.join((HEADER, 'no-such,,4,5,False', '')).encode()
HOSTILE = '<img src=x onerror=1>'


def _made(env, content=None, file_name='lighthouse.csv', **fields):
    files = None if content is None else {'parts_file': (content, file_name)}
    answer = _ok(_add(env, files=files, **fields))
    return _item_id(answer), answer['url']


def _page(env, url):
    response = env['client'].get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _without_copy(env, item_id):
    env['db'].execute("UPDATE copy SET archived_at='2026-12-01T00:00:00Z' WHERE item_id=?", (item_id,))
    env['db'].commit()


def _wish_url(env, item_id):
    _without_copy(env, item_id)
    build_scout.wish_set(env['db'], item_id)
    wish = env['db'].execute('SELECT id FROM wish WHERE item_id=? AND archived_at IS NULL', (item_id,)).fetchone()
    return f'/collection/wishes/{wish[0]}'


def _hero(page):
    return page.split('class="bc-detail-hero')[1].split('class="bc-detail-layout"')[0]


def _by(page):
    return [_text(part) for part in re.findall(r'<p class="bc-custom-by">(.*?)</p>', page, flags=re.S)]


def _open(env, item_id):
    return [line for line in custom_match.open_lines(env['db']) if line['item_id'] == item_id]


def _sentences(page):
    return [_text(part) for part in re.findall(r'<p class="bc-custom-open">(.*?)</p>', page, flags=re.S)]


@pytest.mark.parametrize('shape', ['copy', 'no copy', 'wish'])
def test_the_page_shows_the_custom_facts(env, shape):
    item_id, url = _made(env, CSV, **KNOWN)
    if shape == 'no copy':
        _without_copy(env, item_id)
    elif shape == 'wish':
        url = _wish_url(env, item_id)
    page = _page(env, url)
    assert 'MOC-200' in _text(_hero(page)) and 'Dock' in _text(_hero(page))
    assert _hero(page).count('>MOC</span>') == 1
    assert re.search(r'<div class="bc-hero-status">\s*<span class="tag bp-self">MOC</span>\s*<p class="bc-custom-by">', page)
    assert _by(page) == ['Designed by Kim Sample · Page of the design · CC BY 4.0']
    assert f'<a href="{LINK}" target="_blank" rel="noopener noreferrer">Page of the design</a>' in page
    assert 'bw-detail-b.css' in page
    assert _text(page).count('Import a new version') == 1 and 'Import a parts list' not in _text(page)


def test_another_set_has_none_of_them(env):
    item_id = fetched.create_local_item(env['db'], kind='set', born_provider=None, born_namespace=None, born_key=None, name='Plain',
                                        kind_source='manual', events=None)
    env['db'].commit()
    page = _page(env, f'/collection/item/{item_id}')
    assert '>MOC</span>' not in page and 'bc-custom-' not in page
    assert 'No inventory recorded.' in page and NO_LIST not in page
    assert 'Import a new version' not in page and 'Import a parts list' not in page


def test_the_tag_follows_the_name_outside_the_heading(env):
    row = dict(item_type='S', number_source='custom', name='Dock', item_no='MOC-200', number_text='MOC-200')
    with env['client'].application.test_request_context():
        markup = render_template_string(
            "{% from 'web/toni/brickwork/collection_modules.html' import identity with context %}"
            "{{ identity(row) }}|{{ identity(row, heading=true) }}", row=row)
    plain, heading = markup.split('|')
    assert re.search(r'</strong><span class="tag bp-self">MOC</span>', plain)
    assert '>MOC</span>' not in heading


def test_nothing_known_shows_nothing(env):
    _, url = _made(env)
    page = _page(env, url)
    heading = page.split('class="bc-hero-heading">')[1].split('class="bc-hero-status"')[0]
    assert 'bc-custom-by' not in page
    assert 'None' not in _text(heading) and '<span class="mono"></span>' not in heading


@pytest.mark.parametrize('field, shown', [('designer', 'Designed by Kim Sample'), ('link', 'Page of the design'), ('licence', 'CC BY 4.0')])
def test_one_known_part_stands_alone(env, field, shown):
    _, url = _made(env, **{field: KNOWN[field]})
    assert _by(_page(env, url)) == [shown]


@pytest.mark.parametrize('link', ['javascript:alert(1)', 'ftp://x/y', '//host/x', 'http:///x', 'http://['])
def test_a_stored_link_that_is_no_web_address_is_not_shown(env, link, monkeypatch):
    item_id, url = _made(env)
    try:
        env['db'].execute('UPDATE custom_item SET link=? WHERE item_id=?', (link, item_id))
        env['db'].commit()
    except sqlite3.IntegrityError:
        monkeypatch.setattr(store, 'details', lambda db, ids: {item_id: dict(designer=None, link=link, licence=None)})
        assert custom_set_page.facts(env['db'], item_id)['link'] is None
    page = _page(env, url)
    assert 'Page of the design' not in page and link not in page


@pytest.mark.parametrize('link', ['HTTP://example.org/a', 'Https://example.org/a'])
def test_the_scheme_may_have_any_case(env, link, monkeypatch):
    item_id, _ = _made(env)
    monkeypatch.setattr(store, 'details', lambda db, ids: {item_id: dict(designer=None, link=link, licence=None)})
    assert custom_set_page.facts(env['db'], item_id)['link'] == link


def test_hostile_texts_stay_text(env):
    _, url = _made(env, CSV, HOSTILE + '.csv', name=HOSTILE, designer=HOSTILE, licence=HOSTILE)
    page = _page(env, url)
    assert '<img src=x' not in page
    assert _by(page) == [f'Designed by {HOSTILE} · {HOSTILE}']
    assert 'From &lt;img src=x onerror=1&gt;' in page


def test_the_open_lines_sentence_counts_this_set_only(env):
    item_id, url = _made(env, CSV)
    other, _ = _made(env, CSV, request='s' * 24, name='Pier', number='MOC-201')
    page = _page(env, url)
    assert _sentences(page) == ['3 more lines are not matched and do not count. Unresolved items']
    assert f'href="/manage/unresolved#set-{item_id}"' in page and f'#set-{other}"' not in page
    assert page.index('data-bc-tab-inventory') < page.index('class="bc-custom-open"') < page.index('bc-inventory-details')
    assert custom_match.count_open(env['db'], item_id) == 3 and custom_match.count_open(env['db']) == 6


def test_the_sentence_for_one_line_and_for_none(env):
    item_id, url = _made(env, CSV)
    for line in _open(env, item_id):
        if line['state'] == 'inferred':
            custom_match.match(env['db'], line['id'], via='app', actor=None)
    assert _sentences(_page(env, url)) == ['1 more line is not matched and does not count. Unresolved items']
    done, done_url = _made(env, CONFIRMABLE, request='s' * 24, name='Pier', number='MOC-201')
    for line in _open(env, done):
        custom_match.match(env['db'], line['id'], via='app', actor=None)
    assert _sentences(_page(env, done_url)) == []


def test_a_list_without_a_matched_line(env):
    _, url = _made(env, UNKNOWN)
    page = _page(env, url)
    assert _sentences(page) == ['1 line is not matched and does not count. Unresolved items']
    assert NO_LIST not in page and 'No inventory recorded.' not in page


@pytest.mark.parametrize('shape', ['copy', 'no copy', 'wish'])
def test_a_set_without_a_parts_list_says_so(env, shape):
    item_id, url = _made(env)
    if shape == 'no copy':
        _without_copy(env, item_id)
    elif shape == 'wish':
        url = _wish_url(env, item_id)
    page = _page(env, url)
    assert NO_LIST in page and 'No inventory recorded.' not in page
    assert _sentences(page) == []
    assert _text(page).count('Import a parts list') == 1 and 'Import a new version' not in _text(page)
    # a copy has its box anyway; without one, a set without a list gets none
    assert ('data-module="part-list"' in page) == (shape == 'copy')


@pytest.mark.parametrize('file_name, shown', [('lighthouse.csv', 'lighthouse.csv'), (None, 'a file')])
def test_the_part_list_label_says_where_the_list_is_from(env, file_name, shown, monkeypatch):
    item_id, url = _made(env, CSV)
    version = store.latest_version(env['db'], item_id)
    if file_name is None:                                        # a stored version cannot be changed
        monkeypatch.setattr(store, 'latest_version', lambda db, item: dict(version, file_name=None))
    page = _page(env, url)
    assert f"<strong>From {shown}, {short_date(version['created_at'])}.</strong>" in page
    assert '<strong>No part list</strong>' not in page


def test_another_set_keeps_its_part_list_label(env, monkeypatch):
    _, url = _made(env, CSV)
    monkeypatch.setattr(custom_set_page, 'facts', lambda db, item_id: None)
    assert '<strong>No part list</strong>' in _page(env, url)


def test_a_read_only_installation_shows_the_same_facts(env, monkeypatch):
    item_id, url = _made(env, CSV, **KNOWN)
    before = _page(env, url)
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    page = _page(env, url)
    assert _by(page) == _by(before) != []
    assert _sentences(page) == _sentences(before) != []
    assert _hero(page).count('>MOC</span>') == 1


def test_the_designer_line_wraps():
    # bw-collection.css sets white-space:nowrap on .bc-hero-status>*, which widens a phone page past 390 px.
    css = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-detail-b.css').read_text(encoding='utf-8')
    rules = [body for body in re.findall(r'\.bc-custom-by\s*\{([^}]*)\}', css) if 'flex:0 0 100%' in body]
    assert len(rules) == 1 and 'white-space:normal' in rules[0]


OLDER = 'Copy 2 still has an older parts list. Import the parts list again to bring it up to date.'


def _way(item_id, words):
    return f'<p class="bc-custom-version"><a class="button" href="/collection/item/{item_id}/new-version">{words}</a></p>'


def _part_list_box(page):
    return page.split('data-module="part-list"')[1].split('</section>')[0]


def _older_copy(env):
    """A set whose second copy was away while a new list was imported; the address of the first copy."""
    item_id = _set(env)
    second = _second_copy(env, item_id)
    _archive(env, second, now())
    _ok(_import(env, item_id, LIST_B))
    _archive(env, second, None)
    return item_id, f'/collection/item/{item_id}?copy={_copies(env, item_id)[0]}'


@pytest.mark.parametrize('content, words', [(CSV, 'Import a new version'), (None, 'Import a parts list')])
def test_the_link_leads_to_the_new_version_page(env, content, words):
    item_id, url = _made(env, content)
    assert _way(item_id, words) in _page(env, url)


def test_an_older_copy_is_named_and_the_box_is_open(env):
    item_id, url = _older_copy(env)
    page = _page(env, url)
    box = _part_list_box(page)
    assert f'<p class="bc-custom-older">{OLDER}</p>{_way(item_id, "Import a new version")}' in box
    assert box.index('class="mono secondary"') < box.index('class="bc-custom-older"')
    assert 'data-fold-notice' in box and 'aria-expanded="true" aria-controls="bw-box-part-list"' in box
    assert 'id="bw-box-part-list">' in box
    assert _text(page).count('Import a new version') == 1


def test_without_an_older_copy_the_box_stays_folded(env):
    _, url = _made(env, CSV)
    page = _page(env, url)
    box = _part_list_box(page)
    assert 'bc-custom-older' not in page and 'older parts list' not in page
    assert 'data-fold-notice' not in box and 'aria-expanded="false" aria-controls="bw-box-part-list"' in box
    assert 'id="bw-box-part-list" hidden>' in box


def test_a_viewer_sees_no_link_and_no_older_line(env, monkeypatch):
    _, url = _older_copy(env)
    _, empty_url = _made(env, request='s' * 24, name='Pier', number='MOC-201')
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    page, bare = _page(env, url), _page(env, empty_url)
    for shown in (page, bare):
        assert 'bc-custom-version' not in shown and 'bc-custom-older' not in shown
        assert 'Import a new version' not in shown and 'Import a parts list' not in shown
        assert 'older parts list' not in shown
    assert 'id="bw-box-part-list" hidden>' in _part_list_box(page)
    assert NO_LIST in bare


@pytest.mark.parametrize('content', [CSV, None])
def test_a_set_that_is_not_live_has_no_link(env, content, monkeypatch):
    item_id, url = _made(env, content)

    def gone(*_):
        raise errors.NotFound('gone')

    monkeypatch.setattr(custom_items, '_require_live', gone)
    assert custom_set_page.facts(env['db'], item_id)['live'] is False
    assert 'bc-custom-version' not in _page(env, url)


def test_the_sets_photo_is_shown_beside_a_copys(env):
    from brickwork.core import collection
    from brickwork.core.media import media_root

    item_id, url = _made(env, CSV)
    copy_id = env['db'].execute('SELECT id FROM copy WHERE item_id=?', (item_id,)).fetchone()[0]
    assert 'data-bm-pane="photo"' not in _page(env, url)
    custom_items.set_photo(env['db'], item_id, _jpeg(), via='app', actor=None)
    page = _page(env, url)
    assert page.count('data-bm-pane="photo"') == 1 and 'bw-hero-media.js' in page
    own = page.split('class="bc-photos"')[1].split('data-bc-photo-pending')[0]
    assert 'data-photo-id' not in own                              # only a copy's photos are changed in its form
    collection.photo(env['db'], media_root(env['db']), 'copy', copy_id, _jpeg('green'), None)
    page = _page(env, url)
    assert page.count('data-bm-pane="photo"') == 2
    assert page.split('class="bc-photos"')[1].split('data-bc-photo-pending')[0].count('data-photo-id') == 1
    _without_copy(env, item_id)
    assert _page(env, f'/collection/item/{item_id}').count('data-bm-pane="photo"') == 1      # once, not twice
