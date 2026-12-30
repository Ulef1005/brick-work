"""The static site stays complete, local, accessible without JS, and free of private material."""
import html
from html.parser import HTMLParser
from pathlib import Path
import re
import struct
import time
from urllib.parse import unquote, urlsplit

import pytest

from tests import rendered

from brickwork.demo.privacy import pattern

PRIVATE = pattern()

# The module's fixture exports the demo or builds the site (about a minute under load): one group, so one worker builds it, not each worker (#254, ADR 0024)
pytestmark = pytest.mark.xdist_group('site-pages')
ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ('hero', 'who-it-is-for', 'three-flows', 'more-advantages',
            'scriptable-and-ai-ready', 'integrations', 'how-it-compares',
            'how-it-fits-together', 'questions', 'install', 'planned')


class Elements(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.elements = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def local_target(site, page, url):
    from scripts.build_site import site_base
    path = unquote(urlsplit(url).path)
    # Demo uses the deployment prefix and a real document base.
    base = site_base()
    if path.startswith(base):
        return site / path[len(base):]
    return site / path.lstrip('/') if path.startswith('/') else page.parent / path


# The apex build's tests are a group of their own: each build takes about a minute, so the two builds and their tests run on two workers, not one after the other (#364)
@pytest.fixture(scope='module', params=['default', pytest.param('apex', marks=pytest.mark.xdist_group('site-pages-apex'))])
def site(tmp_path_factory, request):
    from scripts.build_site import build
    import scripts.build_site as build_site
    with pytest.MonkeyPatch.context() as env:
        # v1.2.1 ships every Sync flag on; the fixture keeps building with every flag off, so the flag-off copy stays tested.
        env.setattr(build_site, 'SYNC_SHIPPED', {key: False for key in build_site.SYNC_SHIPPED})
        env.setenv('GITHUB_REPOSITORY', 'Ulef1005/brick-work')
        env.delenv('SITE_BASE', raising=False)
        if request.param == 'apex':
            env.setenv('SITE_BASE', '/')
        started = time.monotonic()
        built = build(tmp_path_factory.mktemp(request.param) / 'site')
        print(f'\nSite build ({request.param}): {time.monotonic() - started:.2f}s', flush=True)
        yield built


def test_every_page_and_asset_resolves_without_external_requests(site):
    # Copied demo source templates are assets, not exported application pages.
    pages = [*site.rglob('index.html'), site / '404.html']
    assert {'index.html', 'use-cases/index.html', 'workflows/index.html', 'docs/index.html',
            'api/index.html', 'mcp/index.html', 'demo/index.html'} <= {
                str(p.relative_to(site)) for p in pages}
    for page in pages:
        text = page.read_text()
        assert not PRIVATE.search(text), str(page.relative_to(site))
        elements = Elements(text).elements
        for tag, attrs in elements:
            for attr in ('href', 'src', 'srcset'):
                target = attrs.get(attr)
                if not target:
                    continue
                targets = [s.strip().split()[0] for s in target.split(',')] if attr == 'srcset' else [target]
                for url in targets:
                    parsed = urlsplit(url)
                    external = bool(parsed.scheme or parsed.netloc)
                    analytics = (tag == 'script' and url == 'https://static.cloudflareinsights.com/beacon.min.js')      # the one allowed script
                    if tag in ('link', 'script', 'img', 'source') and attrs.get('rel') != 'canonical' and not analytics:
                        assert not external, f'{page}: external {tag} {url}'
                    if external or not parsed.path or tag == 'base':
                        continue
                    resolved = local_target(site, page, url)
                    if resolved.is_dir():
                        resolved /= 'index.html'
                    assert resolved.exists(), f'{page}: broken {attr} {url}'
    for css in site.rglob('*.css'):
        text = css.read_text()
        assert not re.search(r'@import\s+["\']?https?:', text)
        for url in re.findall(r'url\([\s\'\"]*([^\s\'\")]+)', text):
            if url.startswith('data:'):  # Embedded SVGs make no request.
                continue
            assert not urlsplit(url).scheme and not url.startswith('//'), f'{css}: external URL'
            assert local_target(site, css, url).is_file(), f'{css}: {url}'


def test_every_documentation_page_links_the_complete_favicon_set(site):
    from scripts.build_site import MOVED, NAV

    # The stub pages at the old /api/ and /mcp/ URLs are built here too.
    for href in [''] + [href for _, href in NAV if '#' not in href] + ['coming-from/' + n + '/' for n in ('rebrickable', 'bricklink', 'bricktracker', 'brickie', 'other')] + ['coming-from/'] + [folder + '/' for folder, _, _ in MOVED]:
        if href.startswith(('demo/', 'docs/')):  # The demo uses the app's own icon links; Zensical builds the docs.
            continue
        page = site / href / 'index.html'
        up = '../' * len(Path(href).parts)
        icons = [attrs for tag, attrs in Elements(page.read_text()).elements
                 if tag == 'link' and attrs.get('rel') in ('icon', 'apple-touch-icon')]
        assert icons == [
            {'rel': 'icon', 'href': f'{up}assets/favicon.svg', 'type': 'image/svg+xml'},
            {'rel': 'icon', 'href': f'{up}assets/favicon-32.png', 'sizes': '32x32', 'type': 'image/png'},
            {'rel': 'icon', 'href': f'{up}assets/favicon-16.png', 'sizes': '16x16', 'type': 'image/png'},
            {'rel': 'icon', 'href': f'{up}assets/favicon.ico', 'sizes': '48x48'},
            {'rel': 'apple-touch-icon', 'href': f'{up}assets/apple-touch-icon.png'},
        ], href
        for icon in icons:
            assert local_target(site, page, icon['href']).is_file()

    for name in ('favicon.svg', 'favicon-32.png', 'favicon-16.png', 'favicon.ico', 'apple-touch-icon.png'):
        source = 'icons/icon-180.png' if name == 'apple-touch-icon.png' else name
        assert (site / 'assets' / name).read_bytes() == (ROOT / 'static/brickwork' / source).read_bytes()


def test_landing_sections_and_copy(site):
    home_text = (site / 'index.html').read_text()
    home_body = home_text.split('<main id="main" class="hm-home">')[1].split('</main>')[0]
    assert '<h1>Don\'t just manage your collection. <span class="hm-nb">Work with it.</span></h1>' in home_body
    assert re.findall(r'<section\b[^>]*\bid="([^"]+)"', home_body) == ['parts', 'videos', 'life', 'new', 'sync', 'install']
    assert 'href="demo/"' in home_body and 'href="install/"' in home_body and 'href="features/"' in home_body
    assert 'LEGO' not in home_body
    assert 'not affiliated with the LEGO Group, Rebrickable, Brickset or BrickLink' in home_text

    text = (site / 'features/index.html').read_text()
    body = text.split('<main id="main" class="home" data-area="features">')[1].split('</main>')[0]
    plain = re.sub(r'<[^>]+>', '', body)
    assert '<h1 class="display page">Everything Brick Work does</h1>' in body
    assert "Don't just manage your collection. Work with it." in plain
    assert '<p class="lede">Don\'t just manage your collection. <span class="logo-blue">Work with it.</span></p>' in body   # ink in B′ (#526 W-Q1, Ulf 2026-11-19), was the logo's blue
    css = (site / 'assets/marketing.css').read_text()
    assert '.logo-blue{color:var(--tw-text)}' in css and '#007187' not in css and '#3DB4CC' not in css
    assert "The workbench for your collection that you didn't know existed" in html.unescape(plain)
    for label in ('Who it is for', 'The workbench', 'Install', 'Already use a collection tracker?', 'Documentation', "What's new"):
        assert f'<span class="label">{label}</span>' in body, label
    assert body.count('class="card"><h3>You ') == 6          # the six "Who it is for" boxes
    assert body.count('class="card wf-card"') == 11          # Sync and ten tiles in a three-up grid
    assert 'id="install"' in body and 'href="../demo/"' in body and 'href="../install/"' in body
    assert 'LEGO' not in body
    assert 'not affiliated with the LEGO Group, Rebrickable, Brickset or BrickLink' in text
    from brickwork.version import __version__
    assert f'{__version__} · tested on a real collection' in body and f'Brick Work {__version__}' in body
    assert len(text.encode()) + sum((site / 'assets' / n).stat().st_size for n in ('site.css', 'marketing.css', 'shell.css', 'site.js')) < 130_000
    assert len(home_text.encode()) + sum((site / 'assets' / n).stat().st_size for n in ('home.css', 'home.js', 'home-viewer.js', 'videos.css', 'videos.js')) < 65_000
    assert (site / 'assets/shell.css').stat().st_size < 16_000   # every page loads it


def test_landing_workbench_is_three_up_at_desktop(site):
    """#815 round 8: the features page workbench is the approved frame's three-up grid, still holding its eleven cards and their links."""
    from scripts.build_site import site_base

    text = (site / 'features/index.html').read_text()
    grid = re.search(r'<div class="([^"]*workbench-grid[^"]*)">', text)
    assert grid
    assert 'g3' in grid[1].split()                     # the frame's grid g3, not the old g2
    workbench = text[grid.end():].split('<div class="btns">', 1)[0]
    links = re.findall(r'<a class="card wf-card" href="([^"]+)">', workbench)
    base = site_base()
    assert [link[len(base):] if link.startswith(base) else link for link in links] == [
        '../workflows/sync/', '../docs/how-to/identify-a-minifigure/', '../workflows/#check-set-parts',
        '../workflows/part-runner/', '../workflows/#matcher', '../docs/how-to/receive-an-order/',
        '../docs/how-to/storage/', '../docs/how-to/find-sets-to-build/',
        '../docs/tutorials/find-the-sets-in-a-bulk-lot/', '../docs/tutorials/build-from-what-you-have/',
        '../docs/tutorials/value-and-selling/',
    ]
    assert len(links) == 11                            # Sync and ten tiles, unchanged
    css = (ROOT / 'scripts/site/marketing.css').read_text()
    assert '.workbench-grid>.wf-card:first-child{grid-column:1/-1}' in css, 'the approved frame'


def test_workflow_walkthroughs_are_complete_without_javascript(site):
    text = (site / 'workflows/index.html').read_text()
    for anchor in ('part-spotter', 'check-set-parts', 'part-picker', 'matcher'):
        assert f'id="{anchor}"' in text, anchor
    assert text.count('class="card wf-card') == 11     # Sync and ten workflow cards in three groups
    assert text.count('class="chip"') == 11
    assert 'to capture' not in text and 'data-walkthrough' not in text
    assert 'Sync your sites, then work at the table.' in text


def test_workflows_hub_cards_groups_anchors_and_retired_names(site):
    """#815: the hub shows Sync first with 'New in 1.2.1', then the ten workflow cards in three groups in order, keeping the four old anchors and dropping retired names."""
    text = (site / 'workflows/index.html').read_text()
    body = text.split('<main', 1)[1].split('</main>', 1)[0]
    cards = re.findall(r'<a class="card wf-card[^"]*"[^>]*>.*?</a>', body, re.S)
    assert len(cards) == 11
    assert 'id="sync"' in cards[0]
    assert 'New in 1.2.1' in cards[0]
    assert re.search(r'href="(?:\.\./)?workflows/sync/"', cards[0])
    assert re.findall(r'<h3>([^<]+)</h3>', cards[0]) == ['Sync']
    groups = (
        ('At the table', ['Part Spotter', 'Set Inspector', 'Part Runner', 'Matchmaker']),
        ('Sort and place', ['Lot Sorter', 'Storage', 'Orders']),
        ('Decide', ['Build Scout', 'Order missing parts', 'Sell this copy']),
    )
    positions = [body.index(f'<span class="label">{label}</span>') for label, _ in groups]
    assert body.index('id="sync"') < positions[0] < positions[1] < positions[2]
    for index, (label, expected_names) in enumerate(groups):
        start = positions[index]
        end = positions[index + 1] if index + 1 < len(groups) else len(body)
        chunk = body[start:end]
        assert re.findall(r'<h3>([^<]+)</h3>', chunk) == expected_names, label
    for anchor in ('part-spotter', 'check-set-parts', 'part-picker', 'matcher'):
        assert body.count(f'id="{anchor}"') == 1, anchor
    card_text = re.sub(r'<[^>]+>', ' ', ''.join(cards))
    assert 'Build it' not in card_text and 'Set detection' not in card_text


def test_workflows_hub_keeps_every_old_anchor(site):
    """#815: the hub keeps every anchor main's workflows.html had, as well as one for each new card."""
    text = (site / 'workflows/index.html').read_text()
    for anchor in ('part-spotter', 'check-set-parts', 'part-picker', 'matcher', 'rest'):
        assert text.count(f'id="{anchor}"') == 1, anchor
    for card_id in ('sync', 'lot-sorter', 'storage', 'orders', 'build-scout', 'order-missing-parts', 'sell-this-copy'):
        assert text.count(f'id="{card_id}"') == 1, card_id


def test_the_sync_page_leads_to_the_demo(site):
    body = (site / 'workflows/sync/index.html').read_text()
    assert re.search(r'href="[^"]*demo/workbench/sync/">Try it in the demo</a>', body)
    assert (site / 'demo/workbench/sync/index.html').is_file()


def test_sync_page_gates_swap_only_their_own_copy(site, tmp_path, monkeypatch):
    """#815: build_pages resolves the gates before it reads the header, so a gated title works and each flag swaps only its own copy."""
    import scripts.build_site as build_site

    original = dict(build_site.SYNC_SHIPPED)

    def built(**flags):
        monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**original, **flags})
        out = tmp_path / '-'.join(sorted(flags))
        build_site.build_pages(out)
        return (out / 'workflows' / 'sync' / 'index.html').read_text()

    shipped = (site / 'workflows' / 'sync' / 'index.html').read_text()   # the fixture's build: every flag off
    owl = built(brickowl=True)
    link = built(bricklink_sync_page=True)
    details = built(brickset_details=True)

    brick_owl_name = 'Brick Owl'                                               # #522, on-only
    bricklink_on = 'orders you pick on the BrickLink page, with one Undo for the run'   # #521, IF MERGES text
    brickset_on = 'notes, rating, wanted priority and the eight flags, each only if you tick it'   # #690, IF MERGES text
    for text in (shipped, link, details):
        assert brick_owl_name not in text
    assert brick_owl_name in owl
    assert '<title>Set sync: Rebrickable, Brickset and Brick Owl · Brick Work</title>' in owl
    assert '<title>Set sync: Rebrickable and Brickset · Brick Work</title>' in shipped
    for text in (shipped, owl, details):
        assert bricklink_on not in text
    assert bricklink_on in link
    for text in (shipped, owl, link):
        assert brickset_on not in text
    assert brickset_on in details
    card_on = 'orders, the price guide and your store lots come in and nothing goes back to your store'   # #521 store lots, on the card too
    card_off = 'Sync BrickLink: it brings orders, prices and files'
    assert card_on in link and card_off not in link
    for text in (shipped, owl, details):
        assert card_off in text and card_on not in text
    for text in (shipped, owl, link, details):
        assert "Send a copy&#x27;s purchase date" in text or "Send a copy's purchase date" in text   # a copy's, at every setting (#522 sends a wish's price)


