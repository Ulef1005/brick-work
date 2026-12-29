"""#470: a collection-list scope follows the Export page to the file (invented data)."""
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from brickwork.core import collection_export
from tests.test_export_page import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_export_page import core_file_bytes, csv_rows


FORMATS = '/workbench/sync/export/formats'
SETS = {'table': 'set', 'from': 'S'}
STAMP = '2026-11-30T00:00:00Z'


@pytest.fixture
def copies(coll):
    # Let the fixture writer materialize the set in main; catalogue and collection ids need not agree.
    ids = [coll.add_copy(condition=condition) for condition in ('used', 'used', 'new')]
    coll.db.execute('UPDATE main.item SET year=2025 WHERE id=(SELECT item_id FROM main.copy WHERE id=?)', (ids[0],))
    coll.db.commit()
    return ids


@pytest.fixture
def export_state(client, coll):
    from brickwork.web.export_page import _state

    def read(query, screen='choose'):
        with client.application.test_request_context(query_string=query):
            return _state(coll.db, 'formats', screen=screen)

    return read


def download(client, query):
    page = client.get(FORMATS + '/file', query_string=query)
    assert page.status_code == 200, page.get_data(as_text=True)
    return page


def href_params(href):
    """The query of an href as it appears in HTML: Flask escapes `&` to `&amp;` in attributes."""
    return parse_qs(urlsplit(unescape(href)).query)


@pytest.mark.parametrize('matching,not_matching', [({'f_year': '2025'}, {'f_year': '1900'}),
                                                   ({'q': '2070-1'}, {'q': 'no match'}),
                                                   ({'f_duplicates': 'true'}, {'f_duplicates': 'false'})])
def test_item_filters_export_every_copy(client, copies, matching, not_matching):
    page = download(client, dict(SETS, **matching))
    assert ['2070-1', '3'] in csv_rows(page.get_data(as_text=True))[1:]
    page = download(client, dict(SETS, **not_matching))
    assert not any(row[0] == '2070-1' for row in csv_rows(page.get_data(as_text=True))[1:])


def test_copy_filters_must_match_on_the_same_copy(client, coll, copies, export_state):
    storage = 'e4700000000000000000000000000001'
    coll.db.execute('INSERT INTO main.storage(id, short_id, name, created_at) VALUES (?, ?, ?, ?)',
                    (storage, '470', 'High shelf', STAMP))
    coll.db.executemany('UPDATE main.copy SET storage_id=? WHERE id=?', [(storage, copies[0]), (storage, copies[2])])
    coll.db.commit()

    for filters, count in (({'f_condition': 'used'}, 2), ({'f_storage': storage}, 2),
                           ({'f_condition': 'used', 'f_storage': storage}, 1)):
        page = download(client, dict(SETS, q='2070-1', **filters))
        assert csv_rows(page.get_data(as_text=True))[1:] == [['2070-1', str(count)]]

    query = dict(SETS, q='2070-1', f_condition='used', f_storage=storage)
    file = download(client, query)
    xml = download(client, dict(query, format='bricklink_xml'))
    assert xml.data == core_file_bytes(collection_export.to_xml(coll.db, 'set', [copies[0]])['content'])
    preview = client.get(FORMATS + '/preview', query_string=query)
    assert preview.status_code == 200 and '<td>2070-1</td>' in preview.get_data(as_text=True)
    assert client.get(FORMATS + '/result', query_string=query).status_code == 200

    for screen in ('choose', 'preview', 'run', 'result', 'file'):
        state = export_state(query, screen)
        assert state['built']['content'] == file.data
        assert state['scope_params'] == {'from': 'S', 'q': '2070-1', 'f_condition': 'used', 'f_storage': storage}
        assert state['scope_line'] == {'title': 'Sets', 'labels': ['“2070-1”', 'Used', 'High shelf'], 'count': 1}

    # The grouped row has both New and no storage, but no one copy has both.
    empty_query = dict(SETS, q='2070-1', f_condition='new', f_storage='null')
    empty = download(client, empty_query)
    assert csv_rows(empty.get_data(as_text=True)) == [['set_num', 'quantity']]
    preview = client.get(FORMATS + '/preview', query_string=empty_query)
    assert preview.status_code == 200 and 'The file would be empty.' in preview.get_data(as_text=True)
    assert export_state(empty_query)['scope_line']['count'] == 0


def test_flag_scope_uses_the_flag_name_and_only_its_copy(client, coll, copies, export_state):
    flag = 'e4700000000000000000000000000002'
    coll.db.execute('INSERT INTO main.flag(id, name, kind, shown_on_grid, system, created_at) VALUES (?, ?, ?, 1, 0, ?)',
                    (flag, 'Keep assembled', 'tag', STAMP))
    coll.db.execute('INSERT INTO main.copy_flag(copy_id, flag_id) VALUES (?, ?)', (copies[0], flag))
    coll.db.commit()

    query = dict(SETS, f_flag=flag)
    page = download(client, query)
    assert csv_rows(page.get_data(as_text=True))[1:] == [['2070-1', '1']]
    assert export_state(query)['scope_line']['labels'] == ['Keep assembled']


