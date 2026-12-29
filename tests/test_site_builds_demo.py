"""The public demo's invented site builds (#1343, #1974): exported page, links, network guards and non-demo worlds."""
from contextlib import closing
import html
from pathlib import Path
import re
import socket
from types import SimpleNamespace

import pytest

from brickwork.core import omr_source, site_builds
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from brickwork.demo import dataset, export, real, showcase

BASE = '/brick-work/demo/'
HOME = 'https://www.backoftheboxbuilds.com/'


@pytest.fixture(scope='module')
def exported(tmp_path_factory):
    """Export the real demo world once with network and socket guards active."""
    out = tmp_path_factory.mktemp('demo-site-builds') / 'site'
    before = (site_builds.loading_allowed, site_builds.ADAPTER, site_builds.SITE_ADAPTER)
    calls = []

    def refuse(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError('demo export tried to reach the network')

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=refuse))
        mp.setattr(socket, 'create_connection', refuse)
        mp.setattr(socket.socket, 'connect', refuse)
        manifest = export.export(out, BASE, world='real')
    after = (site_builds.loading_allowed, site_builds.ADAPTER, site_builds.SITE_ADAPTER)
    return SimpleNamespace(out=out, manifest=manifest, before=before, after=after, network_calls=calls)


def _item_pages(exported):
    out = []
    for route, folder in exported.manifest['pages'].items():
        if re.fullmatch(r'/collection/item/[1-9][0-9]*', route):
            out.append((route, (exported.out / folder / 'index.html').read_text(encoding='utf-8')))
    return out


def _castle_page(exported):
    pages = [(route, text) for route, text in _item_pages(exported) if 'Stefan Frenz' in text]
    assert len(pages) == 1
    route, text = pages[0]
    assert route == '/collection/item/5'
    return text


def test_castle_page_shows_band_four_states_and_load_button(exported):
    text = _castle_page(exported)
    assert re.search(r'\sdata-bm-site(?![\w-])', text)
    assert text.count('data-bm-build') == 4
    assert 'alt="In partnership with Back of the Box Builds"' in text
    assert 'Builds for this set on Back of the Box Builds, shown with the site’s permission.' in text
    assert '+ 2 more builds' in text

    for snippet in (
        'Desert Outpost',
        'Built by Invented Builder A',
        'Studio file for a 3D model',
        'River Bridge',
        'Built by Invented Builder B',
        site_builds.LOCKED_WITH_PDF,
        'Market Cart',
        'builder not stated',
        'No instructions yet',
        'Submit instructions there',
        'Watch Tower',
        'Built by Invented Builder C',
        'Instructions on its page',
    ):
        assert snippet in text, snippet

    assert text.count('data-bm-site-load') == 1
    assert 'Load in 3D' in text
    assert 'id="bw-site-load"' in text
    assert 'data-load-url=' in text


def test_every_site_link_is_home_page_with_noreferrer(exported):
    found = 0
    for path in sorted(exported.out.rglob('*.html')):
        text = path.read_text(encoding='utf-8')
        for tag in re.findall(r'<a\b[^>]*>', text):
            href = re.search(r'\shref="([^"]*)"', tag)
            if href and 'backoftheboxbuilds' in href.group(1):
                found += 1
                assert html.unescape(href.group(1)) == HOME, (path, tag)
                rel = re.search(r'\srel="([^"]*)"', tag)
                assert rel and 'noreferrer' in rel.group(1).split(), (path, tag)
    assert found >= 6

    castle = _castle_page(exported)
    pages = re.findall(r'\sdata-page="([^"]*)"', castle)
    assert len(pages) == 4
    assert all(html.unescape(page) == HOME for page in pages)


def test_no_demo_build_address_in_any_exported_text_file(exported):
    for path in sorted(p for p in exported.out.rglob('*') if p.is_file() and p.suffix in export.TEXT):
        assert 'demo-build' not in path.read_text(encoding='utf-8', errors='replace'), path


def test_export_check_is_clean(exported):
    assert export.check(exported.out) == []


def test_links_ok_allows_only_exact_home_page():
    assert export.LINKS_OK.match(HOME)
    for refused in (
        'https://www.backoftheboxbuilds.com/x',
        'https://www.backoftheboxbuilds.com/?a',
        'http://www.backoftheboxbuilds.com/',
        'https://www.backoftheboxbuilds.com',
        'https://backoftheboxbuilds.com/',
        'https://www.backoftheboxbuilds.com/\n',
    ):
        assert not export.LINKS_OK.match(refused), refused


def test_export_made_no_request_and_restored_seams(exported):
    assert exported.network_calls == []
    assert exported.after == exported.before
    transport = export._RefuseSiteBuildTransport()
    with pytest.raises(AssertionError):
        transport.fetch(f'{HOME}demo-build-1.io', 1024)
    with pytest.raises(AssertionError):
        transport.fetch_list(site_builds.LIST_URL, site_builds.LIST_LIMIT)


def test_shim_answers_non_get_with_demo_note(exported):
    shim = (exported.out / 'demo-shim.js').read_text(encoding='utf-8')
    assert "if (method !== 'GET' && method !== 'HEAD')" in shim
    assert 'json(403, {message: demo.note})' in shim
    assert export.NOTE in shim


def test_other_set_pages_have_no_band(exported):
    others = [(route, text) for route, text in _item_pages(exported) if 'Stefan Frenz' not in text]
    assert others
    for route, text in others:
        assert not re.search(r'\sdata-bm-site(?![\w-])', text), route
        assert 'data-bm-build' not in text, route
        assert 'id="bw-site-load"' not in text, route


def test_demo_real_layer_writes_stored_list_accepted_by_core(tmp_path):
    folder = tmp_path / 'demo'
    folder.mkdir()
    store = folder / 'x.db'
    dataset.build(store, layer=real.layer(demo=True))
    with closing(connect(store, read_only=True)) as db:
        root = Path(media_root(db))
        assert (root / site_builds.LIST_FILE).is_file()
        assert (root / site_builds.REFUSED_FILE).is_file()
        builds = site_builds.builds_for(db, real.CASTLE)
        assert [b['name'] for b in builds] == [b['name'] for b in real.DEMO_BUILDS]
        assert site_builds.builds_for(db, '21028-1') == []


@pytest.mark.parametrize('name, make_layer', [
    ('frames-real', lambda: real.layer(demo=False)),
    ('no-pictures', lambda: real.layer(demo=True, pictures=False)),
    ('showcase', lambda: showcase.layer(dataset.DATA)),
])
def test_frames_and_other_worlds_have_no_list_file(tmp_path, name, make_layer):
    folder = tmp_path / name
    folder.mkdir()
    store = folder / 'x.db'
    dataset.build(store, layer=make_layer())
    with closing(connect(store, read_only=True)) as db:
        root = Path(media_root(db))
        assert not (root / site_builds.LIST_FILE).exists()
        assert not (root / site_builds.REFUSED_FILE).exists()
