"""#1975: the Fan builds cell in Tools & Admin > Refresh. Page side only; invented builds only, no network."""
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.error import URLError

from bs4 import BeautifulSoup
import pytest

from brickwork.core import omr_list, omr_source, site_builds
from brickwork.core.connect import connect
from brickwork.store4.omr import OmrHttpStatus
from brickwork.web.formatting import short_stamp
from tests.app4 import Coll, app4, client, coll, csrf, pair  # noqa: F401
from tests.test_site_builds import Source, _build, _file, _refuse_network

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fan_state(monkeypatch, tmp_path):
    """Fetching on, no network, media root in `tmp_path`, a fixed UTC clock and a clean cache before and after."""
    omr_list.reset()
    monkeypatch.setattr(site_builds, 'ADAPTER', None)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.setenv('BW_MEDIA_PATH', str(tmp_path))
    monkeypatch.setattr(omr_list, 'media_root', lambda db: tmp_path)
    monkeypatch.setattr(omr_list, 'utcnow', lambda: NOW)
    yield tmp_path
    omr_list.reset()


def _use(monkeypatch, *replies):
    source = Source(*replies)
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    return source


def _seed(monkeypatch, db, *builds):
    _use(monkeypatch, _file(*builds))
    result = site_builds.fetch_list(db)
    assert result['result'] == 'fetched'
    return result


def hub(client):
    response = client.get('/manage/tools')
    assert response.status_code == 200
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def fan_cell(soup):
    cells = soup.select('#refresh .bw-refresh-cell')
    assert len(cells) == 4
    assert cells[2].select_one('.bw-refresh-label').get_text() == '3D models'
    assert cells[3].select_one('.bw-refresh-label').get_text() == 'Fan builds'
    return cells[3]


def test_no_list_shows_empty_state_and_button_without_request(client, coll, monkeypatch):
    coll.add_copy('1000-1')
    source = _use(monkeypatch)
    cell = fan_cell(hub(client))
    assert not cell.select('.bw-refresh-num, .bw-refresh-fig, [data-fan-builds-fetched], [data-fan-builds-off]')
    assert cell.select_one('[data-refresh-state="none"]').get_text() == 'No list yet'
    button = cell.select_one('button[data-fan-builds-fetch]')
    assert button is not None and button.get_text() == 'Fetch the list of builds'
    assert button['type'] == 'submit' and 'bw-outline' in button['class'] and not button.has_attr('disabled')
    form = button.find_parent('form')
    assert form is not None and form['action'].endswith('/manage/hub')
    assert form.select_one('input[name="action"]')['value'] == 'fetch_site_builds'
    assert form.select_one('input[name="csrf_token"]')['value']
    assert source.calls == []


@pytest.mark.parametrize('builds, number, wording', [
    pytest.param((), '0', 'builds in the list', id='zero'),
    pytest.param((_build(),), '1', 'build in the list', id='one'),
    pytest.param((_build('one'), _build('two')), '2', 'builds in the list', id='two'),
])
def test_seeded_list_shows_count_and_date(client, coll, monkeypatch, builds, number, wording):
    coll.add_copy('1000-1')
    fetched = _seed(monkeypatch, coll.db, *builds)
    source = _use(monkeypatch)
    cell = fan_cell(hub(client))
    assert cell.select_one('.bw-refresh-fig .bw-refresh-num').get_text() == number
    assert cell.select_one('.bw-refresh-fig .bw-refresh-line').get_text() == wording
    assert not cell.select('[data-refresh-state="none"], [data-fan-builds-off]')
    expected_time = BeautifulSoup(str(short_stamp(fetched['fetched_at'])), 'html.parser').find('time')
    fetched_line = cell.select_one('[data-fan-builds-fetched]')
    assert fetched_line is not None
    assert fetched_line.get_text() == f'Fetched on {expected_time.get_text()}'
    time_el = fetched_line.find('time')
    assert time_el is not None
    assert time_el['datetime'] == expected_time['datetime']
    assert time_el['data-bw-time'] == 'day'
    assert cell.select_one('button[data-fan-builds-fetch]') is not None
    assert source.calls == []


