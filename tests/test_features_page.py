"""The /features/ page (scripts/site/pages/features.html): sets and parts in 3D, the tools, the sites, the agent guide and the install."""
import re
from pathlib import Path

from scripts import build_site

SENTENCE = 'Read all of https://brick-work.app/agent-guide.md (the full text, not a summary) and be my guide to Brick Work.'
ANCHORS = ('sync', 'in-3d', 'workbench', 'agent-guide', 'install')
H1 = '<h1>Turn your sets and parts in 3D.</h1>'


def render_features():
    """The page as build_pages makes it: the front matter gives the area and the extra stylesheet."""
    source = (build_site.SITE / 'pages' / 'features.html').read_text(encoding='utf-8')
    header, _, body = build_site.apply_gates(source).partition('\n---\n')
    meta = dict(line.split(': ', 1) for line in header.strip().splitlines())
    head = f'<link rel="stylesheet" href="../assets/{meta["css"]}">' if meta.get('css') else ''
    html = build_site.page(
        meta['title'],
        build_site.fill(body, '../', light=True),
        1,
        current=meta.get('current') or None,
        main='home',
        path=meta['path'],
        description=meta.get('description'),
        head=head,
        area=Path(meta['path']).parts[0],
    )
    return meta, html


def main_of(html):
    return html.split('<main id="main" class="home" data-area="features">', 1)[1].split('</main>', 1)[0]


def section(html, section_id):
    return re.search(rf'<section\b[^>]*\bid="{section_id}"[^>]*>(.*?)</section>', html, re.S)[1]


def test_head_and_single_h1():
    meta, html = render_features()
    assert meta['title'] == 'Everything Brick Work does'
    assert meta['path'] == 'features/'
    assert 'current' not in meta
    assert len(meta['description']) <= 155
    assert '<title>Everything Brick Work does · Brick Work</title>' in html
    assert len(re.findall(r'<h1\b', html)) == 1
    assert H1 in html
    assert 'fetchpriority' not in html
    assert build_site.page_source('features/') == build_site.SITE / 'pages' / 'features.html'


def test_the_stylesheet_of_the_front_matter_loads_after_the_shell():
    meta, html = render_features()
    assert meta['css'] == 'home.css' and (build_site.SITE / meta['css']).is_file()
    assert html.index('assets/shell.css') < html.index('assets/home.css') < html.index('assets/viewer3d.css')


def test_section_ids():
    _, html = render_features()
    for name in ANCHORS:
        assert len(re.findall(rf'\bid="{re.escape(name)}"', html)) == 1, name
    assert not re.search(r'\bid="new"', html)


def test_sections_and_headings():
    _, html = render_features()
    main = main_of(html)
    assert len(re.findall(r'<section\b', main)) == 6
    assert re.findall(r'<h2[^>]*>([^<]+)</h2>', main) == [
        'Sets in 3D', 'Parts in 3D', 'Help at the table', 'Sort, order, decide', 'Your collection comes with you.',
        'Let your AI agent show you around.', 'Running in about five minutes.']
    assert main.count('<div') == main.count('</div>') and main.count('<a ') == main.count('</a>')


def test_the_3d_components():
    _, html = render_features()
    first = section(html, 'in-3d')
    assert 'data-v3="model" data-n="6285-1"' in first and 'data-v3="part" data-n="3001"' in first
    assert first.count('class="v3-t"') == 7 + 14
    assert html.count('<script type="importmap">') == 1
    assert not re.search(r'\b(?:src|href)="[^"]*(?:\.glb|three/|\.module\.min\.js)', html)


def test_the_tool_cards():
    _, html = render_features()
    cards = re.findall(r'<a class="hm-tl(?: hm-ph)?" href="([^"]+)">.*?<b>([^<]+)</b>', main_of(html))
    assert cards == [
        ('../workflows/#check-set-parts', 'Set Inspector'), ('../workflows/part-runner/', 'Part Runner'),
        ('../workflows/#matcher', 'Matchmaker'), ('../docs/how-to/identify-a-minifigure/', 'Part Spotter'),
        ('../docs/tutorials/find-the-sets-in-a-bulk-lot/', 'Lot Sorter'), ('../docs/how-to/storage/', 'Storage'),
        ('../docs/how-to/receive-an-order/', 'Orders'), ('../docs/how-to/find-sets-to-build/', 'Build Scout')]


def test_the_sites_and_their_gate(monkeypatch):
    links = [('../workflows/sync/', 'Rebrickable'), ('../workflows/sync/', 'Brickset'), ('../workflows/sync/', 'Brick Owl'),
             ('../coming-from/bricklink/', 'BrickLink'), ('../coming-from/bricktracker/', 'BrickTracker'),
             ('../coming-from/', 'Moving an old collection over?')]
    for flag in (True, False):
        monkeypatch.setitem(build_site.SYNC_SHIPPED, 'brickowl', flag)
        _, html = render_features()
        found = re.findall(r'<a (?:class="hm-textlink" )?href="([^"]+)">([^<]+)</a>', section(html, 'sync'))
        assert found == [link for link in links if flag or link[1] != 'Brick Owl']
        assert ('Brick Owl' in html) is flag
        assert '<!--gate' not in html


def test_copy_the_prompt():
    _, html = render_features()
    agent = section(html, 'agent-guide')
    assert '<a class="hm-btn hm-main" href="../agent-guide.md" data-copy="agent-sentence">Copy the prompt</a>' in agent
    assert f'<p id="agent-sentence" hidden>{SENTENCE}</p>' in agent


def test_footer_links_features_after_install():
    text = build_site.page('T', '<p>B</p>', 1, current=None)
    footer = text[text.index('<footer'):text.index('</footer>')]
    install = '<li><a href="../install/">Install</a></li>'
    features = '<li><a href="../features/">Features</a></li>'
    assert install + features in footer


def test_no_back_of_the_box_builds():
    _, html = render_features()
    main = main_of(html)
    assert H1 in main
    for name in ANCHORS:
        assert f'id="{name}"' in main, name
    assert 'Back of the Box Builds' not in html
    assert 'LEGO' not in main


def test_neither_page_claims_every_set_or_part_in_3d():
    for html in (render_features()[1], build_site.home_page()):
        plain = re.sub(r'<[^>]+>', '', html).lower()
        assert 'every set in 3d' not in plain and 'every part in 3d' not in plain
