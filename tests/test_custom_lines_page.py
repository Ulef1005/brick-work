"""#1875: the open lines of custom sets on the page Unresolved items."""
import json
import re

from brickwork.core import custom_match
from brickwork.web import custom_lines
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_custom_set_add_page import CSV, HEADER, _add, _item_id, _ok, _rows, _state, _text, env  # noqa: F401
from tests.test_own_model_view import web  # noqa: F401

PAGE = '/manage/unresolved'
ANCHOR = '#custom-lines'
HOSTILE = '<img src=x onerror=1>'


def _made(env, content=CSV, file_name='dock.csv', **fields):
    return _item_id(_ok(_add(env, files={'parts_file': (content, file_name)}, **fields)))


def _page(env, url=PAGE):
    response = env['client'].get(url.split('#')[0])
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _section(page):
    found = re.search(r'<section class="cl-section".*?</section>', page, flags=re.S)
    return found.group(0) if found else ''


def _lines(env):
    return {line['raw_no']: line for line in custom_match.open_lines(env['db'])}


def _post(env, **fields):
    return env['client'].post(PAGE, data=dict(fields, csrf_token=env['token']))


def _flashed(env):
    with env['client'].session_transaction() as session:
        return [message for _, message in session.pop('_flashes', [])]


def _done(response):
    assert response.status_code == 302
    location = response.headers['Location']
    assert location.endswith(ANCHOR)
    return location, int(re.search(r'done=(\d+)', location).group(1))


def _pieces(env, set_id):
    [row] = _rows(env, 'SELECT coalesce(sum(p.quantity), 0) AS n FROM copy_part p JOIN copy c ON c.id=p.copy_id '
                       'WHERE c.item_id=? AND p.retired_at IS NULL', set_id)
    return row['n']


def _undo(env, event):
    response = _post(env, action='undo', event=str(event), line_undo='1')
    assert response.status_code == 302 and response.headers['Location'].endswith(PAGE + ANCHOR)


def test_the_lines_are_under_their_set(env):
    set_id = _made(env)
    page = _page(env)
    section = _section(page)
    assert f'id="set-{set_id}"' in section and f'href="/collection/item/{set_id}"' in section
    assert f'id="item-{set_id}"' not in page
    text = _text(section)
    for words in ('Lines of custom sets', 'Each answer here is saved at once and has its own Undo.', 'MOC-200 Dock', '3 lines · 9 parts', 'These were not found exactly, but similar parts were.',
                  'In the file: 2456x · colour 4', 'In the file: no-such · colour 4', '3 ×', '5 ×',
                  'The catalogue does not know this one. It does not count until you match it.'):
        assert words in text, words
    assert section.count('value="match_line"') == 3 and section.count('value="refuse_line"') == 2     # two lines and the shared form
    assert 'aria-label="Confirm 2456x"' in section and 'aria-label="Not this part: old77"' in section
    assert section.count('<template data-cl-form>') == 1 and section.count('data-cl-open') == 3
    assert 'class="bk-lead"' not in page and page.index('class="cl-section"') < page.index('class="bu-list"')
    assert 'bw-custom-lines.js' in page and 'bw-custom-lines.css' in page


def test_the_counts_and_the_empty_page(env, monkeypatch):
    monkeypatch.setattr('brickwork.core.admin.unresolved', lambda db, root: [])
    page = _page(env)
    assert 'save them all at once' in page
    assert 'id="custom-lines"' not in page and 'Nothing needs a decision.' in page and '0 items to decide' in _text(page)
    _made(env, (HEADER + '\nno-such,,4,1,False\n').encode())
    page = _page(env)
    text = _text(page)
    assert '1 item to decide' in text and '1 line · 1 part ' in text
    assert 'The catalogue does not know this one.' in text and 'similar part' not in _text(_section(page))
    assert 'save them all at once' not in page                     # it is about the other items, and there are none
    assert 'No other item needs a decision.' in page and 'Nothing needs a decision.' not in page
    _made(env, (HEADER + '\n2456x,,4,3,False\nno-such,,4,5,False\nno-more,,4,1,False\n').encode(), number='MOC-201', request='s' * 24)
    text = _text(_page(env))
    assert '4 items to decide' in text
    assert 'This was not found exactly, but a similar part was.' in text
    assert 'The catalogue does not know these. They do not count until you match them.' in text


def test_confirm_and_undo(env):
    set_id = _made(env)
    line, before = _lines(env)['2456x'], _pieces(env, set_id)
    location, event = _done(_post(env, action='match_line', line=str(line['id'])))
    assert '2456x' not in _lines(env)
    assert _pieces(env, set_id) == before + 3
    page = _page(env, location)
    assert f'name="event" value="{event}"' in _section(page) and 'name="line_undo" value="1"' in _section(page)
    assert page.count(f'name="event" value="{event}"') == 1
    _undo(env, event)
    assert _lines(env)['2456x']['state'] == 'inferred'
    assert _pieces(env, set_id) == before
    assert 'name="line_undo"' not in _page(env, location)


