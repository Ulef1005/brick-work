"""#2005: route and template checks for the Scan tab on /manage/add."""
from pathlib import Path

from bs4 import BeautifulSoup

from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]


def _soup(client, url='/manage/add'):
    response = client.get(url)
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def test_scan_tab_and_panel_are_rendered(world, client):  # noqa: F811
    soup = _soup(client)
    root = soup.select_one('#bw-add')
    assert root is not None
    assert root['data-keys-url'] == '/manage/catalogues'
    # All five mode radios exist in the one How fieldset, with Scan fifth.
    assert [i['value'] for i in root.select('input[name=mode]')] == ['search', 'paste', 'file', 'photo', 'scan']
    assert [i['value'] for i in root.select('fieldset[aria-label=How] input')] == ['search', 'paste', 'file', 'photo', 'scan']
    panel = root.select_one('section[data-mode=scan]')
    assert panel is not None
    assert panel.has_attr('hidden')
    assert [i['value'] for i in panel.select('input[name=scan-where]')] == ['owned', 'wishlist']
    assert [i['value'] for i in panel.select('input[name=scan-condition]')] == ['new', 'used']
    assert [i['value'] for i in panel.select('input[name=scan-completeness]')] == ['sealed', 'complete', 'incomplete']
    assert 'For every set you scan. You can change it per set.' in panel.get_text()
    assert 'Barcode or set number' in panel.get_text()
    assert 'Scan with a USB or Bluetooth scanner, or type the number below the barcode.' in panel.get_text()
    assert panel.select_one('input[data-scan-input]') is not None
    assert panel.select_one('[data-scan-announce][role=status]') is not None
    assert panel.select_one('[data-scan-list]') is not None


def test_scan_mode_query_opens_scan_panel(world, client):  # noqa: F811
    soup = _soup(client, '/manage/add?mode=scan')
    scan_radio = soup.select_one('input[name=mode][value=scan]')
    assert scan_radio is not None and scan_radio.has_attr('checked')
    panel = soup.select_one('section[data-mode=scan]')
    assert panel is not None and not panel.has_attr('hidden')


def test_scan_panel_has_empty_hidden_camera_slot_and_no_button(world, client):  # noqa: F811
    soup = _soup(client)
    panel = soup.select_one('section[data-mode=scan]')
    slot = panel.select_one('[data-scan-camera-slot]')
    assert slot is not None
    assert slot.has_attr('hidden')
    assert slot.get_text(strip=True) == ''
    assert not slot.select('button')
    assert 'Use the camera' not in panel.get_text()


def test_scan_panel_read_only_has_no_field(world, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    soup = _soup(client, '/manage/add?mode=scan')
    root = soup.select_one('#bw-add')
    assert root.has_attr('data-read-only')
    panel = root.select_one('section[data-mode=scan]')
    assert panel is not None
    assert panel.select_one('input[data-scan-input]') is None
    assert panel.select_one('[data-scan-camera-slot]') is None
    assert 'This installation is read-only.' in panel.get_text()


def test_demo_shim_sets_demo_flag():
    shim = (ROOT / 'brickwork/demo/shim.js').read_text(encoding='utf-8')
    assert 'isDemo: true' in shim
    assert 'window.BrickWorkDemo' in shim


def test_only_the_scan_page_gets_barcode_states(client, monkeypatch):
    from brickwork.core import add
    asked, resolve = [], add.resolve
    monkeypatch.setattr(add, 'resolve', lambda *args, **more: asked.append(more['barcode_states']) or resolve(*args, **more))
    token = _soup(client, '/manage/add?mode=scan').select_one('#bw-add')['data-csrf']
    for extra in ({'scan': True}, {}):
        answer = client.post('/manage/add/review', json={'csrf_token': token, 'mode': 'paste', 'type': 'set', 'where': 'owned', 'text': '12345678', **extra})
        assert answer.status_code == 200, answer.get_json()
    assert asked == [True, False]
