"""#1877: the server part of the New version page of a custom set."""
import html as html_lib
import io
import json
import re
import sqlite3

import pytest

from brickwork import limits
from brickwork.core import add, collection, custom_items, custom_version, lending, workbench
from brickwork.core.errors import CatalogueNotLoaded
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, fetched
from brickwork.store4.connect import now
from brickwork.web import custom_version_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_custom_items_match import _mark
from tests.test_custom_set_add_page import CSV, HEADER, _add, _item_id, _ok, _rows, _state, _text, env  # noqa: F401
from tests.test_own_model_view import web  # noqa: F401


def _csv(*lines):
    return '\n'.join((HEADER, *lines, '')).encode()


LIST_A = _csv('3001,,4,4,False', '3023,,4,2,False')
LIST_B = _csv('3001,,4,1,False', '3001,,4,5,True')                      # against A: one different, one new, one removed
ONE = _csv('3001,,4,2,False')
TWO = _csv('3001,,4,2,False', '3023,,4,1,False')
THREE = _csv('3001,,4,2,False', '3023,,4,1,False', '3001,,4,1,True')
KEY = 'v' * 24


def _url(item_id):
    return f'/collection/item/{item_id}/new-version'


def _post(env, item_id, step, content=None, name='b.csv', *, token=None, headers=None, **fields):
    data = dict(fields, csrf_token=env['token'] if token is None else token)
    if content is not None:
        data['parts_file'] = (io.BytesIO(content), name)
    return env['client'].post(f'{_url(item_id)}/{step}', data=data, headers=headers, content_type='multipart/form-data')


def _compare(env, item_id, content, **fields):
    return _ok(_post(env, item_id, 'compare', content, **fields))


def _import(env, item_id, content, *, key=KEY, **fields):
    """Compare, then import what was compared."""
    shown = _compare(env, item_id, content)
    base = shown['base_version_id']
    data = dict(parts_digest=shown['digest'], base_version_id='' if base is None else str(base), request=key)
    return _post(env, item_id, 'import', content, **{**data, **fields})


def _set(env, content=LIST_A, **fields):
    files = None if content is None else {'parts_file': (content, 'a.csv')}
    return _item_id(_ok(_add(env, files=files, **fields)))


def _copies(env, item_id):
    return [row['id'] for row in _rows(env, 'SELECT id FROM copy WHERE item_id=? ORDER BY rowid', item_id)]


def _second_copy(env, item_id):
    return copies.create_copy(env['db'], item_id, None, via='app')['copy']['id']


def _archive(env, copy_id, stamp):
    with transaction(env['db']):
        env['db'].execute('UPDATE copy SET archived_at=? WHERE id=?', (stamp, copy_id))


def _lines(env, copy_id):
    found = _rows(env, 'SELECT quantity, is_spare FROM copy_part WHERE copy_id=? AND retired_at IS NULL', copy_id)
    return sorted((row['quantity'], row['is_spare']) for row in found)


def _versions(env, item_id):
    return _rows(env, 'SELECT * FROM custom_item_version WHERE item_id=? ORDER BY seq', item_id)


def _undo(env, event_id):
    return env['client'].post('/collection/save/undo', json={'event_id': event_id, 'csrf_token': env['token']})


def _refusal(env, response, key, sentence):
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.json == {'error': sentence, 'refusals': {key: sentence}}


# ---------- the page ----------