def test_read_only_hides_button_form_and_switched_off_line(app4, client, coll, monkeypatch):
    coll.add_copy('1000-1')
    _seed(monkeypatch, coll.db, _build())
    source = _use(monkeypatch)
    app4.config['BW_READ_ONLY'] = True
    try:
        soup = hub(client)
    finally:
        app4.config['BW_READ_ONLY'] = False
    cell = fan_cell(soup)
    assert not cell.select('button[data-fan-builds-fetch], form, [data-fan-builds-off]')
    shared = soup.select('[data-refresh-off]')
    assert len(shared) == 1 and shared[0].get_text() == 'Changes are switched off on this instance'
    assert source.calls == []


@pytest.mark.parametrize('value', [pytest.param(None, id='unset'), pytest.param('0', id='zero')])
def test_switched_off_hides_button_and_shows_off_line(client, coll, monkeypatch, value):
    coll.add_copy('1000-1')
    source = _use(monkeypatch)
    if value is None:
        monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    else:
        monkeypatch.setenv('BW_OMR_FETCH', value)
    soup = hub(client)
    cell = fan_cell(soup)
    assert not cell.select('button[data-fan-builds-fetch], form')
    assert cell.select_one('[data-fan-builds-off]').get_text() == 'Fetching is switched off on this installation (BW_OMR_FETCH).'
    assert not soup.select('[data-refresh-off]')
    assert source.calls == []


def test_opening_the_hub_and_the_set_list_sends_no_request(app4, client, coll, monkeypatch):
    coll.add_copy('1000-1')
    source = _use(monkeypatch)
    hub(client)
    sets_page = client.get('/collection/sets')
    assert sets_page.status_code == 200
    assert 'Syn Castle Keep' in sets_page.get_data(as_text=True)
    set_rules = [
        rule.rule for rule in app4.url_map.iter_rules()
        if 'GET' in rule.methods and not rule.arguments and rule.endpoint.startswith('web.') and rule.rule.endswith('/sets')
    ]
    assert '/collection/sets' in set_rules
    for path in set_rules:
        assert client.get(path).status_code == 200
    assert source.calls == []


def _post(client, token=True):
    data = {'action': 'fetch_site_builds'}
    if token is True:
        data['csrf_token'] = csrf(client)
    elif token:
        data['csrf_token'] = token
    return client.post('/manage/hub', data=data)


def _assert_redirect_flash(client, response, category, message):
    assert response.status_code == 302
    assert response.location.endswith('/manage/tools#refresh')
    with client.session_transaction() as sess:
        assert sess.get('_flashes') == [(category, message)]
    page = client.get('/manage/tools')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert message in html
    return BeautifulSoup(html, 'html.parser')


def _assert_fetched_date(cell, fetched_at):
    expected_time = BeautifulSoup(str(short_stamp(fetched_at)), 'html.parser').find('time')
    fetched_line = cell.select_one('[data-fan-builds-fetched]')
    assert fetched_line is not None
    assert fetched_line.get_text() == f'Fetched on {expected_time.get_text()}'
    time_el = fetched_line.find('time')
    assert time_el is not None
    assert time_el['datetime'] == expected_time['datetime']
    assert time_el['data-bw-time'] == 'day'


@pytest.mark.parametrize('builds, number, wording, message', [
    pytest.param((_build('one'), _build('two')), '2', 'builds in the list', 'The list has 2 builds.', id='two'),
    pytest.param((_build(),), '1', 'build in the list', 'The list has 1 build.', id='one'),
])
def test_fetch_button_sends_one_request_and_updates_cell(client, coll, monkeypatch, builds, number, wording, message):
    coll.add_copy('1000-1')
    source = _use(monkeypatch, _file(*builds))
    soup = _assert_redirect_flash(client, _post(client), 'success', message)
    assert len(source.calls) == 1
    cell = fan_cell(soup)
    assert cell.select_one('.bw-refresh-fig .bw-refresh-num').get_text() == number
    assert cell.select_one('.bw-refresh-fig .bw-refresh-line').get_text() == wording
    _assert_fetched_date(cell, site_builds.list_state(coll.db)['fetched_at'])


def test_fetch_unchanged_reports_up_to_date(client, coll, monkeypatch):
    coll.add_copy('1000-1')
    fetched = _seed(monkeypatch, coll.db, _build())
    source = _use(monkeypatch, None)
    soup = _assert_redirect_flash(client, _post(client), 'info', 'The list is up to date.')
    assert len(source.calls) == 1
    cell = fan_cell(soup)
    assert cell.select_one('.bw-refresh-fig .bw-refresh-num').get_text() == '1'
    assert cell.select_one('.bw-refresh-fig .bw-refresh-line').get_text() == 'build in the list'
    _assert_fetched_date(cell, fetched['fetched_at'])