def test_brick_owl_absent_from_flag_off_build(tmp_path, monkeypatch):
    """#815: with the brickowl flag off, no built site page and not llms.txt names Brick Owl or carries id="brickowl". Copy-check allowance: none.
    docs/ and demo/ are built by other apps with their own content (a demo collection may name any shop); the gate governs this site's copy."""
    import scripts.build_site as build_site

    # Build with the flag off exactly as the shipped build uses it (test_sync_page_gates_swap_only_their_own_copy's way).
    original = dict(build_site.SYNC_SHIPPED)
    monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**original, 'brickowl': False})
    assert build_site.SYNC_SHIPPED['brickowl'] is False
    out = tmp_path / 'flag-off'
    build_site.build(out)

    # Glob the built site's pages; docs/ is Zensical's and demo/ is the app's, neither holds gated site copy.
    # changelog/ renders CHANGELOG.md, whose released notes name Brick Owl since 1.2.1; it holds no gated copy either.
    pages = sorted(f for f in out.rglob('*.html') if f.relative_to(out).parts[0] not in ('docs', 'demo', 'changelog'))
    assert pages
    assert (out / 'llms.txt').is_file()
    # Copy-check allowance: none. No built site copy may mention Brick Owl, in any page or in llms.txt.
    for file in [*pages, out / 'llms.txt']:
        text = file.read_text()
        assert 'Brick Owl' not in text, file          # case-sensitive: the gated copy spells it so
        if file.suffix == '.html':
            assert all(attrs.get('id') != 'brickowl' for _, attrs in Elements(text).elements), file


def test_landing_sync_band_and_workbench_sync_tile(monkeypatch):
    """#815: the band follows the hero on the features page, Sync shows its cropped preview in the right column and first workbench tile, and the Brick Owl drawer follows the flag on both pages."""
    import scripts.build_site as build_site

    original = dict(build_site.SYNC_SHIPPED)

    def features(**flags):
        monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**original, **flags})
        source = (build_site.SITE / 'pages/features.html').read_text()
        body = build_site.apply_gates(source).partition('\n---\n')[2]
        return build_site.fill(body, '../')

    shipped = features(brickowl=False)
    owl = features(brickowl=True)
    band = '<div class="sec alt" id="sync">'
    assert band in shipped
    before = shipped.split(band, 1)[0]
    assert before.count('<div class="sec') == 1      # the hero's section, nothing else, precedes the band
    assert '<div class="hero">' in before and 'Who it is for' not in before
    band_body = shipped.split(band, 1)[1].split('id="workbench"', 1)[0]
    assert '<h2>Your sites, one place you host.</h2>' in band_body
    assert 'Owned sets, wishlist, part lists and Lost Parts.' in band_body
    assert 'Sets you own or want, with counts.' in band_body
    assert 'Orders, prices and wanted-list files.' in band_body
    assert 'How Sync works' in band_body and 'href="../workflows/sync/"' in band_body
    assert 'Every run shows a preview first. Nothing is sent until you have read it and pressed Run.' in band_body
    assert 'Brick Owl' not in band_body
    owl_band = owl.split(band, 1)[1].split('id="workbench"', 1)[0]
    assert 'Brick Owl' in owl_band and 'Owned and wanted sets, your wishlists, and the lots in your Brick Owl collection.' in owl_band
    assert '<!--gate' not in shipped and '<!--gate' not in owl

    pic = '<div class="band-pic">'
    assert band_body.index('How Sync works') < band_body.index(pic)  # the picture follows the actions
    preview = band_body.split(pic, 1)[1]
    assert 'sync-preview-desktop-1440-light.png' in preview
    assert 'sync-preview-phone-390-light.png' in preview
    assert preview.count('<picture>') == 2 and preview.count('<img class="main"') == 2
    assert '--x:32;--y:372;--w:1116;--h:375;--full:1440' in preview   # desktop band crop
    assert '--x:40;--y:770;--w:700;--h:525;--full:780' in preview     # phone crop, in the PNG's 2x pixels

    workbench = shipped.split('id="workbench"', 1)[1].split('<div class="btns">', 1)[0]
    links = re.findall(r'<a class="card wf-card" href="([^"]+)">', workbench)
    names = re.findall(r'<h3>([^<]+)</h3>', workbench)
    assert len(links) == len(names) == 11
    assert links[0] == '../workflows/sync/'
    assert names == ['Sync', 'Part Spotter', 'Set Inspector', 'Part Runner', 'Matchmaker', 'Orders', 'Storage',
                     'Build Scout', 'Lot Sorter', 'Order missing parts', 'Sell this copy']
    assert 'Build it' not in shipped and 'Storage labels' not in shipped and 'Value and selling' not in shipped
    assert '<!-- picture pending' not in workbench
    sync_card = workbench.split('<a class="card wf-card" href="../workflows/sync/">', 1)[1].split('</a>', 1)[0]
    assert '<div class="tile wide">' in sync_card
    assert 'sync-preview-desktop-1440-light.png' in sync_card and 'sync-preview-phone-390-light.png' in sync_card
    assert '--x:32;--y:128;--w:1116;--h:620;--full:1440' in sync_card  # the tile's title-to-chips crop

    for flag, expected in ((False, False), (True, True)):
        monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**original, 'brickowl': flag})
        home_html = build_site.home('')
        home_sync = home_html.split('<section class="hm-sync" id="sync">', 1)[1].split('</section>', 1)[0]
        assert ('Brick Owl' in home_sync) is expected
        assert ('Owned and wanted sets, your wishlists, and the lots in your Brick Owl collection.' in home_sync) is expected
        assert '<!--gate' not in home_html


def test_sync_page_pictures(site):
    """#815: the sync hero shows the band crop, lazy at both widths; How it works shows the Lost Parts card beside its steps; nothing is pending."""
    sync = (site / 'workflows/sync/index.html').read_text()
    before, how = sync.split('<h2>How it works</h2>', 1)
    assert 'sync-preview-desktop-1440-light.png' in before
    assert 'sync-preview-phone-390-light.png' in before
    assert '--x:32;--y:372;--w:1116;--h:375;--full:1440' in before
    assert 'fetchpriority="high"' not in sync                  # both heroes lazy: a hidden eager desktop picture would load on phones too
    assert 'picture pending' not in sync
    steps = how.split('</ol>', 1)
    assert '<div class="stepgrid">' in steps[0] and '<div class="pic2">' in steps[1].split('<div class="sec">', 1)[0]
    srcs = [attrs['src'] for tag, attrs in Elements(how).elements if tag == 'img' and '/img/' in attrs.get('src', '')]
    assert [src.rsplit('/', 1)[1] for src in srcs] == ['lost-parts-phone-390-light.png']