def test_the_page_of_a_set_with_a_list(env):
    item_id = _set(env)
    response = env['client'].get(_url(item_id))
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    page = response.get_data(as_text=True)
    text = _text(page)
    for words in ('Collection · Sets', 'New version', 'Dock · MOC-200. What the new parts list would change.', 'The file', 'Choose file',
                  'BrickLink XML, Rebrickable CSV, LDraw (.ldr, .mpd) or BrickLink Studio (.io).', 'What happens to your copy',
                  'One Undo brings the old parts list back.', 'Cancel', 'Replace parts list'):
        assert words in text, words
    assert re.search(r'<title>[^<]*· New version', page)
    assert page.index('<h1') < page.index('<h2')
    assert f'data-compare-url="{_url(item_id)}/compare"' in page and f'data-import-url="{_url(item_id)}/import"' in page
    assert re.search(rf'<a class="k-back" href="/collection/item/{item_id}">', page)
    assert f'<a class="button" href="/collection/item/{item_id}">Cancel</a>' in page
    assert re.search(r'<button[^>]*id="cs-import" disabled>', page)
    assert re.search(r'id="cs-result"[^>]*\shidden', page)
    assert re.search(r'id="bw-custom-set"[^>]*\sdata-version\s', page)
    assert f'data-bad-file="{custom_items.BAD_FILE}"' in html_lib.unescape(page)
    assert f'data-too-large="{custom_items.FILE_TOO_LARGE}"' in html_lib.unescape(page)
    assert re.search(r'data-request="[A-Za-z0-9_-]{20,64}"', page) and re.search(r'data-csrf="[^"]+"', page)
    assert page.index('bw-custom-parts.js') < page.index('bw-custom-version.js') and 'bw-custom-set.css' in page
    ids = ['cs-lead', 'cs-status', 'cs-title-2', 'cs-error-parts', 'cs-result', 'cs-info', 'cs-none', 'cs-lines', 'cs-check',
           'cs-unmatched', 'cs-new', 'cs-removed', 'cs-different', 'cs-copies', 'cs-copies-title', 'cs-copies-text', 'cs-undo-text',
           'cs-error-import', 'cs-import']
    ids += [f'cs-parts-{name}' for name in ('file', 'pick', 'choose', 'chosen', 'name', 'change')]
    ids += [f'cs-check-{name}' for name in ('title', 'text', 'rows', 'more', 'all')]
    ids += [f'cs-unmatched-{name}' for name in ('title', 'text', 'rows', 'more')]
    ids += [f'cs-{group}-{name}' for group in ('new', 'removed', 'different') for name in ('title', 'rows', 'more')]
    for name in ids:
        assert page.count(f' id="{name}"') == 1, name
    for name in ('cs-skip', 'cs-parts-facts'):
        assert f'id="{name}"' not in page
    order = ['cs-result', 'cs-info', 'cs-none', 'cs-check', 'cs-unmatched', 'cs-new', 'cs-removed', 'cs-different', 'cs-copies',
             'cs-undo-text', 'cs-error-import', 'cs-import']
    assert sorted(order, key=lambda name: page.index(f' id="{name}"')) == order


def test_the_page_of_a_set_without_a_list(env):
    item_id = _set(env, None)
    page = env['client'].get(_url(item_id)).get_data(as_text=True)
    text = _text(page)
    for words in ('Import a parts list', 'Dock · MOC-200', 'One Undo takes everything back.', 'Import parts list'):
        assert words in text, words
    for words in ('New version', 'What the new parts list would change', 'Replace parts list', 'brings the old parts list back'):
        assert words not in text, words
    assert re.search(r'<title>[^<]*· Import a parts list', page)


def test_the_add_page_loads_the_shared_script_first(env):
    page = env['client'].get('/manage/add/custom').get_data(as_text=True)
    assert page.index('bw-custom-parts.js') < page.index('bw-custom-set.js')


def test_a_hostile_set_name_is_escaped(env):
    item_id = _set(env, name='<script>alert(1)</script>')
    page = env['client'].get(_url(item_id)).get_data(as_text=True)
    assert '<script>alert' not in page and '&lt;script&gt;alert(1)' in page


def test_only_a_live_custom_set_has_the_page(env):
    with transaction(env['db']):
        normal = fetched.create_local_item(env['db'], kind='set', born_provider=None, born_namespace=None, born_key=None,
                                           name='Normal', kind_source='manual', events=None)
    made = _ok(_add(env))
    _ok(env['client'].post('/manage/add/custom/undo', data={'event_id': made['event_id'], 'csrf_token': env['token']}))
    for item_id in (normal, 999999, _item_id(made)):
        assert env['client'].get(_url(item_id)).status_code == 404, item_id
        assert _post(env, item_id, 'compare', LIST_A).status_code == 404, item_id
        assert _post(env, item_id, 'import', LIST_A, request=KEY, parts_digest='0' * 64).status_code == 404, item_id


def test_the_navigation_marks_sets(env):
    page = env['client'].get(_url(_set(env))).get_data(as_text=True)
    current = [_text(link) for link in re.findall(r'<a\b[^>]*aria-current="[^"]*"[^>]*>(.*?)</a>', page, flags=re.S)]
    assert any(label.startswith('Sets') for label in current)
    assert 'Tools & Admin' not in current


