"""Geometry check for the Back of the Box Builds band and Load sheet on set detail (#1974)."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from brickwork.core import omr_list, omr_source, site_builds
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from scripts import screen_gate
from tests import rendered

SITE = 'https://www.backoftheboxbuilds.com'
SET = '7213-1'
LONG_NAME_NOSPACE = 'Build' + 'a' * 295
LONG_BUILDER_NOSPACE = 'Builder' + 'b' * 293
LONG_NAME_SPACED = ('Long build name ' * 20)[:299] + 'X'
LONG_BUILDER_SPACED = ('Fan builder name ' * 20)[:299] + 'Y'


def _build(slug, name, builder, *, io_url=None, pdf=False):
    return {
        'page': f'{SITE}/builds/{slug}',
        'lastmod': '2026-12-01',
        'sets': [SET],
        'name': name,
        'builder': builder,
        'io_url': io_url,
        'pdf': pdf,
    }


def _refuse_network(*args, **kwargs):
    raise AssertionError('geometry test tried to reach the network')


class _RefuseSource:
    def fetch(self, *args, **kwargs):
        raise AssertionError('geometry test tried to fetch a site build file')

    def fetch_list(self, *args, **kwargs):
        raise AssertionError('geometry test tried to fetch a list')


def _write_site_builds(root: Path) -> None:
    """Write the stored list and refused notes covering file, pdf, none, locked (with/without PDF), and gone states.
    (loaded shares the same .bm-site-acts button layout and is not seeded here to avoid duplicating set_model schema.)"""
    checked_at = screen_gate.FIXED_NOW.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    builds = [
        _build('long-nospace', LONG_NAME_NOSPACE, LONG_BUILDER_NOSPACE, io_url=f'{SITE}/wp-content/uploads/2023/12/long-nospace.io', pdf=True),
        _build('long-spaced', LONG_NAME_SPACED, LONG_BUILDER_SPACED, io_url=f'{SITE}/files/long-spaced.io', pdf=False),
        _build('no-builder', 'Alternate Truck', None, io_url=f'{SITE}/wp-content/uploads/2022/05/alternate-truck.io', pdf=True),
        _build('pdf-only', 'PDF Only Build', 'Testa Builder', io_url=None, pdf=True),
        _build('none-yet', 'No Instructions Build', 'Testa Builder', io_url=None, pdf=False),
        _build('locked-pdf', 'Locked Build With PDF', 'Testa Builder', io_url=f'{SITE}/files/locked-pdf.io', pdf=True),
        _build('locked-plain', 'Locked Build', 'Testa Builder', io_url=f'{SITE}/files/locked-plain.io', pdf=False),
        _build('gone-file', 'Gone Build', 'Testa Builder', io_url=f'{SITE}/files/gone.io', pdf=False),
    ]
    list_path = root / site_builds.LIST_FILE
    list_path.parent.mkdir(parents=True, exist_ok=True)
    list_path.write_text(json.dumps({
        'format': 1,
        'checked_at': checked_at,
        'etag': None,
        'last_modified': None,
        'published': '2026-12-27T08:00:00Z',
        'builds': builds,
    }), encoding='utf-8')
    refused_path = root / site_builds.REFUSED_FILE
    refused_path.write_text(json.dumps({
        'format': 1,
        'pages': {
            f'{SITE}/builds/locked-pdf': {'state': 'locked', 'lastmod': '2026-12-01'},
            f'{SITE}/builds/locked-plain': {'state': 'locked', 'lastmod': '2026-12-01'},
            f'{SITE}/builds/gone-file': {'state': 'gone', 'lastmod': '2026-12-01'},
        },
    }), encoding='utf-8')


def _assert_logo(logo, where, theme, width):
    assert logo is not None, f'{theme} {width}px: {where} has no logo'
    assert logo['complete'] and logo['naturalWidth'] > 0, f'{theme} {width}px: {where} logo image did not load'
    assert abs(logo['width'] - 195) <= 0.5 and abs(logo['height'] - 60) <= 0.5, (
        f"{theme} {width}px: {where} logo is {logo['width']}x{logo['height']} instead of 195x60"
    )
    if theme == 'dark':
        assert logo['tileBg'] == 'rgb(255, 255, 255)', (
            f"{theme} {width}px: {where} logo tile background is {logo['tileBg']} instead of white"
        )


@rendered.group
def test_site_builds_band_and_sheet_geometry(monkeypatch):
    """#1974: the site builds band and open Load sheet fit 375, 390 and 1440 px in light and dark themes."""
    node, chrome = rendered.need_node(), rendered.chrome()
    refuse = _RefuseSource()
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.setattr(site_builds, 'ADAPTER', refuse)
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', refuse)
    monkeypatch.setattr(omr_source, 'ADAPTER', refuse)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    omr_list.reset()
    try:
        with screen_gate.world('frames-setdetail') as base:
            store = Path(os.environ['BW_DB_PATH'])
            with closing(connect(store)) as db:
                _write_site_builds(Path(media_root(db)))
            result = subprocess.run(
                [node, 'tests/toni_site_builds_geometry.cjs', str(chrome), f'{base}/collection/item/set/{SET}', '375', '390', '1440'],
                capture_output=True, text=True, timeout=180, cwd=screen_gate.ROOT,
            )
    finally:
        omr_list.reset()
    assert result.returncode == 0, result.stdout + result.stderr
    shown = json.loads(result.stdout.splitlines()[0])

    for theme in ('light', 'dark'):
        for width in ('375', '390', '1440'):
            label = f'{theme} {width}px'
            page = shown[theme][width]
            assert page['hasBand'], f'{label}: site builds band is missing'
            assert page['hasMore'] and page['moreOpen'], f'{label}: "+ N more builds" details is missing or closed'
            assert page['moreText'] == '+ 6 more builds', f"{label}: unexpected summary text {page['moreText']!r}"
            assert page['rowCount'] == 8, f"{label}: expected 8 build rows, got {page['rowCount']}"
            assert page['scroll'] <= page['innerWidth'], f"{label}: page scrolls sideways ({page['scroll']} > {page['innerWidth']})"
            assert page['bandScrollWidth'] <= page['bandClientWidth'] + 1, (
                f"{label}: site builds band scrolls sideways ({page['bandScrollWidth']} > {page['bandClientWidth']})"
            )
            for item in page['escaped']:
                raise AssertionError(
                    f"{label}: band element {item['element']} lies outside band box "
                    f"({item['left']}..{item['right']}, {item['top']}..{item['bottom']} vs "
                    f"{item['bandLeft']}..{item['bandRight']}, {item['bandTop']}..{item['bandBottom']})"
                )
            for hit in page['overlaps']:
                raise AssertionError(
                    f"{label}: text {hit['text']!r} in row {hit['row']!r} overlaps {hit['button']} "
                    f"({hit['ox']}x{hit['oy']}px)"
                )
            _assert_logo(page['bandLogo'], 'band', theme, width)
            for link in page['siteLinks']:
                assert len(link['rects']) == 1, (
                    f"{label}: site link {link['text']!r} ({link['element']}) wraps onto {len(link['rects'])} lines"
                )

            if width in ('375', '390'):
                for target in page['bandTargets']:
                    assert target['height'] >= 44, (
                        f"{label}: band target {target['element']} is only {target['height']}px high (min 44px)"
                    )
            if width in ('390', '1440'):
                assert page['loadRows'], f'{label}: expected visible rows with a Load in 3D button'
                for item in page['loadRows']:
                    assert item['hasText'], f"{label}: row {item['row']!r} with Load in 3D has no visible text column"
                    assert item['btnLeft'] > item['textRight'], (
                        f"{label}: row {item['row']!r} Load in 3D button left ({item['btnLeft']}) "
                        f"is not right of text column right ({item['textRight']})"
                    )
                    height_overlap = min(item['textBottom'], item['btnBottom']) - max(item['textTop'], item['btnTop'])
                    assert height_overlap > 0, (
                        f"{label}: row {item['row']!r} Load in 3D button "
                        f"({item['btnTop']}..{item['btnBottom']}) does not overlap text column "
                        f"({item['textTop']}..{item['textBottom']}) in height"
                    )

            sheet = page['sheet']
            assert sheet['open'], f'{label}: Load sheet did not open'
            rect = sheet['rect']
            assert rect['left'] >= -1 and rect['right'] <= page['innerWidth'] + 1, (
                f"{label}: Load sheet overflows sideways ({rect['left']}..{rect['right']} vs 0..{page['innerWidth']})"
            )
            assert rect['top'] >= -1 and rect['bottom'] <= page['innerHeight'] + 1, (
                f"{label}: Load sheet overflows vertically ({rect['top']}..{rect['bottom']} vs 0..{page['innerHeight']})"
            )
            assert sheet['scrollWidth'] <= sheet['clientWidth'] + 1, (
                f"{label}: Load sheet scrolls sideways ({sheet['scrollWidth']} > {sheet['clientWidth']})"
            )
            for item in sheet['escaped']:
                raise AssertionError(
                    f"{label}: Load sheet element {item['element']} lies outside sheet box "
                    f"({item['left']}..{item['right']} vs {item['sheetLeft']}..{item['sheetRight']})"
                )
            _assert_logo(sheet['logo'], 'Load sheet', theme, width)

            for field, info in (('name', sheet['longName']), ('builder', sheet['longBuilder'])):
                assert info is not None, f'{label}: Load sheet {field} is missing'
                assert info['right'] <= info['innerRight'] + 1, (
                    f"{label}: Load sheet {field} escapes sheet right edge ({info['right']} > {info['innerRight']})"
                )
                assert info['lineCount'] >= 2, (
                    f"{label}: Load sheet long {field} did not wrap ({info['lineCount']} line)"
                )
            assert sheet['longName']['textLength'] == 300 and not sheet['longName']['hasSpace'], (
                f"{label}: Load sheet did not open with the 300-character unbroken build name"
            )

            for target in sheet['targets']:
                assert target['inViewport'], f"{label}: Load sheet target {target['element']} is outside viewport"
                assert target['reachable'], f"{label}: Load sheet target {target['element']} is not reachable"
                if width in ('375', '390'):
                    assert target['height'] >= 44, (
                        f"{label}: Load sheet target {target['element']} is only {target['height']}px high (min 44px)"
                    )