def test_two_flag_scope_requires_both_flags_on_the_same_copy(client, coll, copies, export_state):
    flag_a = 'e4700000000000000000000000000003'
    flag_b = 'e4700000000000000000000000000004'
    other = coll.add_copy('1000-1', condition='used')
    coll.db.executemany(
        'INSERT INTO main.flag(id, name, kind, shown_on_grid, system, created_at) VALUES (?, ?, ?, 1, 0, ?)',
        [(flag_a, 'Alpha', 'tag', STAMP), (flag_b, 'Beta', 'status', STAMP)],
    )
    coll.db.executemany(
        'INSERT INTO main.copy_flag(copy_id, flag_id) VALUES (?, ?)',
        [(copies[0], flag_a), (copies[1], flag_a), (copies[1], flag_b), (other, flag_b)],
    )
    coll.db.commit()

    query = [('table', 'set'), ('from', 'S'), ('f_flag', flag_a), ('f_flag', flag_b)]
    reverse_query = [('table', 'set'), ('from', 'S'), ('f_flag', flag_b), ('f_flag', flag_a)]

    choose = client.get(FORMATS, query_string=query)
    assert choose.status_code == 200
    text = choose.get_data(as_text=True)
    assert 'Alpha' in text and 'Beta' in text and '1 line in the file' in text

    go = client.get('/workbench/sync/export/go', query_string=[('kind', 'formats')] + query)
    assert go.status_code == 302
    assert urlsplit(go.location).path == FORMATS
    assert parse_qs(urlsplit(go.location).query)['f_flag'] == [flag_a, flag_b]

    page = download(client, query)
    assert csv_rows(page.get_data(as_text=True))[1:] == [['2070-1', '1']]
    state = export_state(query)
    assert state['scope_params'] == {'from': 'S', 'f_flag': [flag_a, flag_b]}
    assert state['scope_line'] == {'title': 'Sets', 'labels': ['Alpha', 'Beta'], 'count': 1}

    reversed_page = download(client, reverse_query)
    assert csv_rows(reversed_page.get_data(as_text=True))[1:] == [['2070-1', '1']]
    assert export_state(reverse_query)['scope_line'] == {'title': 'Sets', 'labels': ['Beta', 'Alpha'], 'count': 1}

    preview = client.get(FORMATS + '/preview', query_string=query)
    assert preview.status_code == 200
    result_links = [href for href in re.findall(r'href="([^"]+)"', preview.get_data(as_text=True)) if '/result' in href]
    assert result_links
    for href in result_links:
        assert href_params(href)['f_flag'] == [flag_a, flag_b]

    repeated_single = [('table', 'set'), ('from', 'S'), ('f_flag', flag_a), ('f_flag', flag_a)]
    assert export_state(repeated_single)['scope_params'] == {'from': 'S', 'f_flag': flag_a}
    assert csv_rows(download(client, repeated_single).get_data(as_text=True))[1:] == [['2070-1', '2']]


def test_no_filters_and_mismatched_list_export_the_whole_table(client, copies, export_state):
    whole = download(client, {'table': 'set'}).data
    assert download(client, SETS).data == whole
    assert download(client, {'table': 'set', 'q': 'no match'}).data == whole
    mismatch = {'table': 'set', 'from': 'P', 'q': 'no match', 'f_stock': 'sets'}
    assert download(client, mismatch).data == whole
    state = export_state(mismatch)
    assert state['scope_params'] == {} and state['scope_line'] is None


def test_own_csv_ignores_list_parameters(client, copies):
    path = '/workbench/sync/export/own_csv/file'
    whole = client.get(path, query_string={'table': 'set'})
    scoped = client.get(path, query_string=dict(SETS, q='no match', f_unknown='yes'))
    assert whole.status_code == scoped.status_code == 200
    assert scoped.data == whole.data


def test_go_preserves_the_collection_scope(client, coll):
    query = {'table': 'part', 'from': 'P', 'q': '2 x 4', 'f_stock': 'loose'}
    page = client.get('/workbench/sync/export/go', query_string=dict(query, kind='formats'))
    assert page.status_code == 302
    location = urlsplit(page.location)
    assert location.path == FORMATS and parse_qs(location.query) == {key: [value] for key, value in query.items()}


@pytest.mark.parametrize('filters', [{'f_stock': 'sets'}, {'f_not_a_filter': 'yes'}, {'f_duplicates': 'maybe'}])
def test_unsupported_filters_show_the_choose_warning(client, coll, filters):
    query = {'table': 'part', 'from': 'P', **filters}
    for step in ('', '/preview', '/result', '/file'):
        page = client.get(FORMATS + step, query_string=query)
        assert page.status_code == 400, step
        text = page.get_data(as_text=True)
        assert 'data-screen="choose"' in text and 'role="alert"' in text