def test_the_page_shows_the_catalogue_notice(env, monkeypatch):
    item_id = _set(env)

    def missing(db):
        raise CatalogueNotLoaded('No catalogue here.')

    monkeypatch.setattr(add, 'require_catalogue', missing)
    assert 'No catalogue here.' in env['client'].get(_url(item_id)).get_data(as_text=True)


def test_the_page_shows_the_database_notice(env, monkeypatch):
    item_id = _set(env)

    def broken(**_):
        raise sqlite3.OperationalError('gone')

    monkeypatch.setattr(custom_version_views, '_add_database', broken)
    response = env['client'].get(_url(item_id))
    assert response.status_code == 200 and 'Brick Work database is not available.' in response.get_data(as_text=True)


# ---------- the comparison ----------

def test_the_comparison_gives_the_groups_and_writes_nothing(env):
    item_id = _set(env)
    before = _state(env)
    shown = _compare(env, item_id, LIST_B)
    assert _state(env) == before
    assert set(shown) == {'format', 'digest', 'base_version_id', 'lines', 'parts', 'to_confirm', 'not_matched', 'new', 'different',
                          'removed', 'copies_text'}
    assert (shown['format'], shown['lines'], shown['parts']) == ('Rebrickable CSV', 2, 6)
    assert shown['base_version_id'] == _versions(env, item_id)[0]['id']
    for group, number, is_spare, old, new, pieces in (('new', '3001', True, 0, 5, 5), ('different', '3001', False, 4, 1, 3),
                                                      ('removed', '3023', False, 2, 0, 2)):
        [entry] = shown[group]['entries']
        assert (shown[group]['lines'], shown[group]['pieces']) == (1, pieces), group
        assert (entry['item']['number'], entry['is_spare'], entry['before'], entry['after']) == (number, is_spare, old, new), group
        assert set(entry['item']) == {'id', 'kind', 'number', 'name', 'color'} and set(entry['item']['color']) == {'id', 'name'}
    [text] = shown['copies_text']
    assert text.startswith('The 2 new and different lines need a check again. Parts it no longer needs move to your loose stock')


def test_choices_change_the_groups(env):
    item_id = _set(env, ONE)
    before = _state(env)
    open_lines = _compare(env, item_id, CSV)
    assert (open_lines['lines'], open_lines['parts']) == (4, 11)
    assert (open_lines['to_confirm']['lines'], open_lines['not_matched']['lines']) == (2, 1)
    assert [open_lines[group]['lines'] for group in ('new', 'different', 'removed')] == [0, 0, 0]
    choices = json.dumps([{'position': 1, 'answer': 'confirm'}, {'position': 2, 'answer': 'confirm'}])
    answered = _compare(env, item_id, CSV, choices=choices, parts_digest=open_lines['digest'])
    assert [(entry['before'], entry['after']) for entry in answered['different']['entries']] == [(2, 5)]
    assert [(entry['item']['number'], entry['after']) for entry in answered['new']['entries']] == [('3023', 1)]
    assert _state(env) == before


def test_the_sentences_for_one_and_two_equal_copies_and_none(env):
    item_id = _set(env, ONE)
    [one] = _compare(env, item_id, TWO)['copies_text']
    assert one.endswith(' keeps its check marks on the 1 line that stays the same. The 1 new or different line needs a check again.')
    second = _second_copy(env, item_id)
    assert _compare(env, item_id, TWO)['copies_text'] == [
        'Your 2 copies keep their check marks on the 1 line that stays the same. The 1 new or different line needs a check again.']
    for copy_id in (_copies(env, item_id)[0], second):
        _archive(env, copy_id, now())
    assert _compare(env, item_id, TWO)['copies_text'] == ['You have no copy of this set. Only the parts list changes.']


def test_copies_with_different_versions_have_a_sentence_each(env):
    item_id = _set(env, ONE)
    second = _second_copy(env, item_id)
    _archive(env, second, now())
    _ok(_import(env, item_id, TWO))
    _archive(env, second, None)
    texts = _compare(env, item_id, THREE)['copies_text']
    assert len(texts) == 2
    assert any('the 2 lines that stay the same. The 1 new or different line needs' in text for text in texts)
    assert any('the 1 line that stays the same. The 2 new and different lines need' in text for text in texts)