def test_landing_band_actions_sit_left_of_the_pending_slot(site):
    """#815 round 8: the band's drawers and actions sit in the left column; the cropped preview follows them on the right."""
    landing = (site / 'features/index.html').read_text()
    band = landing.split('<div class="sec alt" id="sync">', 1)[1].split('id="workbench"', 1)[0]
    pic = '<div class="band-pic">'
    assert pic in band and '<img' in band
    left = band.split(pic, 1)[0]
    assert '<div class="band-left">' in left and '<div class="band-cells">' in left
    assert 'Owned sets, wishlist, part lists and Lost Parts.' in left   # a drawer link
    assert 'How Sync works' in left
    assert 'Every run shows a preview first. Nothing is sent until you have read it and pressed Run.' in left
    assert band.index('How Sync works') < band.index(pic)     # the picture slot follows the actions


def test_order_and_sell_pages_show_their_captures(site):
    """#815: the two Decide pages show real capture images in their walk cards, with no pending comment left for them."""
    for path, stem in (('workflows/order-missing-parts/index.html', 'order-missing-parts-desktop-1440'),
                       ('workflows/sell-this-copy/index.html', 'sell-this-copy-phone-390')):
        text = (site / path).read_text()
        srcs = [attrs['src'] for tag, attrs in Elements(text).elements
                if tag == 'img' and '/img/' in attrs.get('src', '')]
        assert [src.rsplit('/', 1)[1] for src in srcs] == [f'{stem}-light.png'], path
        assert 'picture pending' not in text, path


def test_crop_token_renders_the_region_and_missing_capture_fails():
    """#815: an @x,y,w,h token wraps the picture in a crop window sized by the PNG, and a missing capture raises at build time."""
    from scripts.build_site import fill

    markup = fill('{pic:sync-preview-desktop-1440@32,372,1116,460|alt}', '')
    assert '<div class="crop" style="--x:32;--y:372;--w:1116;--h:460;--full:1440">' in markup
    assert '<img class="main"' in markup and 'assets/img/sync-preview-desktop-1440-light.png' in markup
    assert markup.count('<source') == 3                        # light/dark AVIF and dark PNG; the light PNG is the img
    assert 'fetchpriority="high"' in fill('{pic:!sync-preview-desktop-1440@32,372,1116,460|alt}', '')
    with pytest.raises(FileNotFoundError):
        fill('{pic:missing@0,0,10,10|x}', '')
    for bad in ('32,372,1116,600', '0,0,0,10', '-1,0,10,10', '0,0,10'):      # past the 1440x900 capture, empty, negative, short
        with pytest.raises((RuntimeError, ValueError)):
            fill('{pic:sync-preview-desktop-1440@' + bad + '|alt}', '')


def test_use_cases_have_nine_cards_in_three_groups(site):
    text = (site / 'use-cases/index.html').read_text()
    assert text.count('<article') == 9
    for group in ('uc-table', 'uc-plan', 'uc-scripts'):
        assert f'id="{group}"' in text
    assert 'Planned' in text
    order = next(card for card in text.split('<article') if '<h3 class="layout-39">Receive a parts order' in card)
    assert '<picture' not in order          # no capture while the demo's pictures are placeholders (the screenshots test below)


def test_site_pages_show_the_real_world_pictures_and_no_placeholder(site):
    """Ulf, 2026-11-13: the site shows the demo's real-sets world (#332) and never a placeholder. The home page and the workflows page carry the captures
    (scripts/site_shots.py, rendered with no_tiles); every picture they name is in the build, and no page carries a capture of the old drawings."""
    for name, wanted in (('features/index.html', ('1c-sets-desktop-1440', '3a-matcher-phone-390', '3e-start-phone-390', '3c-picker-sets-phone-390', '12b-count-what-arrived-desktop-1440')),
                         ('workflows/index.html', ('part-spotter-photo', '3e-start-phone-390', '3c-picker-sets-phone-390', '3a-matcher-phone-390', 'lot-detect-desktop-1440',
                                                  '12c-list-and-detail-desktop-1440', '12b-count-what-arrived-desktop-1440', 'scout-list-desktop-1440'))):
        text = (site / name).read_text()
        for stem in wanted:
            assert f'{stem}-light.png' in text and f'{stem}-dark.png' not in text, (name, stem)   # these pages are always light
        for tag, attrs in Elements(text).elements:
            for url in (attrs.get('src', '') + ' ' + attrs.get('srcset', '')).split():
                if '/img/' in url:
                    assert (site / 'assets/img' / url.rsplit('/', 1)[1]).is_file(), (name, url)


def test_picture_alt_describes_the_screen_and_avoids_the_brand(site):
    """#815 round 8: each workflow picture's alt says what is on screen as "Tool: what is on screen"; no alt names the brand."""
    slugs = ('sync', 'part-spotter', 'set-inspector', 'part-runner', 'matchmaker',
             'lot-sorter', 'build-scout', 'orders', 'storage', 'order-missing-parts', 'sell-this-copy')
    pages = [site / 'index.html', site / 'features/index.html', site / 'workflows/index.html']
    pages += [site / f'workflows/{slug}/index.html' for slug in slugs]
    for page in pages:
        for tag, attrs in Elements(page.read_text()).elements:
            if tag != 'img':
                continue
            alt = attrs.get('alt', '')
            assert 'LEGO' not in alt, (page, alt)
            if '/img/' not in attrs.get('src', ''):        # the wordmark and other chrome are not workflow pictures
                continue
            if alt.startswith('Brick Work on'):            # the landing's two hero shots
                continue
            assert 'alt' in attrs and attrs['alt'].strip(), (page, attrs)
            assert ':' in alt and alt.split(':', 1)[1].strip(), (page, alt)


def picture_scale(name):
    """Phone captures are drawn at twice the pixels (scripts/site_shots.py), so their width and height attributes are half the file's."""
    return 2 if '-phone-' in name or '-390-' in name else 1


def test_images_are_local_small_and_dimensioned(site):
    for png in (ROOT / 'scripts/site/img').glob('*.png'):
        assert png.stat().st_size < 300_000, png.name
    for name in ('index.html', 'features/index.html', 'videos/index.html', 'use-cases/index.html', 'workflows/index.html',
                 'workflows/sync/index.html', 'workflows/order-missing-parts/index.html', 'workflows/sell-this-copy/index.html'):
        text = (site / name).read_text()
        eager_home = []
        for tag, attrs in Elements(text).elements:
            if tag == 'source' and attrs.get('srcset', '').endswith('.avif'):
                avif = local_target(site, site / name, attrs['srcset'])      # every capture also comes as AVIF, smaller than its PNG
                assert avif.read_bytes()[4:12] == b'ftypavif' and avif.stat().st_size < avif.with_suffix('.png').stat().st_size, avif.name
            elif tag == 'source' and '/img/' in attrs.get('srcset', ''):
                dimensions = struct.unpack('>II', local_target(site, site / name, attrs['srcset']).read_bytes()[16:24])
                scale = picture_scale(attrs['srcset'])
                assert all(0 <= d - scale * int(attrs[k]) < scale for d, k in zip(dimensions, ('width', 'height')))   # a 2x capture of odd height rounds down
            if tag != 'img':
                continue
            if attrs.get('src', '').endswith('assets/logo-ink.svg'):     # the header's logo, on every page
                assert 'loading' not in attrs and int(attrs['height']) > 0 and 'width' not in attrs
                assert local_target(site, site / name, attrs['src']).is_file()
                if name == 'index.html':
                    eager_home.append(attrs['src'])
                continue
            hero = attrs.get('fetchpriority') == 'high'      # only the castle on the home page loads first; every other picture is lazy
            if hero:
                assert name == 'index.html' and attrs.get('src') == 'life-of-a-set/s00.webp' and 'loading' not in attrs
                eager_home.append(attrs['src'])
            else:
                assert attrs.get('loading') == 'lazy', (name, attrs)
            assert attrs.get('decoding') == 'async'
            assert int(attrs['width']) > 0 and int(attrs['height']) > 0
            if attrs['src'].endswith('.png'):
                dimensions = struct.unpack('>II', local_target(site, site / name, attrs['src']).read_bytes()[16:24])
                scale = picture_scale(attrs['src'])
                assert all(0 <= d - scale * int(attrs[k]) < scale for d, k in zip(dimensions, ('width', 'height')))   # a 2x capture of odd height rounds down
        if name == 'index.html':
            assert eager_home == ['assets/logo-ink.svg', 'life-of-a-set/s00.webp']
        if name.startswith(('features/', 'workflows/')):   # the pages with captures
            assert '<picture>' in text or '<picture ' in text
        assert 'media="(prefers-color-scheme: dark)"' not in text   # all of these are always light
        styles = [attrs['style'] for _, attrs in Elements(text).elements if 'style' in attrs]   # parsed, so quoting, case and spacing cannot hide one
        if name == 'index.html':
            assert all(re.fullmatch(r'--c:#[0-9A-Fa-f]{6}', style) for style in styles)   # only part colour swatches carry a style
        else:
            assert all(re.fullmatch(r'--x:\d+;--y:\d+;--w:\d+;--h:\d+;--full:\d+', style) for style in styles)  # only #815 crop windows carry a style
        assert '{{' not in text and '<sc-' not in text


