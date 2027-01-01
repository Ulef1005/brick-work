"""Checks for the home page (/), its 3D hero and part wall and its shared three.js copy."""
import json
import re
import shutil
from pathlib import Path

from scripts import build_site, build_test_site, home_site, models_site, videos_site


def _main_html(html):
    found = re.search(r'<main\b[^>]*>(.*)</main>', html, re.S)
    assert found, 'home page has no <main>'
    return found[1]


def _section_html(html, section_id):
    found = re.search(rf'<section\b[^>]*id="{re.escape(section_id)}"[^>]*>(.*?)</section>', html, re.S)
    assert found, f'section #{section_id} is missing'
    return found[1]


def test_home_structure_and_sections(tmp_path):
    home_site.build(tmp_path)
    html = build_site.home_page()
    main = _main_html(html)

    sections = re.findall(r'<section\b([^>]*)>', main)
    expected = [
        ('hm-hero', None),
        ('hm-parts', 'parts'),
        ('hm-vids', 'videos'),
        ('hm-life', 'life'),
        ('hm-newb', 'new'),
        ('hm-sync', 'sync'),
        ('hm-inst', 'install'),
    ]
    assert len(sections) == len(expected)
    for attrs, (cls, sid) in zip(sections, expected):
        assert f'class="{cls}"' in attrs
        if sid is not None:
            assert f'id="{sid}"' in attrs
    assert main.count('<div') == main.count('</div>') and main.count('<a ') == main.count('</a>')

    # The encyclopedia sentence is the very next element after its H2.
    assert re.search(
        r'<h2>The complete part encyclopedia</h2>\s*<p class="hm-big">65,000 parts, about 30,000 of them in 3D\.</p>',
        _section_html(main, 'parts'),
    )

    # Six "New in 1.4" row targets.
    assert '<h2>New in 1.4</h2>' in _section_html(main, 'new')
    new_links = re.findall(r'<a href="([^"]+)">', _section_html(main, 'new'))
    assert new_links == [
        'docs/how-to/browse-your-sets/#build-state',
        'docs/how-to/add-a-custom-set/',
        'docs/how-to/part-out-a-copy/',
        'docs/how-to/add-by-barcode/',
        'docs/how-to/look-at-a-set-before-you-buy-it/',
        'docs/how-to/edit-many-at-once/',
    ]

    # Four quiet links after the seven sections.
    more = re.search(r'<nav class="hm-more" aria-label="More">(.*?)</nav>', main, re.S)
    assert more
    assert re.findall(r'<a href="([^"]+)">([^<]+)</a>', more[1]) == [
        ('features/', 'Everything Brick Work does'),
        ('coming-from/', 'Coming from another app'),
        ('agent-guide.md', 'Agent guide'),
        ('changelog/', 'Changelog'),
    ]


def test_header_theme_and_basics():
    html = build_site.home_page()
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in html
    theme_colors = re.findall(r'<meta name="theme-color" content="([^"]+)"', html)
    assert theme_colors == ['#FFC629']
    assert len(re.findall(r'<h1\b', html)) == 1
    assert 'LEGO' not in _main_html(html)
    assert '<iframe' not in html
    assert 'youtube-nocookie' not in html
    assert 'Back of the Box Builds' not in html
    assert 'demo/' in html and not re.search(r'href="[^"]*demo/[^"]*parts', html)
    assert html.count('static.cloudflareinsights.com/beacon.min.js') == 1

    # Custom yellow header replaces the shared header.
    assert '<header class="top">' not in html
    assert '<div class="site"><header' not in html
    header = re.search(r'<header class="hm-top">(.*?)</header>', html, re.S)
    assert header
    assert 'href="./" aria-label="Brick Work home"' in header[1]
    assert 'assets/logo-ink.svg' in header[1]
    main_nav = re.search(r'<nav aria-label="Main">(.*?)</nav>', header[1], re.S)
    menu_nav = re.search(r'<nav aria-label="Menu">(.*?)</nav>', header[1], re.S)
    assert main_nav and menu_nav
    expected_nav = [
        ('videos/', 'Videos'),
        ('#parts', 'Part encyclopedia'),
        ('life-of-a-set/', 'How it works'),
        ('demo/', 'Demo'),
        ('docs/', 'Docs'),
    ]
    assert re.findall(r'<a href="([^"]+)">([^<]+)</a>', main_nav[1]) == expected_nav
    assert re.findall(r'<a href="([^"]+)">([^<]+)</a>', menu_nav[1]) == expected_nav + [('install/', 'Install')]
    assert '<a class="hm-btn hm-small" href="install/">Install</a>' in header[1]