OLDER = 'Copy 2 still has an older parts list. Import the parts list again to bring it up to date.'
UNKNOWN = _csv('3001,,4,4,False', '3023,,4,2,False', 'x-two,,4,1,False')   # against A: only a line that is not matched


def _older_second_copy(env, content):
    """A set on `content`, imported while its second copy was removed; the restored copy still holds LIST_A."""
    item_id = _set(env)
    second = _second_copy(env, item_id)
    _archive(env, second, now())
    _ok(_import(env, item_id, content))
    _archive(env, second, None)
    return item_id


def _changed_lines(shown):
    return [shown[group]['lines'] for group in ('new', 'different', 'removed')]


def test_the_same_list_names_the_older_copy_first(env):
    item_id = _older_second_copy(env, LIST_B)
    before = _state(env)
    shown = _compare(env, item_id, LIST_B)
    assert _state(env) == before
    assert _changed_lines(shown) == [0, 0, 0]
    assert shown['copies_text'] == [
        OLDER,
        'Copy 1 keeps its check marks on the 2 lines that stay the same.',
        'The 2 new and different lines of Copy 2 need a check again. '
        'Parts it no longer needs move to your loose stock; 5 of them were never checked.',
    ]


def test_an_older_copy_is_named_though_no_line_of_it_changes(env):
    item_id = _older_second_copy(env, UNKNOWN)
    shown = _compare(env, item_id, UNKNOWN)
    assert _changed_lines(shown) == [0, 0, 0]
    assert shown['copies_text'] == [OLDER, 'Your 2 copies keep their check marks on the 2 lines that stay the same.']


@pytest.mark.parametrize('content, changed', [
    (_csv('3001,,4,4,False', '3023,,4,2,False', '3001,,4,1,True'), [1, 0, 0]),
    (_csv('3001,,4,3,False', '3023,,4,2,False'), [0, 1, 0]),
    (_csv('3001,,4,4,False'), [0, 0, 1]),
])
def test_a_file_with_differences_does_not_name_the_older_copy(env, content, changed):
    item_id = _older_second_copy(env, UNKNOWN)
    shown = _compare(env, item_id, content)
    assert _changed_lines(shown) == changed
    assert shown['copies_text'] and not any('older parts list' in text for text in shown['copies_text'])


def test_no_older_copy_adds_nothing(env):
    item_id = _set(env)
    [copy_id] = _copies(env, item_id)
    shown = _compare(env, item_id, UNKNOWN)
    assert _changed_lines(shown) == [0, 0, 0]
    assert shown['copies_text'] == [f'{_label(env, [copy_id], copy_id)} keeps its check marks on the 2 lines that stay the same.']


@pytest.mark.parametrize('content, start, end', [
    (ONE, 'The 1 line of ', ' needs a check.'),
    (LIST_B, 'The 2 lines of ', ' need a check.'),
])
def test_the_first_list(env, content, start, end):
    item_id = _set(env, None)
    shown = _compare(env, item_id, content)
    assert shown['base_version_id'] is None
    [text] = shown['copies_text']
    assert text.startswith(start) and text.endswith(end)
    _archive(env, _copies(env, item_id)[0], now())
    assert _compare(env, item_id, content)['copies_text'] == []


@pytest.mark.parametrize('content, name', [
    (b'not a model', 'a.io'), (b'', 'a.csv'), ((HEADER + '\n').encode(), 'a.csv'), (None, None),
])
def test_an_unreadable_file_is_refused_as_on_add(env, content, name):
    item_id = _set(env)
    data = {'csrf_token': env['token']}
    if content is not None:
        data['parts_file'] = (io.BytesIO(content), name)
    on_add = env['client'].post('/manage/add/custom/parts', data=data, content_type='multipart/form-data')
    before = _state(env)
    response = _post(env, item_id, 'compare', content, name)
    _refusal(env, response, 'parts', on_add.json['refusals']['parts'])
    if content is None:
        assert response.json['error'] == custom_items.BAD_FILE
    response = _post(env, item_id, 'import', content, name, request=KEY, parts_digest='0' * 64)
    assert response.status_code == 400 and set(response.json['refusals']) == {'import'}
    assert _state(env) == before


# ---------- refusals ----------