def test_shared_chrome_and_theme_script(site):
    home = (site / 'index.html').read_text()
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in home
    assert 'data-theme-toggle' not in home
    assert '<header class="hm-top">' in home and '<header class="top">' not in home
    assert re.search(r'<script src="assets/site\.js" defer>', home)
    assert re.findall(r'<meta name="theme-color"[^>]*>', home) == ['<meta name="theme-color" content="#FFC629">']
    home_header = home.split('<header class="hm-top">', 1)[1].split('</header>', 1)[0]
    for label in ('Videos', 'Part encyclopedia', 'How it works', 'Demo', 'Docs', 'Install'):
        assert f'>{label}</a>' in home_header, label
    assert 'assets/logo-ink.svg' in home_header
    assert 'lockup-horizontal' not in home

    videos = (site / 'videos/index.html').read_text()
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in videos
    assert 'data-theme-toggle' not in videos
    assert re.findall(r'<meta name="theme-color"[^>]*>', videos) == ['<meta name="theme-color" content="#FFC629">']

    # docs/ is the Zensical user-docs site with its own chrome (App Standard, Maintenance § User docs).
    for name in ('features/index.html', 'use-cases/index.html', 'workflows/index.html', 'api/index.html', 'mcp/index.html'):
        text = (site / name).read_text()
        assert '<html lang="en" class="tw-light" data-theme-fixed>' in text and 'data-theme-toggle' not in text
        assert re.findall(r'<meta name="theme-color"[^>]*>', text) == ['<meta name="theme-color" content="#FFC629">']
        assert text.count('<header class="hm-top">') == 1 and '<header class="top">' not in text
        assert re.search(r'<script src="(?:../)?assets/site.js" defer>', text)
        assert 'lockup-horizontal' not in text
        for label in ('Demo', 'Docs', 'Changelog', 'GitHub', 'API', 'MCP'):   # the header and the footer together
            assert f'>{label}</a>' in text
    # The old bar stays for the pages without the shell (the AI Build-Off pages): its wordmark in both themes.
    from scripts.build_site import page
    bar = page('T', '<p>B</p>', 1, current=None)
    assert 'data-theme-toggle' in bar
    elements = Elements(bar).elements
    logos = [attrs for tag, attrs in elements if tag == 'img' and attrs.get('alt') == 'Brick Work']
    assert len(logos) == 1  # The header carries the wordmark; the footer is text columns.
    assert logos[0]['src'] == '../assets/lockup-horizontal-light.png'
    dimensions = struct.unpack('>II', (site / 'assets/lockup-horizontal-light.png').read_bytes()[16:24])
    assert dimensions == (int(logos[0]['width']), int(logos[0]['height']))
    assert dimensions[0] >= 2 * 160
    sources = [attrs for tag, attrs in elements if tag == 'source' and attrs.get('srcset', '').endswith('assets/lockup-horizontal-dark.png')]
    assert len(sources) == 1 and sources[0]['media'] == '(prefers-color-scheme: dark)'
    for theme in ('light', 'dark'):
        name = f'lockup-horizontal-{theme}.png'
        assert (site / 'assets' / name).read_bytes() == (ROOT / 'static/brickwork' / name).read_bytes()
        assert struct.unpack('>II', (site / 'assets' / name).read_bytes()[16:24]) == dimensions
    assert not list((site / 'assets').glob('lockup*.svg'))
    script = (site / 'assets/site.js').read_text()
    css = (site / 'assets/site.css').read_text()
    for removed in ('device-switch', 'desktop-device', 'desktop-frame', 'data-device'):
        assert removed not in script + css
    assert '.phone-frame{max-width:340px;margin:auto}' in css
    assert 'localStorage.getItem' in script and 'localStorage.setItem' in script
    assert 'try {' in script and 'catch' in script
    assert 'prefers-color-scheme: dark' in script
    assert (site / 'demo/demo-manifest.json').is_file()


def test_javascript_theme_and_step_state():
    """Exercise the actual script with a tiny DOM, including storage being blocked."""
    import shutil
    import subprocess
    rendered.need_node()
    harness = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor() { this.attrs = {}; this.dataset = {}; this.events = {}; this.children = []; }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k, fn) { this.events[k] = fn; }
  append(child) { this.children.push(child); }
  click() { this.events.click(); }
}
for (const blocked of [false, true]) {
  const classes = new Set();
  const root = {classList: {
    toggle(k, enabled) { enabled ? classes.add(k) : classes.delete(k); },
    contains(k) { return classes.has(k); }, add(k) { classes.add(k); }
  }};
  const toggle = new Element(), source = new Element();
  const back = new Element(), next = new Element(), status = new Element();
  const steps = ['Pick a copy', 'Choose an order', 'Count each part'].map(title => {
    const step = new Element();
    step.querySelector = selector => selector === 'h3' ? {textContent:title} : new Element();
    return step;
  });
  const frames = steps.map(() => new Element());
  const flow = {
    querySelectorAll: selector => selector === '.steps li' ? steps : frames,
    querySelector: selector => ({'[data-back]':back, '[data-next]':next, '[data-step-status]':status}[selector])
  };
  const document = {
    documentElement:root, createElement:() => new Element(),
    querySelector:selector => selector.startsWith('.a-vid') ? (player ? null : video) : selector === '.a-player' ? player : toggle,
    querySelectorAll:selector => ({'picture source':[source], '[data-walkthrough]':[flow], '[data-yt]':[video, button], '[data-copy]':[]}[selector])
  };
  let player = null, scrolled = 0;
  const video = new Element(), button = new Element();
  video.dataset.yt = button.dataset.yt = 'abc';
  video.getAttribute = () => 'Watch match 1';
  video.replaceWith = made => { player = made; player.scrollIntoView = () => { scrolled++; }; };
  Element.prototype.focus = () => {};
  let saved = 'dark';
  const storage = {
    getItem() { if (blocked) throw Error('blocked'); return saved; },
    setItem(k, value) { if (blocked) throw Error('blocked'); saved = value; }
  };
  const preference = {matches:false, addEventListener(k, fn) { this.change = fn; }};
  vm.runInNewContext(fs.readFileSync('scripts/site/site.js', 'utf8'), {
    document, window:{matchMedia:() => preference}, localStorage:storage
  });
  assert.equal(classes.has('js'), true);
  let kept = 0;
  const press = more => ({preventDefault() { kept++; }, ...more});
  video.events.click(press({metaKey:true}));
  assert.equal(player, null); assert.equal(kept, 0);   // nothing from YouTube before a plain press
  (blocked ? video : button).events.click(press());
  assert.equal(kept, 1); assert.equal(player.children.length, 1);
  assert.match(player.children[0].src, /^https:\/\/www\.youtube-nocookie\.com\/embed\/abc\?autoplay=1/);
  assert.equal(scrolled, blocked ? 0 : 1);
  button.events.click(press());
  assert.equal(player.children.length, 1); assert.equal(scrolled, blocked ? 1 : 2);   // a second press only scrolls to the player
  assert.equal(classes.has('tw-dark'), !blocked);
  assert.equal(frames[0].hidden, false);
  assert.equal(frames[1].hidden, true);
  next.click(); assert.match(status.textContent, /Step 2 of 3/);
  back.click(); back.click(); assert.match(status.textContent, /Step 3 of 3/);
  steps[0].children[0].click(); assert.match(status.textContent, /Pick a copy/);
  if (blocked) {
    preference.matches = true; preference.change(); assert.equal(classes.has('tw-dark'), true);
  }
  toggle.click(); assert.equal(classes.has('tw-light'), true);
  assert.equal(source.media, 'not all');
  toggle.click(); assert.equal(source.media, 'all');
  assert.equal(classes.has('tw-dark'), true);
  if (!blocked) assert.equal(saved, 'dark');
}
'''
    subprocess.run(['node', '-e', harness], cwd=ROOT, check=True, capture_output=True, text=True)


def test_every_image_the_readme_and_the_pages_show_exists_and_is_a_built_capture():
    """The pictures are captures of the built app (scripts/site_shots.py), not design frames: every one the README and the pages name is
    in site_shots.PICTURES or SITE_PICTURES, so a design-project mock-up cannot come back unnoticed."""
    sys_path = str(ROOT / 'scripts')
    import sys
    sys.path.insert(0, sys_path)
    try:
        import site_shots
    finally:
        sys.path.remove(sys_path)
    stems, site_stems = set(site_shots.PICTURES), set(site_shots.SITE_PICTURES)   # the README's captures are the showcase world's, plus the real-world shots site_shots also writes to the README; the site's are the real-sets world's
    stems |= {stem for stem, spec in site_shots.SITE_PICTURES.items() if site_shots.README in spec[-1]}   # a real-world shot written to the README too (#502, #622)
    site_stems |= {'part-spotter-photo', 'roadmap-3d-build-film-still.png'}   # the Part Spotter tile is Ulf's own photo of a 2 x 2 brick (part-spotter/own-photos/test/3003, no overlay), not a capture (Ulf, 2026-11-23); the roadmap still is a frame of the design-prototype film, also not a capture
    shown = set()
    details = tuple(str(p.relative_to(ROOT)) for p in sorted((ROOT / 'scripts/site/pages').glob('workflow-*.html')))   # the #815 detail pages
    for source in ('README.md', 'scripts/site/landing.html', 'scripts/site/pages/features.html', 'scripts/site/use-cases.md', 'scripts/site/pages/workflows.html') + details:
        text = (ROOT / source).read_text()
        names = re.findall(r'(?:src|srcset)="[^"]*?/img/(?:readme/)?([^"/]+\.png)"', text)
        names += [f'{stem.lstrip("!").partition("@")[0]}-{theme}.png' for stem in re.findall(r'\{pic:([^|}]+)\|', text) for theme in ('light', 'dark')]
        for name in names:
            shown.add(name)
            target = ROOT / ('docs/img/readme' if source == 'README.md' else 'scripts/site/img') / name
            assert target.is_file(), f'{source}: {name} is missing'
            assert re.sub(r'-(light|dark)\.png$', '', name) in (stems if source == 'README.md' else site_stems), f'{source}: {name} is not a capture of the built app'
    assert len(shown) >= 2


NOTE = re.compile(r'real Rebrickable set and part pictures.*?BrickLink and Rebrickable', re.S)   # the README's top captures were retaken on the real-sets demo (#332, Ulf 2026-11-16)
REAL_NOTE = re.compile(r"Rebrickable.*?(plain tile|does not sponsor, authorize or endorse)", re.S)


def test_the_picture_notes_are_on_the_readme_the_landing_page_and_the_demo_banner(site):
    """The demo shows seven real sets with Rebrickable's pictures: the landing page and the demo's banner say so (the banner with the LEGO disclaimer, the
    Fair Play policy's wording), and the README's note under its top screenshots says the pictures are real Rebrickable ones."""
    readme = (ROOT / 'README.md').read_text()
    top = readme.split('<!-- /site:skip -->')[0]
    assert NOTE.search(top.split('</picture>')[-1]), 'the README says it right under the screenshots, inside the block GitHub shows'
    assert 'placeholder' not in readme, 'the README shows no placeholder drawings any more'
    landing = (site / 'features/index.html').read_text()
    assert REAL_NOTE.search(landing) and 'placeholder drawings' not in landing
    shim = (site / 'demo' / 'demo-shim.js').read_text()
    banner = shim.split('// The banner:', 1)[1].split('const realFetch', 1)[0]
    assert 'Set pictures: Rebrickable' in banner and 'LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this site' in banner
    assert 'placeholder' not in banner


def test_legal_pages_footer_and_missing_page(site):
    from scripts.build_site import repository, site_base
    impressum = (site / 'impressum/index.html').read_text()
    body = impressum.split('<main', 1)[1].split('>', 1)[1].split('</main>', 1)[0]
    # Source comments carry the legal reference, not the visible page copy.
    visible = re.sub(r'<[^>]+>|<!--.*?-->', '', body, flags=re.S)
    assert visible.split() == ['Impressum', 'Ulf', 'Weihbold', 'Linz,', 'Austria']
    assert '@' not in impressum
    assert not re.search(r'\d+', visible)
    privacy = (site / 'privacy/index.html').read_text()
    assert 'its own cookies and policy apply after that' in privacy
    assert 'Pictures</strong> of the demo' in privacy and 'does not contact Rebrickable' in privacy
    assert 'Part and set images: Rebrickable.' in (site / 'index.html').read_text()
    assert f'https://github.com/{repository()}/discussions' in privacy
    assert f'https://github.com/{repository()}/issues' in privacy
    footer = (site / 'index.html').read_text().split('<footer', 1)[1]
    assert 'href="impressum/"' in footer and 'href="privacy/"' in footer
    nav = (site / 'index.html').read_text().split('<main', 1)[0]
    assert '>Impressum</a>' not in nav and '>Privacy</a>' not in nav
    missing = (site / '404.html').read_text()
    assert 'That page is not here.' in missing and 'It may have moved. Try one of these.' in missing
    for href in ('#install', 'docs/', 'workflows/', 'assets/site.css'):
        assert f'href="{site_base()}{href}"' in missing
    canonical = [attrs['href'] for tag, attrs in Elements((site / 'docs/index.html').read_text()).elements
                 if tag == 'link' and attrs.get('rel') == 'canonical']
    origin = 'https://brick-work.app' if site_base() == '/' else 'https://ulef1005.github.io'
    assert canonical == [origin + site_base() + 'docs/']


def test_all_absolute_html_and_css_paths_resolve(site):
    from scripts.build_site import site_base
    base = site_base()
    checked = set()
    for file in site.rglob('*'):
        if file.suffix not in ('.html', '.css'):
            continue
        text = file.read_text()
        if file.suffix == '.html':
            urls = [candidate for _, attrs in Elements(text).elements for key, url in attrs.items()
                    if key in ('href', 'src', 'srcset')
                    for candidate in ([s.strip().split()[0] for s in url.split(',')] if key == 'srcset' else [url])]
        else:
            urls = re.findall(r'url\([\s\'\"]*([^\s\'\")]+)', text)
        for url in urls:
            if not url.startswith('/') or url.startswith('//'):
                continue
            path = unquote(urlsplit(url).path)
            assert path.startswith(base), f'{file}: outside base: {url}'
            target = site / path[len(base):]
            if target.is_dir():
                target /= 'index.html'
            assert target.is_file(), f'{file}: broken absolute path: {url}'
            checked.add(target.relative_to(site).as_posix())
    assert any(path.startswith('demo/static/') for path in checked)
    assert any(path.startswith('demo/') and path.endswith('index.html') for path in checked)
    # The existing CSS URL check also follows relative font URLs in the docs.
    assert list((site / 'docs/assets/fonts').glob('*.woff2'))


@pytest.mark.parametrize('base', ['demo/', '/demo', '//demo/', '/demo/../', '/a/../', '/./', '/.../', 'https://example.org/'])
def test_invalid_site_base_is_rejected(monkeypatch, base):
    from scripts.build_site import site_base
    monkeypatch.setenv('SITE_BASE', base)
    with pytest.raises(ValueError, match='SITE_BASE'):
        site_base()


@pytest.mark.parametrize('repository,expected', [
    ('example/another-repo', '/another-repo/'),
    ('owner/brick.work', '/brick.work/'),
])
@pytest.mark.parametrize('base', [None, ''])
def test_default_site_base_uses_repository_name(monkeypatch, repository, expected, base):
    from scripts.build_site import site_base
    if base is None:
        monkeypatch.delenv('SITE_BASE', raising=False)
    else:
        monkeypatch.setenv('SITE_BASE', base)
    monkeypatch.setenv('GITHUB_REPOSITORY', repository)
    assert site_base() == expected


def test_local_target_uses_site_base(monkeypatch):
    monkeypatch.setenv('SITE_BASE', '/brick.work/')
    site = Path('/site')
    assert local_target(site, site / '404.html', '/brick.work/assets/site.css') == site / 'assets/site.css'


@pytest.mark.parametrize('prefix', ['"', "'", '(', '='])
@pytest.mark.parametrize('path,target', [
    ('/static/x', '/brick-work/demo/static/x'),
    ('/brand/x', '/brick-work/demo/static/brickwork/x'),
    ('/fonts/x', '/brick-work/demo/static/fonts/x'),
    ('../static/x', '../static/x'),
    ('/demo/static/x', '/demo/static/x'),
    ('https://example.com/static/x', 'https://example.com/static/x'),
])
def test_copied_demo_html_rewrites_only_root_paths(prefix, path, target):
    from scripts.build_site import rewrite_demo_html
    assert rewrite_demo_html(prefix + path, '/brick-work/demo/') == prefix + target


@pytest.mark.parametrize('name', ['web/toni/offline.html', 'brickwork/head-block.html'])
def test_copied_demo_html_root_paths_use_demo_base(site, name):
    from scripts.build_site import site_base
    source = (ROOT / 'static' / name).read_text()
    built = (site / 'demo/static' / name).read_text()
    roots = re.findall(r'''["'(=](/(?:static|brand|fonts)/[^"'\s)<>]+)''', source)
    assert roots
    for root in roots:
        _, kind, path = root.split('/', 2)
        mapped = {'static': '/static/', 'brand': '/static/brickwork/', 'fonts': '/static/fonts/'}[kind] + path
        assert site_base() + 'demo' + mapped in built
    assert not re.search(r'''["'(=]/(?:static|brand|fonts)/''', built)