def test_not_this_part_and_undo(env):
    set_id = _made(env)
    line, before = _lines(env)['2456x'], _pieces(env, set_id)
    location, event = _done(_post(env, action='refuse_line', line=str(line['id'])))
    refused = _lines(env)['2456x']
    assert (refused['state'], refused['suggested']) == ('unmatched', None)
    assert _pieces(env, set_id) == before
    assert 'aria-label="Confirm 2456x"' not in _page(env, location)
    _undo(env, event)
    assert _lines(env)['2456x']['suggested'] == line['suggested']


def test_only_an_answer_to_a_line_is_offered_for_undo(env):
    made = _ok(_add(env, files={'parts_file': (CSV, 'dock.csv')}))
    assert 'name="line_undo"' not in _page(env, f'{PAGE}?done={made["event_id"]}')


def test_match_by_hand_and_the_refusals(env):
    set_id = _made(env)
    similar, line = _lines(env)['2456x']['suggested'], _lines(env)['no-such']
    fields = dict(action='match_line', by_hand='1', line=str(line['id']))
    item, colour = str(similar['item_id']), str(similar['color_id'])
    for sent, sentence in ((dict(fields, colour=colour), custom_match.CHOOSE_PART),
                           (dict(fields, item=item), custom_match.CHOOSE_COLOUR),
                           (dict(fields, item='x', colour=colour), 'Nothing was saved. Check the values and try again.'),
                           (dict(fields, item=item, colour='x'), 'Nothing was saved. Check the values and try again.'),
                           (dict(fields, line='x', item=item, colour=colour), 'Nothing was saved. Check the values and try again.')):
        _flashed(env)
        before = _state(env)
        response = _post(env, **sent)
        assert response.headers['Location'].endswith(PAGE + ANCHOR)
        assert _flashed(env) == ['Identity decision · ' + sentence]
        assert _state(env) == before
    before = _pieces(env, set_id)
    _done(_post(env, item=item, colour=colour, **fields))
    assert 'no-such' not in _lines(env)
    assert _pieces(env, set_id) == before + 5
    _flashed(env)
    state = _state(env)
    _post(env, item=item, colour=colour, **fields)
    assert _flashed(env) == ['Identity decision · ' + custom_match.ALREADY_MATCHED]
    assert _state(env) == state


def test_the_search_answers_the_fields_the_script_reads(env):
    _made(env)          # as on the real page: the search is asked for a line of an imported list, which has 3001 in it
    response = env['client'].get('/manage/add/search?type=part&q=3001&sort=number')
    assert response.status_code == 200
    items = response.get_json()['items']
    item = next((item for item in items if item['number'] == '3001'), None)
    assert item, items
    assert item['label'] == '3001 · BrickLink 2456x'
    assert item['name'] == 'Brick 2 x 4'
    assert isinstance(item['item_id'], int) and item['item_id'] > 0


def test_text_of_the_file_stays_text(env):
    escaped = '&lt;img src=x onerror=1&gt;'
    content = ('<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>' + escaped + '</ITEMID><COLOR>5</COLOR>'
               f'<ITEMNAME>{escaped}</ITEMNAME><QTY>1</QTY></ITEM></INVENTORY>').encode()
    _made(env, content, 'a.xml', name=HOSTILE)
    page = _page(env)
    assert HOSTILE not in page
    assert _section(page).count(escaped) >= 3


def test_a_read_only_installation_shows_the_lines_and_writes_nothing(env, monkeypatch):
    _made(env)
    line = _lines(env)['2456x']
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    before = _state(env)
    for action in ('match_line', 'refuse_line'):
        assert _post(env, action=action, line=str(line['id'])).status_code == 403
    assert _state(env) == before
    section = _section(_page(env))
    assert 'In the file:' in section
    for tag in ('<button', '<form', '<template'):
        assert tag not in section, tag


def test_the_batch_refuses_a_line(env):
    _made(env)
    line = _lines(env)['2456x']
    before = _state(env)
    for action in ('match_line', 'refuse_line'):
        response = _post(env, action='save_batch', changes=json.dumps([{'action': action, 'line': line['id']}]))
        assert response.status_code == 400 and response.json['error'] == 'Unknown action'
    assert _state(env) == before


def test_the_hub_and_the_head_count_the_lines(env):
    def counts():
        hub = _text(_page(env, '/manage/tools'))
        head = _text(_page(env))
        return int(re.search(r'(\d+) to decide', hub).group(1)), int(re.search(r'(\d+) items? to decide', head).group(1))

    hub, head = counts()
    _made(env)
    assert counts() == (hub + 3, head + 3)


def test_the_statements_do_not_grow_with_the_lines(env):
    def statements():
        seen = []
        env['db'].set_trace_callback(seen.append)
        try:
            found = custom_lines.groups(env['db'])
        finally:
            env['db'].set_trace_callback(None)
        return len(seen), sum(group['count'] for group in found)

    _made(env)
    few, lines = statements()
    for n in range(1, 4):
        _made(env, number=f'MOC-20{n}', request=str(n) * 24)
    many, more = statements()
    assert (lines, more) == (3, 12)
    assert many == few