@pytest.mark.parametrize('reply, has_list, message', [
    pytest.param(URLError('down'), True, 'GitHub did not answer. The stored list stays.', id='no-answer-with-list'),
    pytest.param(URLError('down'), False, 'GitHub did not answer. There is no list yet.', id='no-answer-no-list'),
    pytest.param(b'not json', True, 'The list could not be read. The stored list stays.', id='bad-file-with-list'),
    pytest.param(b'not json', False, 'The list could not be read. There is no list yet.', id='bad-file-no-list'),
    pytest.param(OmrHttpStatus(404), False, 'There is no list yet.', id='404-no-list'),
])
def test_fetch_failure_flashes_warning_and_keeps_state(client, coll, monkeypatch, reply, has_list, message):
    coll.add_copy('1000-1')
    fetched = _seed(monkeypatch, coll.db, _build()) if has_list else None
    source = _use(monkeypatch, reply)
    soup = _assert_redirect_flash(client, _post(client), 'warning', message)
    assert len(source.calls) == 1
    cell = fan_cell(soup)
    if has_list:
        assert cell.select_one('.bw-refresh-fig .bw-refresh-num').get_text() == '1'
        assert cell.select_one('.bw-refresh-fig .bw-refresh-line').get_text() == 'build in the list'
        _assert_fetched_date(cell, fetched['fetched_at'])
    else:
        assert not cell.select('.bw-refresh-num, .bw-refresh-fig, [data-fan-builds-fetched]')
        assert cell.select_one('[data-refresh-state="none"]').get_text() == 'No list yet'


def test_read_only_post_is_refused_and_sends_nothing(app4, client, coll, monkeypatch):
    coll.add_copy('1000-1')
    _seed(monkeypatch, coll.db, _build())
    source = _use(monkeypatch, _file(_build('one'), _build('two')))
    token = csrf(client)
    app4.config['BW_READ_ONLY'] = True
    try:
        response = _post(client, token=token)
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert response.status_code == 403
    assert source.calls == []
    assert site_builds.list_state(coll.db)['builds'] == 1


@pytest.mark.parametrize('value', [pytest.param(None, id='unset'), pytest.param('0', id='zero')])
def test_switched_off_post_flashes_warning_and_sends_nothing(client, coll, monkeypatch, value):
    coll.add_copy('1000-1')
    source = _use(monkeypatch, _file(_build()))
    if value is None:
        monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    else:
        monkeypatch.setenv('BW_OMR_FETCH', value)
    soup = _assert_redirect_flash(client, _post(client), 'warning', 'Fetching is switched off on this installation.')
    assert source.calls == []
    assert fan_cell(soup).select_one('[data-refresh-state="none"]').get_text() == 'No list yet'


def test_post_without_csrf_is_refused_and_sends_nothing(client, coll, monkeypatch):
    coll.add_copy('1000-1')
    source = _use(monkeypatch, _file(_build()))
    response = _post(client, token=False)
    assert response.status_code == 400
    assert source.calls == []


def test_post_without_sign_in_sends_nothing(app4, coll, monkeypatch):
    coll.add_copy('1000-1')
    source = _use(monkeypatch, _file(_build()))
    anonymous = app4.test_client()
    with anonymous.session_transaction() as session:
        session['bw_add_csrf'] = 'token-1975'
    response = _post(anonymous, token='token-1975')
    assert response.status_code == 302 and '/login' in response.location
    assert source.calls == []
    assert not site_builds.list_state(coll.db)['builds']


def test_another_connection_can_write_during_the_post(client, coll, pair, monkeypatch):
    coll.add_copy('1000-1')
    written = []

    class Writing(Source):
        def fetch_list(self, *args, **kwargs):
            with closing(connect(pair)) as other:
                other.execute('PRAGMA busy_timeout=0')
                Coll(other).setting('invented_probe', '1')
                written.append(True)
            return super().fetch_list(*args, **kwargs)

    monkeypatch.setattr(site_builds, 'ADAPTER', Writing(_file(_build())))
    response = _post(client)
    assert response.status_code == 302 and response.location.endswith('/manage/tools#refresh')
    assert written == [True]