def test_sync_gate_on_and_off(monkeypatch):
    monkeypatch.setitem(build_site.SYNC_SHIPPED, 'brickowl', True)
    sync_on = _section_html(build_site.home(''), 'sync')
    assert re.findall(r'<a href="workflows/sync/">([^<]+)</a>', sync_on) == [
        'Rebrickable', 'Brickset', 'Brick Owl', 'BrickLink',
    ]

    monkeypatch.setitem(build_site.SYNC_SHIPPED, 'brickowl', False)
    sync_off = _section_html(build_site.home(''), 'sync')
    assert re.findall(r'<a href="workflows/sync/">([^<]+)</a>', sync_off) == [
        'Rebrickable', 'Brickset', 'BrickLink',
    ]
    assert 'Brick Owl' not in sync_off


def test_videos_hero_parts_and_no_eager_3d():
    data = videos_site.load()
    html = build_site.home_page()

    videos = _section_html(html, 'videos')
    assert videos_site.sentence(data) in videos
    assert f'{len(data["videos"])} short videos' in videos
    assert 'href="videos/">See all videos</a>' in videos
    home_vids = videos_site.home_videos(data)
    assert home_vids and len(home_vids) <= 9
    card_links = re.findall(r'<a class="vd-v" href="([^"]+)"', videos)
    assert card_links == [f'https://www.youtube.com/watch?v={video["youtube"]}' for video in home_vids]

    hero = re.search(r'<section class="hm-hero">(.*?)</section>', html, re.S)[1]
    assert 'data-v3="model" data-n="6085-1"' in hero
    still, *tiles = re.findall(r'<img\b[^>]*>', hero)
    assert 'assets/models3d/6085-1-still.webp' in still
    assert 'fetchpriority="high"' in still and 'loading="lazy"' not in still
    assert len(tiles) == 7 and all('loading="lazy"' in tile for tile in tiles)
    assert html.count('fetchpriority="high"') == 1

    parts = _section_html(html, 'parts')
    assert 'data-v3="part" data-n="3001"' in parts
    assert parts.count('class="v3-t"') == 36
    assert '<div class="v3-sw" role="group" aria-label="Colour" hidden>' in parts
    assert '<button' not in parts
    assert all('loading="lazy"' in img for img in re.findall(r'<img\b[^>]*>', parts))
    assert 'href="docs/how-to/find-a-part-by-words/">How 3D parts works</a>' in parts

    # No .glb or three file referenced by src, href or preload (only the one import map mentions three).
    assert not re.search(r'\b(?:src|href)="[^"]*(?:\.glb|three/|\.module\.min\.js)', html)
    assert 'modulepreload' not in html
    assert 'assets/home.js' not in html
    assert html.count('assets/viewer3d.js') == 1
    importmaps = re.findall(r'<script type="importmap">(.*?)</script>', html, re.S)
    assert len(importmaps) == 1
    mapping = json.loads(importmaps[0])['imports']
    assert mapping['three'] == './build-test/3d/three/build/three.module.min.js'
    assert mapping['three/addons/'] == './build-test/3d/three/examples/jsm/'
    nested_importmap = re.search(r'<script type="importmap">(.*?)</script>', models_site.head_markup('../'), re.S)
    assert nested_importmap
    nested_mapping = json.loads(nested_importmap[1])['imports']
    assert nested_mapping['three'] == '../build-test/3d/three/build/three.module.min.js'
    assert nested_mapping['three/addons/'] == '../build-test/3d/three/examples/jsm/'


def test_assets_and_credits(tmp_path):
    home_site.build(tmp_path)
    html = (tmp_path / 'index.html').read_text(encoding='utf-8')
    footer = html[html.index('<footer'):html.index('</footer>')]
    assert '(6085-1) by Stefan Frenz' in footer
    assert html.count('3D parts: LDraw.org Parts Library') == 1
    assert 'CC BY 2.0' in footer and 'CC BY 4.0' in footer
    assert html.count('href="assets/parts/CREDITS.txt"') == 1
    assert html.count('href="assets/models3d/CREDITS.txt"') == 1

    assert (tmp_path / 'assets/logo-ink.svg').is_file()
    assert not list((tmp_path / 'assets').glob('lockup*.svg'))
    for name in ('shell.css', 'home.css', 'home-viewer.js'):
        assert (tmp_path / 'assets' / name).is_file()
    assert not (tmp_path / 'assets/home.js').exists()

    parts = json.loads((home_site.PARTS_DIR / 'parts.json').read_text(encoding='utf-8'))
    credits = (tmp_path / 'assets/parts/CREDITS.txt').read_text(encoding='utf-8')
    assert 'https://creativecommons.org/licenses/by/4.0/' in credits
    assert 'converted to GLB and rendered for Brick Work' in credits
    for part in parts:
        assert part['author'] in credits
        assert (tmp_path / 'assets/parts' / f'{part["number"]}.glb').is_file()
        assert (tmp_path / 'assets/parts' / f'{part["number"]}.webp').is_file()