def test_install_and_coming_from_pages_exist_and_cross_link(site):
    expected = {'install/': 'Install Brick Work in about five minutes.', 'coming-from/rebrickable/': 'Coming from Rebrickable or Brickset.',
                'coming-from/bricklink/': 'Coming from BrickLink.', 'coming-from/bricktracker/': 'Coming from BrickTracker.',
                'coming-from/other/': 'Coming from another app.',
                'coming-from/': 'Coming from another tool.', 'coming-from/brickie/': 'Coming from Brickie.'}
    for path, heading in expected.items():
        text = (site / path / 'index.html').read_text()
        assert heading in text, path
        assert 'aria-current="page"' in text.split('</header>')[0] or path.startswith('coming-from/'), path
    for path in expected:
        if path.startswith('coming-from/'):
            page = (site / path / 'index.html').read_text()
            rows = page.split('<div class="rows">')[1].split('</div>')[0]
            assert rows.count('<a href=') == 5          # the five rows on the hub and every coming-from page
            label = page.split('<span class="label">')[1].split('</span>')[0]
            assert 'Coming from another tool' in label
            if path != 'coming-from/':                  # every sub-page breadcrumb links back to the hub
                assert re.search(r'<a href="(\.\./)+coming-from/">Coming from another tool</a>', label), path


def test_changelog_page_lists_every_release_with_an_anchor_and_an_atom_feed(site):
    import xml.etree.ElementTree as ET
    from brickwork.version import __version__
    from scripts.build_site import releases
    versions = [version for version, *_ in releases()]
    assert versions[0] == __version__ and versions[-1] == '0.5.0' and len(versions) == len(set(versions)) >= 8
    text = (site / 'changelog/index.html').read_text()
    for version in versions:
        assert f'<details class="rel" id="v{version}"' in text, version
    assert text.count('<details class="rel"') == len(versions) and text.count('<details class="rel" id="v') == len(versions)
    assert f'id="v{__version__}" open' in text and text.count(' open>') == 1          # only the newest is open
    assert 'href="feed.xml"' in text and 'application/atom+xml' in text
    feed = ET.fromstring((site / 'changelog/feed.xml').read_text())
    entries = feed.findall('{http://www.w3.org/2005/Atom}entry')
    assert [e.find('{http://www.w3.org/2005/Atom}title').text for e in entries] == [f'Brick Work {v}' for v in versions]


def test_the_footer_says_how_to_write_to_the_project(site):
    """#1901: on a page of the site, of the docs and on the privacy page; the @ is encoded, so the Impressum's source holds none."""
    for path in ('', 'docs/', 'docs/how-to/check-set-parts/', 'privacy/', 'impressum/'):
        footer = (site / path / 'index.html').read_text().split('<footer', 1)[1]
        assert '<a href="mailto:contact&#64;brick-work.app">Contact</a>' in footer, path


def test_about_page_and_the_nav_that_reaches_it(site):
    text = (site / 'about/index.html').read_text()
    assert 'Ulf Weihbold, Linz' in text and 'MIT' in text and 'decision records in the repository' in text
    assert 'github.com/' in text and 'aria-current' not in text.split('</header>')[0]   # About is not in the menu; the footer links it
    assert '<a href="about/">About</a>' in (site / 'index.html').read_text().split('<footer', 1)[1]


def test_every_website_page_has_the_one_shell(site):
    """One yellow header, always light and the right area on every page outside docs/, demo/, the AI Build-Off and the redirect stubs."""
    own = ('', 'videos', 'life-of-a-set')   # these style themselves: the header, no area
    checked = set()
    for file in site.rglob('*.html'):
        parts = file.relative_to(site).parts
        text = file.read_text()
        if parts[0] in ('docs', 'demo', 'build-test') or 'http-equiv="refresh"' in text:
            continue
        name = file.relative_to(site).as_posix()
        folder = parts[0] if len(parts) > 1 else ''
        area = '404' if name == '404.html' else None if folder in own else folder
        assert text.count('<header class="hm-top">') == 1 and '<header class="top">' not in text, name
        assert 'data-theme-toggle' not in text and '<html lang="en" class="tw-light" data-theme-fixed>' in text, name
        assert re.findall(r'<main\b[^>]*\bdata-area="([^"]*)"', text) == ([] if area is None else [area]), name
        assert text.count('assets/shell.css">') == 1, name
        assert not re.search(r'<source\b[^>]*prefers-color-scheme:\s*dark', text), name
        checked.add(name)
    assert {'index.html', '404.html', 'videos/index.html', 'life-of-a-set/index.html', 'features/index.html', 'changelog/index.html',
            'coming-from/rebrickable/index.html', 'privacy/index.html'} <= checked
    assert (site / 'assets/logo-ink.svg').is_file()


@pytest.mark.parametrize('path,label', [('', None), ('videos/', 'Videos'), ('life-of-a-set/', 'How it works'), ('install/', 'Install'),
                                        ('coming-from/rebrickable/', 'Install'), ('features/', None), ('changelog/', None), ('privacy/', None)])
def test_the_header_marks_the_item_of_the_page(site, path, label):
    header = (site / path / 'index.html').read_text().split('<header class="hm-top">', 1)[1].split('</header>', 1)[0]
    marked = re.findall(r'<a\b[^>]*aria-current="page"[^>]*>([^<]+)</a>', header)
    assert marked == ([] if label is None else [label, label])


def test_the_build_off_pages_keep_their_bar(site):
    pages = [p for p in (site / 'build-test').rglob('index.html')]
    for file in pages:
        text = file.read_text()
        assert '<header class="top">' in text and '<header class="hm-top">' not in text and 'shell.css' not in text, file