def _refused_both(env, item_id, content, sentence):
    base = str(_versions(env, item_id)[-1]['id'])
    before = _state(env)
    _refusal(env, _post(env, item_id, 'compare', content), 'parts', sentence)
    digest = custom_items.previewed_parts(env['db'], content, 'b.csv')['digest']
    response = _post(env, item_id, 'import', content, request=KEY, parts_digest=digest, base_version_id=base)
    _refusal(env, response, 'import', sentence)
    assert _state(env) == before


def test_the_same_file_is_refused(env):
    _refused_both(env, _set(env), LIST_A, custom_version.SAME_FILE.format(name='Dock'))


def _four(env, copy_id):
    """The copy's line of four pieces."""
    [row] = _rows(env, 'SELECT * FROM copy_part WHERE copy_id=? AND quantity=4 AND retired_at IS NULL', copy_id)
    return row


def _label(env, ids, copy_id):
    return workbench._reader_label(collection.copy_labels(env['db'], ids)[copy_id])


def test_lent_parts_are_refused(env):
    item_id = _set(env)
    donor = _second_copy(env, item_id)
    _mark(env['db'], _four(env, donor), checked=1)
    lending.part_out(env['db'], donor, 'keep')
    lending.lend(env['db'], _four(env, donor)['id'], 1, to_loose=True)
    _refused_both(env, item_id, LIST_B, custom_version.LENT.format(copy=_label(env, _copies(env, item_id), donor)))


def test_a_copy_that_borrows_is_refused(env):
    item_id = _set(env)
    [borrower] = _copies(env, item_id)
    [donor] = _copies(env, _set(env, LIST_A, request='s' * 24, name='Donor', number='MOC-201'))
    _mark(env['db'], _four(env, donor), checked=1)
    lending.part_out(env['db'], donor, 'keep')
    _mark(env['db'], _four(env, borrower), missing=1)
    lending.lend(env['db'], _four(env, donor)['id'], 1, to_copy_part_id=_four(env, borrower)['id'])
    _refused_both(env, item_id, LIST_B, custom_version.BORROWS.format(copy=_label(env, [borrower], borrower)))


def test_a_sealed_copy_is_refused(env):
    item_id = _set(env)
    sealed = _second_copy(env, item_id)
    with transaction(env['db']):
        env['db'].execute("UPDATE copy SET completeness='sealed', completeness_source='manual' WHERE id=?", (sealed,))
    _refused_both(env, item_id, LIST_B, custom_version.SEALED.format(copy=_label(env, _copies(env, item_id), sealed)))


def test_a_changed_file_is_refused(env):
    item_id = _set(env)
    before = _state(env)
    _refusal(env, _post(env, item_id, 'compare', LIST_B, parts_digest='0' * 64), 'parts', custom_items.CHANGED_FILE)
    for digest in ('0' * 64, ''):
        _refusal(env, _import(env, item_id, LIST_B, parts_digest=digest), 'import', custom_items.CHANGED_FILE)
    assert _state(env) == before


@pytest.mark.parametrize('base, sentence', [
    ('old', custom_version.STALE), ('', custom_version.STALE), ('x', custom_items.CHANGED_FILE), ('-1', custom_items.CHANGED_FILE),
    ('9' * 5000, custom_items.CHANGED_FILE),
])
def test_another_base_version_is_refused(env, base, sentence):
    item_id = _set(env)
    old = _compare(env, item_id, LIST_B)['base_version_id']
    _ok(_import(env, item_id, TWO, key='w' * 24))
    before = _state(env)
    response = _import(env, item_id, LIST_B, base_version_id=str(old) if base == 'old' else base)
    _refusal(env, response, 'import', sentence)
    assert _state(env) == before


@pytest.mark.parametrize('key', ['', 'k' * 19, 'k' * 65, 'not a key ' * 3])
def test_a_bad_request_key_is_refused(env, key):
    item_id = _set(env)
    before = _state(env)
    _refusal(env, _import(env, item_id, LIST_B, key=key), 'import', custom_items.USED_REQUEST)
    assert _state(env) == before


# ---------- the import and its Undo ----------