def test_copy_three_idempotent_and_without_build_test(tmp_path, monkeypatch):
    build_test_site.copy_three(tmp_path)
    build_test_site.copy_three(tmp_path)
    three_dir = tmp_path / 'build-test/3d/three'
    for rel in build_test_site.THREE_FILES:
        assert (three_dir / rel).is_file()
    assert (three_dir / 'LICENSE').is_file()

    # Without AI Build-Off data, home_site.build still publishes three.js and adds no sitemap entry.
    out = tmp_path / 'no-bt'
    monkeypatch.setattr(build_site, 'has_build_test', lambda: False)
    home_site.build(out)
    for rel in build_test_site.THREE_FILES:
        assert (out / 'build-test/3d/three' / rel).is_file()
    assert not (out / 'build-test/index.html').exists()
    urls = build_site.site_urls(out)
    assert not any(url.startswith('build-test/') for url in urls)


def test_build_test_preserves_existing_three(tmp_path):
    bt_data = tmp_path / 'bt-data'
    (bt_data / 'img').mkdir(parents=True)
    (bt_data / 'runs').mkdir()
    (bt_data / 'models').mkdir()
    glb = Path(__file__).resolve().parent / 'fixtures' / 'model3d' / 'fixture.glb'
    shutil.copy(glb, bt_data / 'models' / 'instructions.glb')
    shutil.copy(glb, bt_data / 'models' / 'r1-1.glb')
    (bt_data / 'img/b1.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    (bt_data / 'builds.json').write_text(json.dumps({
        'schema': 1,
        'builds': [{
            'build_id': 'b-one',
            'name': 'Build One',
            'licence': build_test_site.LICENCE,
            'pieces': 10,
            'steps': 2,
            'random_baseline': 1,
            'source': 'Set 1',
            'designer': 'Designer',
            'moc_url': 'https://example.com/moc',
            'picture': 'b1.png',
            'model_3d': 'instructions.glb',
        }],
    }), encoding='utf-8')
    (bt_data / 'runs/r1.json').write_text(json.dumps({
        'schema': 1,
        'build_id': 'b-one',
        'run_id': 'r1-1',
        'status': 'ok',
        'provider': 'Anthropic',
        'model_name': 'Model A',
        'pieces_total': 10,
        'fully_right': {'4': 5, '8': 5, '20': 5},
        'place_any_colour': {'4': 6, '8': 6, '20': 6},
        'steps_before_first_mistake': 1,
        'run_date': '2026-01-01',
        'model_3d': 'r1-1.glb',
    }), encoding='utf-8')

    out = tmp_path / 'site'
    build_test_site.copy_three(out)
    out_3d = out / 'build-test/3d'
    marker = out_3d / 'three' / 'marker.txt'  # copy_3d() writes the three.js files again: only an extra file shows that the folder was kept
    marker.write_text('kept', encoding='utf-8')
    build_test_site.build_test(out, bt_data)
    assert marker.is_file()
    assert (out_3d / 'instructions.glb').is_file()
    assert (out_3d / 'r1-1.glb').is_file()
    assert (out_3d / 'build-test-3d.js').is_file()
    for rel in build_test_site.THREE_FILES:
        assert (out_3d / 'three' / rel).is_file()


def _declarations_for(block, target):
    """Return the declarations dict for `target` inside a CSS media block body (handles comma-separated selector lists)."""
    clean = re.sub(r'/\*.*?\*/', '', block, flags=re.S)
    decls = {}
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', clean):
        if target in [' '.join(part.split()) for part in selectors.split(',')]:
            for item in body.split(';'):
                if ':' in item:
                    prop, value = item.split(':', 1)
                    decls[prop.strip().lower()] = ' '.join(value.split())
    return decls


def test_home_css_fixes():
    css = (home_site.SITE / home_site.STYLESHEET).read_text(encoding='utf-8')
    assert '!important' not in css
    six_card_selector = ':has(> .vd-card:nth-child(6)):not(:has(> .vd-card:nth-child(7)))'
    desktop_801 = re.search(r'@media \(min-width: 801px\)\s*\{(.*?)\n\}', css, re.S)
    assert desktop_801
    assert _declarations_for(desktop_801[1], f'.hm-vg{six_card_selector}').get('grid-template-columns') == 'repeat(3, minmax(0, 1fr))'
    phone_800 = re.search(r'@media \(max-width: 800px\)\s*\{(.*?)\n\}', css, re.S)
    assert phone_800
    assert _declarations_for(phone_800[1], f'.hm-vg{six_card_selector} .vd-card:nth-child(6)').get('display') == 'none'
    assert re.search(r':is\(\.hm-hero, \.hm-parts, \.hm-life\),\s*\.hm-duo,\s*\.hm-new\s*\{\s*grid-template-columns: minmax\(0, 1fr\);', phone_800[1])
    assert _declarations_for(phone_800[1], '.hm-vg').get('grid-template-columns') == 'repeat(2, minmax(0, 1fr))'