def test_every_site_page_has_its_own_description_canonical_and_social_tags_and_no_noindex(site):
    from scripts.build_site import origin, site_base
    seen = set()
    for path in ('', 'features/', 'videos/', 'install/', 'workflows/', 'changelog/', 'about/', 'use-cases/', 'impressum/', 'privacy/', 'coming-from/rebrickable/',
                 'coming-from/bricklink/', 'coming-from/bricktracker/', 'coming-from/other/', 'coming-from/', 'coming-from/brickie/', 'roadmap/'):
        text = (site / path / 'index.html').read_text()
        description = re.search(r'<meta name="description" content="([^"]+)"', text)[1]
        assert description not in seen, path
        seen.add(description)
        assert f'<link rel="canonical" href="{origin() + site_base() + path}">' in text, path
        for tag in ('og:title', 'og:description', 'og:url', 'twitter:card'):
            assert tag in text, (path, tag)
    for file in site.rglob('*.html'):
        assert 'noindex' not in file.read_text(), file


def test_home_page_has_software_application_structured_data(site):
    import json
    text = (site / 'index.html').read_text()
    data = json.loads(re.search(r'<script type="application/ld\+json">(.+?)</script>', text)[1])
    assert data['@type'] == 'SoftwareApplication' and data['name'] == 'Brick Work' and data['offers']['price'] == '0'
    assert data['author']['name'] == 'Ulf Weihbold' and data['license'].endswith('/MIT')


def test_robots_and_sitemaps_point_at_this_sites_address(site):
    import xml.etree.ElementTree as ET
    from scripts.build_site import origin, site_base
    base = origin() + site_base()
    signals = 'Content-Signal: search=yes, ai-input=yes, ai-train=yes\nAllow: /\n'
    demo = f'{site_base()}demo/'
    assert (site / 'robots.txt').read_text() == (f'User-agent: *\n{signals}\n'
                                                f'User-agent: bingbot\n{signals}Allow: {demo}$\nAllow: {demo}static/\nDisallow: {demo}\n\n'
                                                f'# For AI assistants: {base}llms.txt (the short facts), {base}llms-full.txt (the key docs in one file) and {base}agent-guide.md (a guide for a person\'s own AI agent)\n'
                                                f'Sitemap: {base}sitemap.xml\n')
    assert (site / 'favicon.ico').read_bytes() == (site / 'assets/favicon.ico').read_bytes()
    security = (site / '.well-known/security.txt').read_text()
    assert f'Canonical: {base}.well-known/security.txt' in security and 'Contact: https://github.com/' in security and '@' not in security
    assert security.count('Expires: ') == 1
    ns = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    index = ET.fromstring((site / 'sitemap.xml').read_text())
    assert [e.find(ns + 'loc').text for e in index] == [f'{base}sitemap-pages.xml', f'{base}docs/sitemap.xml']
    locs = [e.find(ns + 'loc').text for e in ET.fromstring((site / 'sitemap-pages.xml').read_text())]
    assert base in locs and f'{base}install/' in locs and f'{base}coming-from/other/' in locs and f'{base}coming-from/' in locs and f'{base}coming-from/brickie/' in locs and f'{base}demo/' in locs
    assert all(loc.startswith(base) for loc in locs) and len(locs) == len(set(locs))
    assert (site / 'docs/sitemap.xml').is_file()


def test_the_main_pages_have_titles_that_say_what_they_are(site):
    """Bing flagged one-word titles as too short (2026-12-23); a search result shows about 60 characters."""
    for name in ('install', 'about', 'workflows', 'use-cases', 'changelog'):
        title = html.unescape(re.search(r'<title>(.+?)</title>', (site / name / 'index.html').read_text())[1])
        assert title.endswith(TITLE_SUFFIX) and 40 <= len(title) <= 60, (name, title)


def test_every_sitemap_page_but_the_demo_has_a_lastmod_on_a_full_clone(site):
    import subprocess
    import xml.etree.ElementTree as ET
    from scripts.build_site import ROOT
    if subprocess.run(['git', 'rev-parse', '--is-shallow-repository'], cwd=ROOT, capture_output=True, text=True).stdout.strip() != 'false':
        pytest.skip('lastmod is left out on a shallow clone')
    ns = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    entries = {e.find(ns + 'loc').text: e.find(ns + 'lastmod') for e in ET.fromstring((site / 'sitemap-pages.xml').read_text())}
    missing = [loc for loc, mod in entries.items() if mod is None and not loc.endswith('/demo/')]
    assert missing == []
    assert len([loc for loc in entries if '/questions/' in loc and not loc.endswith('/questions/')]) == len(QUESTION_SLUGS)


def test_no_page_names_the_pages_address_on_the_apex_build(site):
    from scripts.build_site import site_base
    if site_base() != '/':
        pytest.skip('only the apex build')
    leaks = [str(f.relative_to(site)) for f in site.rglob('*') if f.suffix in ('.html', '.js', '.json', '.txt', '.xml')
             and 'github.io' in f.read_text(errors='ignore')]
    assert not leaks, leaks


def test_the_counter_is_on_every_page_clarity_on_the_site_pages_only_and_the_privacy_page_matches(site):
    tag = 'static.cloudflareinsights.com/beacon.min.js'
    for path in ('', 'features/', 'videos/', 'install/', 'workflows/', 'changelog/', 'about/', 'privacy/', 'coming-from/rebrickable/'):
        text = (site / path / 'index.html').read_text()
        assert text.count(tag) == 1, path
        assert text.count('clarity.ms/tag/') == 1 and text.index('clarity.ms/tag/') < text.index('</head>'), path
        assert 'googletagmanager' not in text and 'google-analytics' not in text, path     # removed 07.12. (Ulf)
    for file in list((site / 'docs').rglob('*.html')) + list((site / 'demo').rglob('*.html')):
        text = file.read_text()
        assert 'clarity.ms' not in text and 'googletagmanager' not in text, file
        shown = '<header class="bw-topbar" data-bw-topbar>' in text     # a redirect stub and the demo's static/ templates are not pages: no bar, no counter
        entry = file == site / 'demo' / 'index.html'     # except /demo/, the entry posts link to: it counts the visit before it forwards (#1352)
        assert text.count(tag) == (1 if shown or entry else 0), file
        assert not entry or text.index(tag) < text.index('http-equiv="refresh"'), file
        assert not shown or text.index(tag) < text.index('</head>'), file
    privacy = (site / 'privacy/index.html').read_text()
    assert 'Cloudflare Web Analytics' in privacy and 'Microsoft Clarity' in privacy and '_clck' in privacy and 'Google' not in privacy and 'hosted here' not in privacy     # the picture line waits for the Rebrickable pictures (#332)


def test_the_questions_hub_answers_the_eight_questions_about_brick_work(site, tmp_path, monkeypatch):
    """#1369: a section below the question pages with eight short answers, in the page's HTML (no FAQPage markup), linking to pages that exist.
    Checked in the fixture's build (every flag off) and with the brickowl flag on, as the release ships it."""
    import scripts.build_site as build_site
    monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**build_site.SYNC_SHIPPED, 'brickowl': True})
    build_site.build_pages(tmp_path / 'owl')
    for owl, hub in ((False, (site / 'questions/index.html').read_text()), (True, (tmp_path / 'owl/questions/index.html').read_text())):
        section = hub.split('<h2 id="about-brick-work">Questions about Brick Work</h2>', 1)[1].split('</div></div>', 1)[0]
        assert re.findall(r'<h3>([^<]+)</h3>', section) == [
            'Is Brick Work free?', 'Do I need a server or a NAS?', 'Does it work on my phone?', 'Where is my collection stored?',
            'Can I bring my collection from Rebrickable, Brickset or BrickLink?', 'How is it different from Rebrickable or Brickset?',
            'Can it identify a part from a photo?', 'Is Brick Work available in German?'], owl
        assert ('sync with Rebrickable, Brickset and Brick Owl</a>' in section) is owl and '<!--' not in section and 'FAQPage' not in hub, owl
        links = re.findall(r'<a href="([^"]+)"', section)
        assert len(links) == 4, owl
        for link in links:
            assert (site / 'questions' / link / 'index.html').resolve().is_file(), link


def test_every_site_page_offers_the_releases_feed_once(site):
    """The website session's crawl (13.11.): the Atom link was only on /changelog/; every marketing page carries it, once, and it reaches feed.xml."""
    pages = [p for p in site.rglob('index.html') if p.relative_to(site).parts[0] not in ('docs', 'demo')] + [site / '404.html']
    assert len(pages) >= 8
    for page in pages:
        links = re.findall(r'<link rel="alternate" type="application/atom\+xml"[^>]*href="([^"]+)"', page.read_text())
        assert len(links) == 1, page
        assert (page.parent / links[0]).resolve() == (site / 'changelog' / 'feed.xml').resolve() or page.name == '404.html', (page, links)


def test_every_page_points_assistants_at_llms_txt(site):
    """The head link and the footer link are on every built site page, and the two files they name are built (the link is relative, so it fits each depth)."""
    assert (site / 'llms.txt').is_file() and (site / 'llms-full.txt').is_file()
    pages = [p for p in site.rglob('index.html') if p.relative_to(site).parts[0] not in ('docs', 'demo')] + [site / '404.html']
    assert len(pages) > 10
    for page in pages:
        text = page.read_text()
        depth = len(page.relative_to(site).parts) - 1
        up = '../' * depth if page.name != '404.html' else None
        links = re.findall(r'<link rel="alternate" type="text/markdown" href="([^"]+)"', text)
        assert len(links) == 1 and links[0].endswith('llms.txt'), page
        from scripts.build_site import site_base
        assert links[0] == ((up if up is not None else site_base()) + 'llms.txt'), page
        assert re.search(r'<li><a href="[^"]*llms\.txt">For AI assistants</a></li>', text), page


def test_docs_and_demo_pages_carry_the_site_top_bar(site):
    """#363 (Ulf, 13.11.): every page of /docs/ and /demo/ has the site's top bar so a visitor can get back. Redirect stubs and the demo's static/
    asset templates are not pages; the bar's links are absolute from the site base."""
    from scripts.build_site import site_base
    base = site_base()
    for area in ('docs', 'demo'):
        pages = [f for f in (site / area).rglob('*.html') if not (area == 'demo' and f.relative_to(site / 'demo').parts[0] == 'static')]
        shown = [f for f in pages if not ('http-equiv="refresh"' in f.read_text() and '<body' not in f.read_text())]
        assert len(shown) > 20 and len(pages) - len(shown) <= 2, area
        for file in shown:
            text = file.read_text()
            assert text.count('<header class="bw-topbar" data-bw-topbar>') == 1, file
            assert f'<a href="{base}install/">Install</a>' in text, file
            top = text.split('<header class="bw-topbar" data-bw-topbar>', 1)[1].split('</header>', 1)[0]
            current = 'Docs' if area == 'docs' else 'Demo'
            assert f'<a href="{base}docs/"' in top and re.findall(r'aria-current="page">([^<]+)<', top) == [current, current], file
    assert (site / 'assets/logo-ink.svg').is_file()
    docs = (site / 'docs/index.html').read_text()
    assert '.md-header{top:var(--bw-topbar-h)}' in docs and '.bs-aside' not in docs
    sets = (site / 'demo/collection/sets/index.html').read_text()
    assert '.bs-aside' in sets and '.md-header' not in sets