def test_stock_scope_exports_more_than_two_hundred_instances(client, coll, export_state):
    # A wish materializes the catalogue part and colour; use the ids written to the collection.
    wish = coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'), quantity=1)
    item, colour = coll.db.execute('SELECT item_id, color_id FROM main.wish WHERE id=?', (wish,)).fetchone()
    lots = [f'e470a{i:027x}' for i in range(201)]
    coll.db.executemany('INSERT INTO main.lot(id, name, created_at, updated_at) VALUES (?, ?, ?, ?)',
                        [(lot, f'Export lot {i}', STAMP, STAMP) for i, lot in enumerate(lots)])
    coll.db.executemany('''INSERT INTO main.stock(id, kind, item_id, color_id, quantity, condition, lot_id, created_at, updated_at)
                          VALUES (?, 'part', ?, ?, 1, 'used', ?, ?, ?)''',
                        [(f'e470b{i:027x}', item, colour, lot, STAMP, STAMP) for i, lot in enumerate(lots)])
    coll.db.commit()

    query = {'table': 'part', 'from': 'P', 'f_stock': 'loose', 'f_item_no': '3001', 'f_condition': 'used', 'f_lot': 'any'}
    page = download(client, query)
    lines = csv_rows(page.get_data(as_text=True))[1:]
    # Rebrickable merges all 201 stock rows to one line of this item and colour.
    assert lines == [['3001', '4', '201']]
    preview = client.get(FORMATS + '/preview', query_string=query)
    assert preview.status_code == 200
    assert re.search(rf'\b{len(lines)} \w+ in all', preview.get_data(as_text=True))
    state = export_state(query, 'preview')
    assert state['built']['count'] == len(lines)
    assert state['scope_line'] == {'title': 'Parts', 'labels': ['3001', 'Used', 'In a lot'], 'count': 1}


def test_choose_scope_line_with_filter(client, copies, export_state):
    query = dict(SETS, f_condition='used')
    page = client.get(FORMATS, query_string=query)
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    state = export_state(query)
    assert state['scope_line'] == {'title': 'Sets', 'labels': ['Used'], 'count': 1}
    assert 'From the Sets list, filtered: Used · 1 line in the file' in text


def test_choose_scope_line_without_filter(client, copies):
    page = client.get(FORMATS, query_string=SETS)
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'From the Sets list · 1 line in the file' in text
    assert ', filtered:' not in text
    assert 'Use the whole table' not in text


def test_choose_scope_line_omitted_when_no_list_scope(client, copies):
    page = client.get(FORMATS, query_string={'table': 'set'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'line in the file' not in text
    assert 'Use the whole table' not in text


def test_choose_scope_line_uses_the_preview_count(client, copies, export_state):
    query = dict(SETS, f_condition='used')
    state = export_state(query, 'preview')
    assert state['built']['count'] == 1
    page = client.get(FORMATS, query_string=query)
    assert f"· {state['built']['count']} line in the file" in page.get_data(as_text=True)


def test_choose_whole_table_link_drops_the_list_scope(client, copies):
    query = dict(SETS, q='2070-1', f_condition='used')
    page = client.get(FORMATS, query_string=query)
    text = page.get_data(as_text=True)
    link = re.search(r'<a[^>]*href="([^"]+)"[^>]*>Use the whole table</a>', text)
    assert link, text
    location = urlsplit(unescape(link.group(1)))
    assert location.path == FORMATS
    assert parse_qs(location.query) == {'table': ['set'], 'format': ['rebrickable_csv']}


def test_whole_table_link_keeps_the_format_and_a_typed_name(client, copies):
    query = dict(SETS, f_condition='used', format='bricklink_xml', name='my-sets')
    text = client.get(FORMATS, query_string=query).get_data(as_text=True)
    link = re.search(r'<a[^>]*href="([^"]+)"[^>]*>Use the whole table</a>', text)
    assert link, text
    carried = parse_qs(urlsplit(unescape(link.group(1))).query)
    assert carried['format'] == ['bricklink_xml'] and carried['name'] == ['my-sets']
    assert 'from' not in carried and not any(key.startswith('f_') for key in carried)


def test_choose_form_carries_the_list_scope(client, copies):
    query = dict(SETS, q='2070-1', f_condition='used')
    page = client.get(FORMATS, query_string=query)
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    for key in ('from', 'q', 'f_condition'):
        assert f'<input type="hidden" name="{key}" value="{query[key]}">' in text


def test_list_scope_is_carried_on_the_later_links(client, copies):
    query = dict(SETS, q='2070-1', f_condition='used')
    preview = client.get(FORMATS + '/preview', query_string=query)
    assert preview.status_code == 200
    result_links = [href for href in re.findall(r'href="([^"]+)"', preview.get_data(as_text=True)) if '/result' in href]
    assert result_links
    for href in result_links:
        params = href_params(href)
        assert params['from'] == ['S'] and params['q'] == ['2070-1'] and params['f_condition'] == ['used']

    result = client.get(FORMATS + '/result', query_string=query)
    assert result.status_code == 200
    file_links = [href for href in re.findall(r'href="([^"]+)"', result.get_data(as_text=True)) if '/file' in href]
    assert file_links
    for href in file_links:
        params = href_params(href)
        assert params['from'] == ['S'] and params['q'] == ['2070-1'] and params['f_condition'] == ['used']