def test_the_import_replaces_the_list_once_and_undo_brings_it_back(env):
    item_id = _set(env)
    [copy_id] = _copies(env, item_id)
    first = _ok(_import(env, item_id, LIST_B))
    assert set(first) == {'message', 'url', 'event_id'}
    assert (first['message'], first['url']) == ('The parts list of Dock was replaced.', f'/collection/item/{item_id}')
    assert _lines(env, copy_id) == [(1, 0), (5, 1)]
    after = _state(env)
    assert _ok(_post(env, item_id, 'import', request=KEY)) == first                 # no file is looked at
    assert _state(env) == after
    assert len(_versions(env, item_id)) == 2
    _ok(_undo(env, first['event_id']))
    assert _lines(env, copy_id) == [(2, 0), (4, 0)]
    assert [(v['seq'], v['is_latest']) for v in _versions(env, item_id)] == [(1, 1), (2, 0)]


def test_the_first_list_is_imported(env):
    item_id = _set(env, None)
    first = _ok(_import(env, item_id, ONE))
    assert first['message'] == 'The parts list of Dock was imported.'
    assert _lines(env, _copies(env, item_id)[0]) == [(2, 0)]
    assert _ok(_import(env, item_id, TWO, key='w' * 24))['message'] == 'The parts list of Dock was replaced.'
    assert _ok(_post(env, item_id, 'import', request=KEY)) == first


def test_a_first_list_after_an_undone_one_is_imported_again(env):
    item_id = _set(env, None)
    _ok(_undo(env, _ok(_import(env, item_id, ONE))['event_id']))
    assert _ok(_import(env, item_id, ONE, key='w' * 24))['message'] == 'The parts list of Dock was imported.'


def test_undo_after_the_moved_parts_were_used(env):
    item_id = _set(env)
    made = _ok(_import(env, item_id, LIST_B))
    with transaction(env['db']):
        env['db'].execute("UPDATE stock SET quantity=quantity-1 WHERE kind='part' AND archived_at IS NULL AND quantity>1")
    before = _state(env)
    response = _undo(env, made['event_id'])
    assert response.status_code == 400 and response.json['message'] == custom_version.USED_SINCE
    assert _state(env) == before


def test_the_same_file_brings_an_older_copy_up_to_date(env):
    item_id = _set(env)
    second = _second_copy(env, item_id)
    _archive(env, second, now())
    _ok(_import(env, item_id, LIST_B))
    _archive(env, second, None)
    assert _lines(env, second) == [(2, 0), (4, 0)]
    assert _ok(_import(env, item_id, LIST_B, key='w' * 24))['message'] == 'The parts list of Dock was replaced.'
    assert _lines(env, second) == [(1, 0), (5, 1)]
    [copy] = _rows(env, 'SELECT custom_version_id FROM copy WHERE id=?', second)
    assert copy['custom_version_id'] == _versions(env, item_id)[-1]['id']


# ---------- who may, and how large ----------

def test_a_viewer_gets_no_page_and_no_write(env, monkeypatch):
    item_id = _set(env)
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    before = _state(env)
    assert env['client'].get(_url(item_id)).status_code == 403
    for step in ('compare', 'import'):
        assert _post(env, item_id, step, LIST_B, request=KEY).status_code == 403, step
    assert _state(env) == before


@pytest.mark.parametrize('step', ['compare', 'import'])
def test_both_posts_need_the_token_and_the_own_origin(env, step):
    item_id = _set(env)
    before = _state(env)
    assert _post(env, item_id, step, LIST_B, request=KEY, token='wrong').status_code == 400
    assert _post(env, item_id, step, LIST_B, request=KEY, headers={'Origin': 'https://elsewhere.example'}).status_code == 403
    assert _state(env) == before


@pytest.mark.parametrize('step', ['compare', 'import'])
def test_the_body_limits(app4, step):  # noqa: F811
    with app4.test_request_context(f'/collection/item/7/new-version/{step}', method='POST',
                                   content_type='multipart/form-data; boundary=x'):
        assert limits.body_limit() == 5 * limits.MB + limits.FRAMING
    with app4.test_request_context(f'/collection/item/\u0667/new-version/{step}', method='POST',      # the route takes any decimal digit
                                   content_type='multipart/form-data; boundary=x'):
        assert limits.body_limit() == 5 * limits.MB + limits.FRAMING
    with app4.test_request_context(f'/collection/item/7/other/{step}', method='POST',
                                   content_type='multipart/form-data; boundary=x'):
        assert limits.body_limit() == limits.upload_limit()