def test_the_demo_entry_has_share_tags(site):
    from scripts.build_site import origin, site_base
    text = (site / 'demo/index.html').read_text()
    assert 'http-equiv="refresh"' in text
    assert f'<link rel="canonical" href="{origin() + site_base()}demo/">' in text
    assert 'property="og:image"' in text
    assert 'property="og:title" content="Brick Work demo"' in text
    assert text.count('name="description"') == 1   # one tag: seo_head does not write it, the stub does
    from scripts.build_site import DEMO_DESCRIPTION
    assert f'name="description" content="{DEMO_DESCRIPTION}"' in text and f'property="og:description" content="{DEMO_DESCRIPTION}"' in text
    assert f'property="og:url" content="{origin() + site_base()}demo/"' in text


def test_moved_page_stubs_name_the_new_page_as_canonical(site):
    """Search Console (16.11.) reported the /api/ and /mcp/ stubs as 'Duplicate without user-selected canonical': each stub names its target as canonical."""
    from scripts.build_site import MOVED, origin, site_base
    for folder, _, target in MOVED:
        text = (site / folder / 'index.html').read_text()
        assert text.count('rel="canonical"') == 1, folder
        assert f'<link rel="canonical" href="{origin()}{site_base()}{target}">' in text, folder


def test_every_demo_page_names_the_demo_entry_as_canonical(site):
    """Search Console (16.11.) listed /demo/collection/sets/ as 'Duplicate without user-selected canonical': the demo's pages show one invented collection, so each names the entry, /demo/, as canonical."""
    from scripts.build_site import origin, site_base
    canonical = f'rel="canonical" href="{origin()}{site_base()}demo/"'
    pages = [p for p in (site / 'demo').rglob('*.html') if p.relative_to(site / 'demo').parts[0] != 'static']
    assert len(pages) > 5
    for page in pages:
        assert page.read_text().count(canonical) == 1, page


@pytest.mark.parametrize('opening,summary', [
    ('A feature release. The schema moves in place.', 'A feature release.'),
    ('- **One pull marks the Lost Parts** (#513). A set that had no copy.', 'One pull marks the Lost Parts.'),
    ('- **Is `config.yml` read?** (#1). More.', 'Is config.yml read?'),
    ('> **Important: press Set up once.** Then wait.\n>\n> Do not restart.\n\n**Your sets in 3D.** More.', 'Your sets in 3D. More.'),
])
def test_latest_release_summary_is_plain_text(tmp_path, monkeypatch, opening, summary):
    """The home page's What's new lede is prose: a release that opens with its entries gives the first entry's title, not raw Markdown."""
    import scripts.build_site as build_site
    (tmp_path / 'CHANGELOG.md').write_text(f'# Changelog\n\n## Unreleased\n\n## Brick Work 9.9.9 (schema 4.6) · 2026-11-19\n\n{opening}\n')
    monkeypatch.setattr(build_site, 'ROOT', tmp_path)
    assert build_site.latest_release() == ('9.9.9', '4.6', '2026-11-19', summary)


def test_feed_summary_of_a_release_that_opens_with_entries(tmp_path, monkeypatch):
    """The Atom feed's summary is plain text too: the first entry's title, no Markdown bullet or bold (#482 review of the lede fix)."""
    import scripts.build_site as build_site
    (tmp_path / 'CHANGELOG.md').write_text('# Changelog\n\n## Unreleased\n\n## Brick Work 9.9.9 (schema 4.6) · 2026-11-19\n\n'
                                           '- **One pull marks the Lost Parts** (#513). More.\n\n- **Second** (#514).\n')
    monkeypatch.setattr(build_site, 'ROOT', tmp_path)
    feed = build_site.atom_feed()
    assert '<summary>One pull marks the Lost Parts.</summary>' in feed and '**' not in feed
    (tmp_path / 'CHANGELOG.md').write_text('# Changelog\n\n## Brick Work 9.9.9 (schema 4.6) · 2026-11-19\n\n> **Important: press Set up once.**\n\n**Your sets in 3D.** More.\n')
    assert '<summary>Your sets in 3D. More.</summary>' in build_site.atom_feed()


# The question pages (#544) may name LEGO® under the trademark rules (LEGO Fair Play; Ulf, 2026-11-20: "Titles and text"): as an adjective with
# the ® on every use, or as "the LEGO Group" in the disclaimer; never "LEGOs", "LEGO®s", a bare "LEGO" or another casing, and never in a site path.
NAME_ALLOWED = re.compile(r'LEGO® (?=\w)|(?<=\b[Tt]he )LEGO(?= Group\b)')
NAME_ANY = re.compile(r'lego', re.I)
DISCLAIMER = 'LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project.'
TITLE_SUFFIX = ' · Brick Work'
# The seven pages in the launch kit's order (marketing, § Question pages; Ulf, 2026-11-20: "All seven as ranked").
QUESTION_SLUGS = ('missing-parts-used-set', 'used-set-worth', 'sets-in-a-bulk-lot', 'buy-missing-parts', 'store-and-label-parts',
                  'build-from-loose-parts', 'track-your-collection')


class Readable(HTMLParser):
    """The words a reader or a search engine reads (text, title, description, alt and label attributes) and the page's link targets."""
    READ = ('content', 'alt', 'title', 'aria-label')
    LINKS = ('href', 'src', 'action')

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.words, self.links, self.skip = [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        for key, value in attrs:
            if value and key in self.READ:
                self.words.append(value)
            elif value and key in self.LINKS:
                self.links.append(value)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.words.append(data)


def name_use_errors(text):
    """Each wrong use of the name in a built page: the snippet of words around it, or the site link that carries it."""
    found = Readable(text)
    errors = []
    for words in found.words:
        allowed = {m.start() for m in NAME_ALLOWED.finditer(words)}
        errors += [words[max(0, m.start() - 20):m.end() + 20] for m in NAME_ANY.finditer(words) if m.start() not in allowed]
    own = [link for link in found.links if not re.match(r'^[a-z][a-z0-9+.-]*:|^//', link)]   # relative or rooted: the site's own paths
    errors += [link for link in own if NAME_ANY.search(unquote(link))]
    return errors


@pytest.mark.parametrize('words', [
    'Which parts is my used LEGO® set missing?', 'Most LEGO® sets come with a parts list.',
    'not affiliated with the LEGO Group, Rebrickable', 'The LEGO Group sells single parts.', DISCLAIMER])
def test_the_name_rule_allows_the_adjective_and_the_group(words):
    assert name_use_errors(f'<p>{words}</p>') == []


@pytest.mark.parametrize('words', [
    'My LEGOs are in a box.', 'Sort your LEGO®s.', 'I like LEGO.', 'A LEGO set', 'Lego sets', 'lego parts', 'LEGO®', 'LEGO® .', 'the LEGO shop'])
def test_the_name_rule_fails_every_other_use(words):
    assert name_use_errors(f'<p>{words}</p>')


def test_the_name_rule_reads_titles_descriptions_and_alt_text_but_allows_external_links():
    assert name_use_errors('<title>LEGO sets</title>')
    assert name_use_errors('<meta name="description" content="Your Lego collection">')
    assert name_use_errors('<img src="a.png" alt="A LEGO brick">')
    assert name_use_errors('<a href="../questions/lego-parts/">Parts</a>') == ['../questions/lego-parts/']
    assert name_use_errors('<a href="/brick-work/questions/LEGO-sets/">Sets</a>')
    assert name_use_errors('<a href="https://www.lego.com/en-gb/pick-and-build/pick-a-brick">Pick a Brick</a>') == []
    assert name_use_errors('<script>const lego = 1</script>') == []


def test_a_question_page_rendered_by_the_site_passes_the_name_rule_and_carries_the_disclaimer():
    from scripts.build_site import page
    title = 'Which parts is my used LEGO® set missing?'
    text = page(title, '<h1>Which parts is my used LEGO® set missing?</h1><p>Check each part against the LEGO® parts list.</p>', 2,
                current=None, path='questions/missing-parts-used-set/', description='How to check a used LEGO® set for missing parts.')
    assert name_use_errors(text) == []
    assert DISCLAIMER in text.split('<footer', 1)[1]


def test_question_pages_name_the_brand_correctly_and_carry_the_disclaimer(site):
    from scripts.build_site import site_urls
    pages = sorted(site.glob('questions/*/index.html'))
    assert [file.parent.name for file in pages] == sorted(QUESTION_SLUGS)
    llms = (site / 'llms.txt').read_text()
    for file in pages:
        slug = file.parent.name
        text = file.read_text()
        assert name_use_errors(text) == [], slug
        assert not NAME_ANY.search(slug), slug
        assert DISCLAIMER in text.split('<footer', 1)[1], slug
        title = html.unescape(re.search(r'<title>(.+?)</title>', text)[1])
        h1 = html.unescape(re.sub(r'<[^>]+>', '', re.search(r'<h1[^>]*>(.+?)</h1>', text, re.S)[1])).strip()
        assert title.endswith(TITLE_SUFFIX) and len(title) - len(TITLE_SUFFIX) <= 47 and title.removesuffix(TITLE_SUFFIX) == h1, slug
        assert f'questions/{slug}/' in site_urls(site) and f'questions/{slug}/)' in llms, slug
        # The last step is the demo or, where the demo cannot show the feature, the docs; never the install (#544).
        last = re.findall(r'<a class="btn primary" href="([^"]+)"', text)[-1]
        assert re.match(r'(\.\./)+(demo|docs)/', last), (slug, last)
    # The footer every site page shares passes the rule too, so the disclaimer's own wording is allowed where it stands.
    footer = (site / 'about/index.html').read_text().split('<footer', 1)[1]
    assert name_use_errors(footer) == []


def test_workflow_pages_name_the_brand_only_in_title_og_and_h1(site):
    """#815: the eleven detail pages use the brand only in the title, the two social titles and the first h1; the shared footer is exempt."""
    pages = sorted(site.glob('workflows/*/index.html'))
    assert [file.parent.name for file in pages] == sorted([
        'sync', 'part-spotter', 'set-inspector', 'part-runner', 'matchmaker',
        'lot-sorter', 'build-scout', 'orders', 'storage', 'order-missing-parts', 'sell-this-copy'])
    for file in pages:
        slug = file.parent.name
        text = file.read_text()
        assert name_use_errors(text) == [], slug
        assert DISCLAIMER in text.split('<footer', 1)[1], slug
        before = text.split('<footer', 1)[0]
        title = html.unescape(re.search(r'<title>(.+?)</title>', before)[1])
        assert title.endswith(TITLE_SUFFIX), slug
        # Remove the four allowed spots before the footer; nothing else may name the brand.
        allowed = re.sub(r'<title[^>]*>.*?</title>', '', before, flags=re.S)
        allowed = re.sub(r'<meta\b[^>]*\b(?:og:title|twitter:title)\b[^>]*>', '', allowed)
        allowed = re.sub(r'<h1[^>]*>.*?</h1>', '', allowed, count=1, flags=re.S)
        assert 'LEGO' not in allowed, slug
        description = re.search(r'<meta name="description" content="([^"]+)"', before)[1]
        assert 'LEGO' not in description, slug


def test_workflow_pages_have_balanced_divs():
    """#815: each workflow page's source has one closer per div, so div.site wraps the Go further section too."""
    pages = sorted((ROOT / 'scripts/site/pages').glob('workflow-*.html'))
    assert len(pages) == 11
    for file in pages:
        text = file.read_text()
        assert text.count('<div') == text.count('</div>'), file.name


def test_workflow_pages_have_six_how_it_works_steps(site):
    """#815: each built workflow detail page's How it works section has one steps list of exactly six steps."""
    pages = sorted(site.glob('workflows/*/index.html'))
    assert len(pages) == 11
    for page in pages:
        body = page.read_text().split('<main', 1)[1].split('</main>', 1)[0]
        # Sections start at each <div class="sec">; slice the one whose heading reads "How it works",
        # so the hub, the "What you need" lists and the "Go further" rows never fall into the count.
        sections = re.split(r'<div class="sec', body)
        how = [section for section in sections
               if re.search(r'<h2[^>]*>\s*How it works\s*</h2>', section)]
        assert len(how) == 1, (page, len(how))
        section = how[0]
        lists = re.findall(r'<ol class="steps">', section)
        assert len(lists) == 1, (page, len(lists))
        steps = re.search(r'<ol class="steps">(.*?)</ol>', section, re.S)
        assert steps, page
        count = len(re.findall(r'<li\b', steps.group(1)))
        assert count == 6, (page, count)


def test_llms_and_coming_from_pages_link_the_workflows(site):
    """#815: llms.txt has one line per workflow, and the Rebrickable, Brickset and BrickLink coming-from pages each link once to Sync while its flag is off."""
    import scripts.build_site as build_site
    from scripts.build_site import origin, site_base

    slugs = ('sync', 'part-spotter', 'set-inspector', 'part-runner', 'matchmaker',
             'lot-sorter', 'build-scout', 'orders', 'storage', 'order-missing-parts', 'sell-this-copy')
    base = origin() + site_base()
    llms = (site / 'llms.txt').read_text()
    assert '<!--' not in llms
    assert build_site.SYNC_SHIPPED['brickowl'] is False   # the fixture builds with every flag off
    assert 'Brick Owl sync is also available' not in llms
    for slug in slugs:
        links = re.findall(r'\[[^\]\n]+\]\(' + re.escape(base + 'workflows/' + slug + '/') + r'\)', llms)
        assert len(links) == 1, slug
    # build_pages fills {up} with '../' * depth: two levels up on coming-from/rebrickable/, one on the hub.
    sync_link = re.compile(r'href="(?:\.\./)*workflows/sync/"')
    for path in ('coming-from/rebrickable/', 'coming-from/'):
        text = (site / path / 'index.html').read_text()
        assert len(sync_link.findall(text)) == 1, path
    bricklink = (site / 'coming-from/bricklink/' / 'index.html').read_text()
    assert len(sync_link.findall(bricklink)) == 1
    assert 'BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files. The <a href="../../workflows/sync/">Sync workflow</a> shows what each site moves.' in bricklink
    # Only the BrickLink sentence is gated: the Sync workflow link is in both branches.
    source = (ROOT / 'scripts/site/pages/coming-from-bricklink.html').read_text()
    with pytest.MonkeyPatch.context() as env:
        env.setattr(build_site, 'SYNC_SHIPPED', {**build_site.SYNC_SHIPPED, 'bricklink_sync_page': True})
        assert 'On the BrickLink page of the' in build_site.apply_gates(source)
    off = build_site.apply_gates(source)
    assert 'workflows/sync/' in off
    assert 'BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files. The <a href="{up}workflows/sync/">Sync workflow</a> shows what each site moves.' in off


def test_bricklink_coming_from_link_always_and_sync_drawer_stays(site, tmp_path, monkeypatch):
    """#815: the BrickLink coming-from page keeps its Sync workflow link with the flag off, and the Sync page keeps the BrickLink drawer and its no-API wording."""
    import scripts.build_site as build_site

    assert build_site.SYNC_SHIPPED['bricklink_sync_page'] is False   # the fixture builds with every flag off
    sync_link = re.compile(r'href="(?:\.\./)*workflows/sync/"')
    coming = (site / 'coming-from/bricklink/' / 'index.html').read_text()
    assert len(sync_link.findall(coming)) == 1
    assert 'BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files. The <a href="../../workflows/sync/">Sync workflow</a> shows what each site moves.' in coming

    sync = (site / 'workflows/sync/' / 'index.html').read_text()
    assert sync.count('id="bricklink"') == 1
    assert 'BrickLink has no API for them' in sync
    assert 'Placed orders into Orders, price guide figures, and wanted-list and inventory files you upload.</p>' in sync
    assert 'Wanted lists, as a file you upload on BrickLink.</p>' in sync

    # The link stays with the flag on too: only the sentence changes.
    original = dict(build_site.SYNC_SHIPPED)
    monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**original, 'bricklink_sync_page': True})
    out = tmp_path / 'flag-on'
    build_site.build_pages(out)
    on = (out / 'coming-from/bricklink/' / 'index.html').read_text()
    assert len(sync_link.findall(on)) == 1
    assert 'BrickLink has no API for a collection or wanted lists. On the BrickLink page of the <a href="../../workflows/sync/">Sync workflow</a> you pick the orders to bring in, with one Undo for the run.' in on


