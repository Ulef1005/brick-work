"""The /features/ page (scripts/site/pages/features.html): keeps what the old home page said outside the two bands the new home page carries."""
import re

from scripts import build_site


def render_features():
    source = (build_site.SITE / 'pages' / 'features.html').read_text(encoding='utf-8')
    header, _, body = build_site.apply_gates(source).partition('\n---\n')
    meta = dict(line.split(': ', 1) for line in header.strip().splitlines())
    html = build_site.page(
        meta['title'],
        build_site.fill(body, '../'),
        1,
        current=meta.get('current') or None,
        main='home',
        path=meta['path'],
        description=meta.get('description'),
    )
    return meta, html


def sync_band(text):
    start = text.index('id="sync"')
    end = text.index('id="in-3d"')
    return text[start:end]


def test_head_and_single_h1():
    meta, html = render_features()
    assert meta['title'] == 'Everything Brick Work does'
    assert meta['path'] == 'features/'
    assert 'current' not in meta
    assert len(meta['description']) <= 155
    assert '<title>Everything Brick Work does · Brick Work</title>' in html
    assert len(re.findall(r'<h1\b', html)) == 1
    assert '<h1 class="display page">Everything Brick Work does</h1>' in html
    assert 'fetchpriority' not in html
    assert build_site.page_source('features/') == build_site.SITE / 'pages' / 'features.html'


def test_section_ids():
    _, html = render_features()
    for name in ('sync', 'in-3d', 'workbench', 'agent-guide', 'install'):
        assert len(re.findall(rf'\bid="{re.escape(name)}"', html)) == 1, name
    assert not re.search(r'\bid="new"', html)


def test_hero_media_note_and_tour_link():
    _, html = render_features()
    for name in ('1c-sets-desktop-1440', '3a-matcher-phone-390'):
        for mode in ('light', 'dark'):
            assert f'../assets/img/{name}-{mode}.png' in html
    assert 'The demo runs the real interface on an invented collection around eight real sets; nothing is saved.' in html
    assert f'href="{build_site.TOUR_URL}"' in html
    assert 'Watch the tour' in html
    assert '<iframe' not in html


def test_sync_band_gates(monkeypatch):
    monkeypatch.setitem(build_site.SYNC_SHIPPED, 'brickowl', True)
    _, on_html = render_features()
    band = sync_band(on_html)
    for name in ('Rebrickable', 'Brickset', 'Brick Owl', 'BrickLink'):
        assert f'<span>{name}</span>' in band

    monkeypatch.setitem(build_site.SYNC_SHIPPED, 'brickowl', False)
    _, off_html = render_features()
    band = sync_band(off_html)
    for name in ('Rebrickable', 'Brickset', 'BrickLink'):
        assert f'<span>{name}</span>' in band
    assert 'Brick Owl' not in band


def test_footer_links_features_after_install():
    text = build_site.page('T', '<p>B</p>', 1, current=None)
    footer = text[text.index('<footer'):text.index('</footer>')]
    install = '<li><a href="../install/">Install</a></li>'
    features = '<li><a href="../features/">Features</a></li>'
    assert install + features in footer


def test_no_back_of_the_box_builds():
    _, html = render_features()
    main = html.split('<main id="main" class="home">', 1)[1].split('</main>', 1)[0]
    assert '<h1 class="display page">Everything Brick Work does</h1>' in main
    for name in ('sync', 'in-3d', 'workbench', 'agent-guide', 'install'):
        assert f'id="{name}"' in main, name
    assert 'Back of the Box Builds' not in html