def test_the_use_cases_heading_and_description_count_the_cards_alike():
    """The number of moments is said twice (the h1 and the page description); both follow the cards (marketing, #526)."""
    from scripts import build_site
    source = (ROOT / 'scripts' / 'site' / 'use-cases.md').read_text()
    words = ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve')
    count = len(re.findall(r'<h3 class="layout-39">', source))
    heading = re.search(r'<h1[^>]*>(\w+) moments', source).group(1).lower()
    assert heading == words[count] and build_site.MD_DESCRIPTIONS['use-cases'].lower().startswith(f'{words[count]} moments')


def test_the_questions_hub_lists_every_page_passes_the_lego_rule_and_the_structured_data_matches(site):
    """Review of #679 and the SEO review (23.11.): the hub is checked like the pages it lists; breadcrumbs are links; BreadcrumbList, ItemList and HowTo parse."""
    import json
    hub = (site / 'questions/index.html').read_text()
    assert name_use_errors(hub) == []
    assert DISCLAIMER in hub.split('<footer', 1)[1]
    assert [href for href in re.findall(r'<a href="\.\./questions/([^"]+)/"><span><b>', hub)] == list(QUESTION_SLUGS)
    ld = lambda text: [json.loads(block) for block in re.findall(r'<script type="application/ld\+json">(.+?)</script>', text)]
    assert [item['@type'] for item in ld(hub)] == ['BreadcrumbList', 'ItemList']
    assert [e['url'].rsplit('/', 2)[-2] for e in ld(hub)[1]['itemListElement']] == list(QUESTION_SLUGS)
    assert '<a href="../">Home</a> / Questions' in hub
    for slug in QUESTION_SLUGS:
        text = (site / f'questions/{slug}/index.html').read_text()
        types = [item['@type'] for item in ld(text)]
        assert types[0] == 'BreadcrumbList' and 'HowTo' in types, slug
        assert '<a href="../../">Home</a> / <a href="../../questions/">Questions</a>' in text, slug
        assert len(ld(text)[types.index('HowTo')]['step']) >= 2, slug
        assert name_use_errors(text) == [], slug


def test_coming_from_pages_carry_breadcrumb_data_and_the_old_collection_links_point_at_the_hub(site):
    """#724: the hub and every coming-from page carry BreadcrumbList data that matches the visible breadcrumb; the home page and install/ link to the hub; llms.txt names the Brickie page."""
    import json
    from scripts.build_site import origin, site_base
    root = origin() + site_base()
    for path in ('coming-from/', 'coming-from/rebrickable/', 'coming-from/bricklink/', 'coming-from/bricktracker/', 'coming-from/brickie/', 'coming-from/other/'):
        text = (site / path / 'index.html').read_text()
        blocks = [json.loads(block) for block in re.findall(r'<script type="application/ld\+json">(.+?)</script>', text)]
        crumbs = [block for block in blocks if block['@type'] == 'BreadcrumbList']
        assert len(crumbs) == 1 and [block['@type'] for block in blocks] == ['BreadcrumbList'], path
        items = crumbs[0]['itemListElement']
        label = text.split('<span class="label">')[1].split('</span>')[0]
        assert items[-1]['name'] == re.sub(r'<[^>]+>', '', label).split(' / ')[-1], path
        assert items[0] == {'@type': 'ListItem', 'position': 1, 'name': 'Home', 'item': root}, path
        if path == 'coming-from/':
            assert [item['name'] for item in items] == ['Home', 'Coming from another tool'] and items[-1]['item'] == root + path
        else:
            assert len(items) == 3 and items[1]['item'] == root + 'coming-from/' and items[2]['item'] == root + path, path
    for page in ('features/index.html', 'install/index.html'):
        assert 'coming-from/">Moving an old collection over?</a>' in (site / page).read_text(), page
    assert 'href="coming-from/">Coming from another app</a>' in (site / 'index.html').read_text()
    assert 'coming-from/brickie/' in (site / 'llms.txt').read_text()


def test_install_options_footer_marks_and_no_unapproved_names(site):
    """#727: /install/ and the features page install section name Unraid, Synology Container Manager and Portainer (text only); the Unraid card says a user installed it on a real server, the other two that they are untested on a real device (#529);
    every built page carries both trademark lines; no unapproved platform name appears on a built site page."""
    page = (site / 'install/index.html').read_text()
    features = (site / 'features/index.html').read_text()
    for text in (page, features):
        for name in ('Unraid', 'Synology Container Manager', 'Portainer'):
            assert f'class="optname">{name}</h' in text, name
        assert text.count('Not yet tested on a real device.') == 2
        assert text.count('Installed by a user on a real Unraid server.') == 1
        assert 'Pick your system and follow its guide.' in text
    assert 'On your NAS or home server' in page and 'Docker Desktop on Windows or Mac' in page and 'After you install' in page
    assert '<h2>Docker Compose</h2>' in page and '<h3>Docker Compose</h3>' in features
    mark, owners = 'Unraid® is a trademark of Lime Technology, Inc. Not affiliated.', 'Docker, Synology and Portainer are trademarks of their respective owners.'
    files = sorted(f for f in site.rglob('index.html') if 'demo' not in f.relative_to(site).parts and 'docs' not in f.relative_to(site).parts)   # demo and docs pages are the app's and mkdocs' own
    assert len(files) > 10
    for file in files:
        footer = file.read_text().split('<footer', 1)[1]
        assert mark in footer and owners in footer, file
    for file in files:
        assert not re.search(r'Umbrel|CasaOS|PikaPods', file.read_text()), file
