"""The page "The life of a set" (scripts/story_site.py): on its real data, and on a small invented story for the rules the real one does not show."""
import copy
import json
import re
import subprocess
from html import escape, unescape
from types import SimpleNamespace

import pytest
from PIL import Image

from scripts import build_site, site_nav, story_site
from tests import rendered
from tests.test_site_pages import site  # noqa: F401 (the fixture that builds the whole site)

SOURCE = build_site.SITE / 'life-of-a-set'
EM_DASH = chr(0x2014)
VIDEO_ID = 'abc-DEF_123'
FIRST_SIX = {1: ('Y8oVRBWCPdk', '0:45'), 2: ('jnVMQ3zo6Zg', '0:56'), 3: ('Mil8QZQ9JZI', '0:47'), 4: ('hx-o5cA4q2o', '0:48'),
             5: ('OaLmPAiEXgk', '0:47'), 6: ('josu50qHdhY', '0:52')}
TRADEMARK = 'Part and set images: Rebrickable.</p>'
MISSING = object()   # in the changes to a video: the field is not there at all, while None is a null in the JSON


@pytest.fixture(scope='module')
def data():
    return story_site.load(SOURCE)


@pytest.fixture(scope='module')
def six(data):
    """The real story with only the videos 1 to 6 ready, so the tests of its rows hold when more videos come."""
    made = copy.deepcopy(data)
    for video in made['videos']:
        if video['number'] > 6:
            for field in story_site.READY_FIELDS:
                video.pop(field, None)
    return made


@pytest.fixture(scope='module')
def text(data):
    return story_site.render(data)


def section(markup, name):
    return re.search(rf'<section id="{name}".*?</section>', markup, re.S)[0]


def chapter(name='one', **changes):
    return {'id': name, 'name': 'Step', 'picture': 'castle.webp', 'ground': '#FFFFFF', 'dark': False, 'text': 'Text.', 'caption': 'Caption',
            'workflows': [], **changes}


def video(number=1, order=1, ready=False, **changes):
    entry = {'number': number, 'title': f'Question {number}?', 'line': f'Line {number}', 'docs': f'how-to/page-{number}/',
             'link': f'Read how to {number}' if order == 1 else '', 'chapter': 'one', 'order': order}
    if ready:
        entry.update(youtube=VIDEO_ID, length='1:02', thumbnail='thumb.webp')
    return {**entry, **changes}


@pytest.fixture
def story(tmp_path):
    """load(videos, chapters): an invented story, written to a folder with the pictures it names and read again."""
    folder = tmp_path / 'story'
    folder.mkdir()
    for name in ('castle.webp', 'thumb.webp'):
        Image.new('RGB', (32, 18), 'red').save(folder / name)

    def load(videos, chapters=None):
        (folder / 'story.json').write_text(json.dumps({'chapters': chapters or [chapter()], 'videos': videos}))
        return story_site.load(folder)
    load.folder = folder
    return load


# ---------------------------------------------------------------- the real data

def test_every_video_once_and_whole(data):
    assert sorted(entry['number'] for entry in data['videos']) == list(range(1, 31))
    for entry in data['videos']:
        given = [field for field in story_site.READY_FIELDS if field in entry]
        assert given in ([], list(story_site.READY_FIELDS))
        if given:
            assert re.fullmatch(r'[A-Za-z0-9_-]{11}', entry['youtube'])
            assert re.fullmatch(r'\d+:[0-5]\d', entry['length'])
            assert (SOURCE / entry['thumbnail']).is_file()


def test_the_first_six_videos_are_ready(data):
    found = {entry['number']: (entry['youtube'], entry['length']) for entry in data['videos'] if entry['number'] <= 6}
    assert found == FIRST_SIX


def test_every_linked_page_exists(data):
    for entry in data['videos']:
        assert (build_site.ROOT / 'docs' / (entry['docs'].rstrip('/') + '.md')).is_file(), entry['docs']
    for entry in data['chapters']:
        for workflow in entry['workflows']:
            assert build_site.page_source(f'workflows/{workflow["page"]}/'), workflow['page']


def test_no_file_in_the_folder_is_unused(data):
    used = {*story_site.files(data), *(entry['thumbnail'] for entry in data['videos'] if 'thumbnail' in entry)}
    present = {file.name for file in SOURCE.iterdir() if file.suffix in ('.webp', '.jpg', '.png', '.css', '.js')}
    assert present == used


# ---------------------------------------------------------------- chapters, players and rows

def test_the_chapters_of_the_page(data, text):
    assert re.findall(r'<section id="([^"]+)" data-chapter="\1"', text) == ['top', *(entry['id'] for entry in data['chapters'])]
    assert [unescape(found) for found in re.findall(r'<h2>(.*?)</h2>', text)] == [entry['videos'][0]['title'] for entry in data['chapters']]
    for entry in data['chapters']:
        part, first = section(text, entry['id']), entry['videos'][0]
        assert (' data-dark ' in part) == entry['dark']
        assert f'<li><a href="../docs/{first["docs"]}">{escape(first["link"])}</a></li><li><a href="../demo/">Try it in the demo</a></li>' in part
        assert ('Install Brick Work' in part) == (entry['id'] == 'setup')


def test_a_player_only_with_a_ready_video(data, text):
    for entry in data['chapters']:
        part = section(text, entry['id'])
        wanted = int(any('youtube' in one for one in entry['videos']))
        assert part.count('class="ls-player"') == part.count('The video plays here.') == wanted
        rows = story_site.row_videos(entry)
        assert part.count('class="ls-go"') == sum('youtube' in one for one in rows)
        asks = re.search(r'<ul class="ls-asks">(.*?)</ul>', part, re.S)
        assert (asks[1].count('<li') if asks else 0) == len(rows)


def test_buy_has_a_player_and_two_links_to_the_docs(six):
    part = section(story_site.body(six, '../'), 'buy')
    assert re.findall(r'data-story-yt="([^"]+)"', part) == [FIRST_SIX[1][0]]
    assert 'aria-label="Watch the video: Too many sets to keep track of?, 0:45"' in part
    assert '<img src="v01.webp" alt="" width="960" height="540" loading="lazy" decoding="async">' in part
    assert '<b>Watch the video</b><span class="ls-len">0:45</span>' in part
    rows = part[part.index('<ul class="ls-asks">'):]
    assert re.findall(r'<li><a href="([^"]+)"><b>', rows) == ['../docs/how-to/find-the-sets-in-a-bulk-lot/', '../docs/tutorials/identify-a-loose-piece/']
    assert 'ls-play' not in rows


def test_order_has_a_row_with_a_play_button(six):
    part = section(story_site.body(six, '../'), 'order')
    rows = part[part.index('<ul class="ls-asks">'):]
    assert f'<a class="ls-go" href="https://www.youtube.com/watch?v={FIRST_SIX[4][0]}" data-story-yt="{FIRST_SIX[4][0]}" ' in rows
    assert '<span>Receive a parts order, 0:48</span>' in rows
    assert '<a class="ls-read" href="../docs/how-to/receive-an-order/" aria-label="Read: Receive a parts order">Read</a>' in rows
    assert rows.count('<li') == 1


def test_a_chapter_without_a_ready_video(story):
    text = story_site.body(story([video(), video(2, 2)]), '../')
    for part in ('ls-player', 'ls-play', 'The video plays here', 'youtube', 'YouTube'):
        assert part not in text
    assert '<h2>Question 1?</h2>' in text
    assert '<li><a href="../docs/how-to/page-2/"><b>Question 2?</b><span>Line 2</span></a></li>' in text


def test_a_chapter_with_one_video_has_no_rows(story):
    assert 'ls-asks' not in story_site.body(story([video(ready=True)]), '../')


def test_a_later_ready_video_stands_in_the_player_and_is_not_repeated(story):
    text = story_site.body(story([video(3, 3), video(2, 2, ready=True), video()]), '../')
    assert text.count('data-story-yt=') == text.count('class="ls-player"') == 1
    assert 'aria-label="Watch the video: Question 2?, 1:02"' in text
    assert '<h2>Question 1?</h2>' in text and '<a href="../docs/how-to/page-1/">Read how to 1</a>' in text
    rows = text[text.index('<ul class="ls-asks">'):]
    assert 'Question 3?' in rows and 'Question 2?' not in rows and 'Question 1?' not in rows


@pytest.mark.parametrize('shipped, line', [(True, 'Sync with Rebrickable, Brickset and Brick Owl'), (False, 'Sync with Rebrickable and Brickset')])
def test_the_sync_line_follows_the_brick_owl_flag(data, monkeypatch, shipped, line):
    monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**build_site.SYNC_SHIPPED, 'brickowl': shipped})   # after the load: the flag counts at render time
    text = story_site.body(data, '../')
    assert f'<b>Typing everything in twice?</b><span>{line}' in text
    assert text.count('Sync with Rebrickable') == text.count(line)
    assert ('Brick Owl' in text) == shipped


@pytest.mark.parametrize('shipped, line', [(True, 'Line 2'), (False, 'Other &lt;line&gt;')])
def test_a_ready_video_with_a_gate_shows_one_line_in_both_places(story, monkeypatch, shipped, line):
    entries = story([video(), video(2, 2, ready=True), video(3, 3, ready=True, line='Line 2', gate='brickowl', line_off='Other <line>')])
    monkeypatch.setattr(build_site, 'SYNC_SHIPPED', {**build_site.SYNC_SHIPPED, 'brickowl': shipped})
    text = story_site.body(entries, '../')
    assert f'<span>{line}, 1:02</span>' in text and f'aria-label="Read: {line}"' in text
    assert ('Other' in text) != shipped


def test_the_body_loads_nothing_from_elsewhere(data):
    text = story_site.body(data, '../')
    for banned in ('<iframe', '<script', 'youtube-nocookie', 'src="http', 'data-yt=', 'facade', 'brick-work.app', 'preconnect', EM_DASH):
        assert banned not in text
    assert 'coming soon' not in text.lower()
    assert 'youtube.com' not in re.sub(r'href="https://www\.youtube\.com/watch\?v=[\w-]{11}"', '', text)
    assert all(name.startswith('ls-') for names in re.findall(r'class="([^"]+)"', text) for name in names.split())


def test_texts_are_escaped(story):
    raw = 'A<b "q"'
    entries = [video(title=raw, line=raw, link=raw, ready=True), video(2, 2, ready=True, title=raw, line=raw), video(3, 3, title=raw, line=raw)]
    text = story_site.body(story(entries, [chapter(name='one', text=raw, caption=raw, workflows=[{'name': raw, 'page': 'sync'}]) | {'name': raw}]), '../')
    assert raw not in text
    assert escape(raw) in text


# ---------------------------------------------------------------- wrong data

@pytest.mark.parametrize('changes, message', [
    ({'length': MISSING}, 'belong together, missing length'),
    ({'youtube': MISSING}, 'belong together, missing youtube'),
    ({'thumbnail': MISSING}, 'belong together, missing thumbnail'),
    ({'length': None}, 'length None must be like'),
    ({'youtube': None}, 'youtube None must be the 11 characters'),
    ({'thumbnail': None}, 'video 7: thumbnail '),
    ({'thumbnail': 'gone.webp'}, 'thumbnail gone.webp is missing'),
    ({'thumbnail': '../thumb.webp'}, 'thumbnail .* plain file name'),
    ({'thumbnail': 'thumb.png'}, r'thumbnail .* must end in \.webp'),
    ({'youtube': 'short'}, 'youtube .* must be the 11 characters'),
    ({'youtube': 'abc-DEF_12!'}, 'youtube .* must be the 11 characters'),
    ({'youtube': ''}, 'youtube .* must be the 11 characters'),
    ({'length': '62'}, 'length .* must be like'),
    ({'length': '0:75'}, 'length .* must be like'),
    ({'title': ' '}, 'title must be a non-empty string'),
    ({'line': 3}, 'line must be a non-empty string'),
    ({'docs': '/how-to/page/'}, 'docs .* must be a folder path'),
    ({'docs': 'how-to/page'}, 'docs .* must be a folder path'),
    ({'docs': '../page/'}, 'docs .* must be a folder path'),
    ({'docs': 'https://example.com/'}, 'docs .* must be a folder path'),
    ({'chapter': 'nowhere'}, "unknown chapter 'nowhere'"),
    ({'order': 0}, 'order must be a positive'),
    ({'soon': True}, 'unknown field soon'),
    ({'gate': 'brickowl'}, 'belong together, missing line_off'),
    ({'line_off': 'Other line'}, 'belong together, missing gate'),
    ({'gate': 'nowhere', 'line_off': 'Other line'}, "unknown gate 'nowhere'"),
    ({'gate': ['brickowl'], 'line_off': 'Other line'}, 'unknown gate'),
    ({'gate': 'brickowl', 'line_off': ' '}, 'line_off must be a non-empty string'),
])
def test_a_wrong_video_is_an_error_that_names_it(story, changes, message):
    entry = {key: value for key, value in video(7, ready=True, **changes).items() if value is not MISSING}
    with pytest.raises(ValueError, match=message) as error:
        story([entry])
    assert 'story.json, video 7' in str(error.value)


@pytest.mark.parametrize('changes, message', [
    ({'id': 'top'}, 'is reserved'),
    ({'id': 'One Two'}, 'id .* must be lowercase'),
    ({'picture': 'gone.webp'}, 'picture gone.webp is missing'),
    ({'ground': 'pink'}, 'ground .* must be a colour'),
    ({'dark': 'yes'}, 'dark must be true or false'),
    ({'text': ''}, 'text must be a non-empty string'),
    ({'workflows': 'sync'}, 'workflows must be a list'),
    ({'workflows': [{'name': 'Sync', 'page': '../sync'}]}, 'page .* must be the name of a folder'),
    ({'title': 'x'}, 'unknown field title'),
])
def test_a_wrong_chapter_is_an_error_that_names_it(story, changes, message):
    with pytest.raises(ValueError, match=message) as error:
        story([video()], [chapter() | changes])
    assert 'story.json, chapter ' in str(error.value)


@pytest.mark.parametrize('videos, chapters, message', [
    ([video(), video(1, 2)], [chapter()], 'duplicate video number 1'),
    ([video(), video(2, 1)], [chapter()], "chapter 'one': duplicate order 1"),
    ([video()], [chapter(), chapter()], "duplicate chapter 'one'"),
    ([video()], [chapter(), chapter('two')], "chapter 'two': has no video"),
    ([video(4, 2)], [chapter()], "chapter 'one': its first video, number 4, needs link words"),
    (['x'], [chapter()], 'entry 1 of videos: must be an object'),
])
def test_a_wrong_story_is_an_error(story, videos, chapters, message):
    with pytest.raises(ValueError, match=message) as error:
        story(videos, chapters)
    assert 'story.json' in str(error.value)


@pytest.mark.parametrize('raw, message', [('{', 'not valid JSON'), ('[]', 'must be an object'), ('{"chapters": []}', 'missing field videos'),
                                          ('{"chapters": [], "videos": []}', 'chapters must be a non-empty list')])
def test_a_wrong_file_is_an_error(story, raw, message):
    (story.folder / 'story.json').write_text(raw)
    with pytest.raises(ValueError, match=message) as error:
        story_site.load(story.folder)
    assert 'story.json' in str(error.value)


def test_a_missing_file_is_an_error(tmp_path):
    with pytest.raises(ValueError, match='story.json: the file is missing'):
        story_site.load(tmp_path)


# ---------------------------------------------------------------- the page around it

def test_the_head(text):
    share = f'{build_site.origin()}{build_site.site_base()}life-of-a-set/share.jpg'
    assert '<title>The life of a set: check, repair, build and store used sets · Brick Work</title>' in text
    assert ('<meta name="description" content="Follow a used castle from the carton to the shelf: add it, check its parts, order what is missing, '
            'build it in 3D, store it and know its value. With short videos.">') in text
    assert f'<meta property="og:image" content="{share}">' in text
    assert len(re.findall(r'<h1\b', text)) == 1 and '<h1>The life of a set</h1>' in text
    head = text[:text.index('</head>')]
    assert 'youtube' not in head.lower() and 'preconnect' not in head
    assert head.index('marketing.css') < head.index('href="story.css"') < head.index(story_site.MOVING) < head.index('<script src="story.js" defer></script>')


def test_the_first_field_has_a_canvas_and_a_real_picture(text):
    figure = re.search(r'<figure class="ls-own ls-hero">.*?</figure>', text, re.S)[0]
    assert figure.count('<canvas') == figure.count('<img') == 1
    assert ('<img src="s00.webp" width="1152" height="880" alt="Black Monarch&#x27;s Castle, finished" loading="lazy" decoding="async">') in figure
    assert '<noscript' not in section(text, 'top')


def test_the_page_is_always_light(text):
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in text
    assert re.findall(r'<meta name="theme-color"[^>]*>', text) == ['<meta name="theme-color" content="#FFC629">']
    assert 'data-theme-toggle' not in text
    assert '<header class="hm-top">' in text and '../assets/logo-ink.svg' in text and 'lockup-horizontal' not in text
    assert f'content="{build_site.THEME_LIGHT}">' in build_site.page('T', '', 1, current=None, light=True)


def test_the_navigation_has_how_it_works_in_place_of_workflows():
    entries = build_site.NAV_BASE
    at = entries.index(('How it works', 'life-of-a-set/'))
    assert (entries[at - 1][0], entries[at + 1][0]) == ('AI Build-Off', 'Docs')
    assert 'Workflows' not in dict(entries) and 'workflows/' not in dict(entries).values()
    assert site_nav.MENU.count(('How it works', 'life-of-a-set/')) == 1
    assert 'Workflows' not in dict(site_nav.MENU) and 'workflows/' not in dict(site_nav.MENU).values()


def test_the_page_is_the_current_one_in_the_nav_and_the_menu(text):
    link = '<a href="../life-of-a-set/" aria-current="page">How it works</a>'
    nav = re.search(r'<nav aria-label="Main">.*?</nav>', text, re.S)[0]
    menu = re.search(r'<nav aria-label="Menu">.*?</nav>', text, re.S)[0]
    for part in (nav, menu):
        assert part.count(link) == part.count('aria-current') == 1


def test_workflows_stays_in_the_footer_and_has_no_mark_in_the_navigation():
    text = build_site.page('T', '<p>B</p>', 1, current='Workflows')   # as the header of pages/workflows.html says
    header, footer = text[:text.index('</header>')], text[text.index('<footer'):]
    assert '<li><a href="../workflows/">Workflows</a></li>' in footer
    assert 'Workflows' not in header and 'aria-current' not in header
    assert header.count('<a href="../life-of-a-set/">How it works</a>') == 2


def test_the_bar_of_the_docs_and_the_demo_links_the_page():
    bar = site_nav.bar('/brick-work/')
    assert bar.count('<a href="/brick-work/life-of-a-set/">How it works</a>') == 2   # the bar and the phone menu
    assert 'workflows/' not in bar


def test_the_credit_stands_once_in_the_footer(text):
    assert text.count('life-credit') == 1
    footer = text[text.index('<footer'):text.index('</footer>')]
    assert footer.index(TRADEMARK) < footer.index('life-credit') < footer.index('Unraid®')
    line = re.search(r'<p class="small muted fine life-credit">.*?</p>', footer)[0]
    for part in ('Stefan Frenz, LDraw Official Model Repository', 'CC BY 2.0', 'converted and rendered for Brick Work', 'LDraw.org Parts Library', 'CC BY 4.0'):
        assert part in line
    assert re.findall(r'href="([^"]+)"', line) == ['https://library.ldraw.org/omr/set/6085-1', 'https://creativecommons.org/licenses/by/2.0/',
                                                   'https://creativecommons.org/licenses/by/4.0/']


def test_other_pages_are_as_before():
    text = build_site.page('T', '<p>B</p>', 1, current=None)
    assert TRADEMARK + '\n<p class="small muted fine">Unraid® is' in text
    assert 'life-credit' not in text and '<p></p>' not in text
    assert '<html lang="en">' in text
    assert text.count('<meta name="theme-color"') == 2
    assert 'data-theme-toggle' in text and 'lockup-horizontal-dark.png' in text


def test_the_home_page_has_the_band_once_between_the_tour_and_sync():
    text = build_site.home_page()
    assert text.count('id="life"') == text.count('class="hm-life"') == text.count('<h2>The life of a set</h2>') == 1
    band = re.search(r'<section class="hm-life" id="life">.*?</section>', text, re.S)
    assert band and text.index('id="videos"') < band.start() < text.index('id="new"')
    assert 'Follow a used castle from the carton to the shelf, and see what Brick Work does at each step.' in band[0]
    assert re.findall(r'<a [^>]*>.*?</a>', band[0]) == ['<a class="hm-btn hm-main" href="life-of-a-set/">See how it works</a>']
    assert re.findall(r'<img [^>]*>', band[0]) == ['<img src="life-of-a-set/box.webp" width="1152" height="880" alt="The castle as a box of parts" '
                                                   'loading="lazy" decoding="async">']
    with Image.open(SOURCE / 'box.webp') as picture:
        assert picture.size == (1152, 880)


def test_the_home_page_has_the_credit_once_and_a_page_without_the_option_has_none():
    text = build_site.home_page()
    expected = story_site.CREDIT.removesuffix('</p>') + ' <a href="assets/parts/CREDITS.txt">Authors of the parts</a>.</p>'
    assert text.count('life-credit') == text.count(expected) == 1
    assert f'{TRADEMARK}\n{expected}\n<p class="small muted fine">Unraid® is' in text[text.index('<footer'):]
    assert 'life-credit' not in build_site.page('T', '<p>B</p>', 1, current=None)


def test_the_band_keeps_its_colours_in_both_themes():
    css = (build_site.SITE / 'marketing.css').read_text(encoding='utf-8')
    assert f'.life{{--tw-focus-color:#1A1E1E;background:{story_site.YELLOW};color:#1A1E1E}}' in css
    for name in ('h2', 'p'):
        assert re.search(rf'^#main \.life {name}\{{[^}}]*;color:#1A1E1E\}}$', css, re.M), name
    assert '#main .life .btn{background:#1A1E1E;color:#fff;box-shadow:none}' in css
    assert '.foot .life-credit a{text-decoration:underline;' in css


def test_the_build_writes_the_page_its_files_and_the_sitemap(data, tmp_path, monkeypatch):
    story_site.build(tmp_path, SOURCE)
    folder = tmp_path / 'life-of-a-set'
    assert {file.name for file in folder.iterdir()} == {'index.html', *story_site.files(data)}
    text = (folder / 'index.html').read_text(encoding='utf-8')
    for name in re.findall(r'(?:src|data-picture)="([^"/]+)"', text) + re.findall(r'href="(story\.css)"', text):
        assert (folder / name).is_file(), name
    calls = []

    def git(command, **kwargs):   # a shallow clone has no dates, so the test brings its own git
        calls.append(command)
        return SimpleNamespace(stdout='false\n' if 'rev-parse' in command else '2026-12-24\n')
    monkeypatch.setattr(build_site.subprocess, 'run', git)
    build_site.build_seo_files(tmp_path)
    address = f'{build_site.origin()}{build_site.site_base()}life-of-a-set/'
    assert f'<url><loc>{address}</loc><lastmod>2026-12-24</lastmod></url>' in (tmp_path / 'sitemap-pages.xml').read_text()
    assert any(str(SOURCE / 'story.json') in command and str(build_site.ROOT / 'scripts/story_site.py') in command for command in calls)


def test_the_words_elsewhere():
    address = f'{build_site.origin()}{build_site.site_base()}life-of-a-set/'
    assert f'- [The life of a set]({address}): one used castle from the carton to the shelf, in nine steps with short videos' in build_site.llms_txt()
    assert ('- **YouTube** loads only after you press play on the tour, on a video on the home page, on "Tutorial videos" or on "The life of a set", '
            'or on an AI Build-Off match; its own cookies and policy apply after that. The documentation only links to YouTube.'
            ) in (build_site.SITE / 'privacy.md').read_text()


# ---------------------------------------------------------------- the video bar on the docs pages

DOCS_PAGE = ('<!doctype html><html><head><title>Page</title></head><body><nav><h2>On this page</h2><a href="#first">First</a></nav>'
             '<article class="md-content__inner md-typeset"><h1>Page</h1><p>Lead.</p>\n<h2 id="first">First</h2><p>Text.</p><h2 id="second">Second</h2>'
             '</article></body></html>')
BAR = re.compile(r'<a class="bw-video".*?</a>', re.S)


def docs_page(out, number, text=DOCS_PAGE):
    """Write the invented docs page of video(number) and return its file."""
    file = out / f'docs/how-to/page-{number}/index.html'
    file.parent.mkdir(parents=True)
    file.write_text(text, encoding='utf-8')
    return file


def test_a_docs_page_gets_the_bar_of_its_ready_video_once(story, tmp_path):
    story([video(ready=True), video(2, 2)])
    ready, waiting = docs_page(tmp_path, 1), docs_page(tmp_path, 2)
    story_site.add_docs_bars(tmp_path, story.folder)
    text = ready.read_text(encoding='utf-8')
    bars = BAR.findall(text)
    assert len(bars) == 1
    assert f'<p>Lead.</p>\n{bars[0]}<h2 id="first">' in text
    assert text.count(story_site.DOCS_BAR_STYLE + '</head>') == text.count('<style data-bw-video-style>') == 1
    assert text.replace(bars[0], '').replace(story_site.DOCS_BAR_STYLE, '') == DOCS_PAGE   # nothing else changes
    assert f'href="https://www.youtube.com/watch?v={VIDEO_ID}"' in bars[0]
    assert '<b>Watch: Question 1?</b><small>1:02 · opens on YouTube</small>' in bars[0]
    for banned in ('<iframe', '<script', '<img', 'src='):
        assert banned not in bars[0]
    assert waiting.read_text(encoding='utf-8') == DOCS_PAGE
    story_site.add_docs_bars(tmp_path, story.folder)
    assert ready.read_text(encoding='utf-8') == text


def test_the_title_in_the_bar_is_escaped(story, tmp_path):
    raw = 'A<b "q"'
    story([video(ready=True, title=raw)])
    file = docs_page(tmp_path, 1)
    story_site.add_docs_bars(tmp_path, story.folder)
    text = file.read_text(encoding='utf-8')
    assert raw not in text and f'<b>Watch: {escape(raw)}</b>' in text


def test_a_ready_video_without_its_docs_page_is_an_error(story, tmp_path):
    story([video(7, ready=True)])
    with pytest.raises(ValueError, match='video 7: the docs page docs/how-to/page-7/index.html is missing'):
        story_site.add_docs_bars(tmp_path, story.folder)


@pytest.mark.parametrize('text, missing', [
    (DOCS_PAGE.replace('<h2 id=', '<h3 id='), 'section'),   # the heading of the table of contents is no section
    (DOCS_PAGE.replace('article', 'div'), 'section'),
    (DOCS_PAGE.replace('</head>', ''), '<head>'),
])
def test_a_docs_page_without_a_place_for_the_bar_is_an_error(story, tmp_path, text, missing):
    story([video(7, ready=True)])
    file = docs_page(tmp_path, 7, text)
    with pytest.raises(ValueError, match=f'video 7: the docs page docs/how-to/page-7/index.html has no {missing}'):
        story_site.add_docs_bars(tmp_path, story.folder)
    assert file.read_text(encoding='utf-8') == text


def test_two_ready_videos_for_one_docs_page_are_an_error(story, tmp_path):
    story([video(ready=True), video(2, 2, ready=True, docs='how-to/page-1/')])
    docs_page(tmp_path, 1)
    with pytest.raises(ValueError, match='video 2: docs/how-to/page-1/index.html already has the bar of video 1'):
        story_site.add_docs_bars(tmp_path, story.folder)


@pytest.mark.parametrize('docs, second_page, message', [
    ('how-to/page-2/', None, 'video 2: the docs page docs/how-to/page-2/index.html is missing'),
    ('how-to/page-2/', DOCS_PAGE.replace('<h2 id=', '<h3 id='), 'video 2: .* has no section'),
    ('how-to/page-1/', None, 'video 2: .* already has the bar of video 1'),
], ids=['missing page', 'no section', 'two videos for one page'])
def test_an_error_on_a_later_docs_page_leaves_every_page_as_it_was(story, tmp_path, docs, second_page, message):
    story([video(ready=True), video(2, 2, ready=True, docs=docs)])
    pages = [docs_page(tmp_path, 1)] + ([docs_page(tmp_path, 2, second_page)] if second_page else [])
    before = [file.read_bytes() for file in pages]
    with pytest.raises(ValueError, match=message):
        story_site.add_docs_bars(tmp_path, story.folder)
    assert [file.read_bytes() for file in pages] == before


def test_a_different_bar_in_the_docs_page_is_an_error(story, tmp_path):
    story([video(ready=True, title='Old title')])
    file = docs_page(tmp_path, 1)
    story_site.add_docs_bars(tmp_path, story.folder)
    before = file.read_bytes()
    story([video(ready=True)])
    with pytest.raises(ValueError, match='video 1: the docs page docs/how-to/page-1/index.html already has a video bar that is not the one'):
        story_site.add_docs_bars(tmp_path, story.folder)
    assert file.read_bytes() == before


def test_a_waiting_video_may_share_the_docs_page_of_a_ready_one(story, tmp_path):
    story([video(ready=True), video(2, 2, docs='how-to/page-1/')])
    file = docs_page(tmp_path, 1)
    story_site.add_docs_bars(tmp_path, story.folder)
    assert len(BAR.findall(file.read_text(encoding='utf-8'))) == 1


def test_the_style_of_the_bar():
    css = story_site.DOCS_BAR_STYLE
    screen, paper = css.split('@media print', 1)
    assert css.count('{') == css.count('}')
    for banned in ('http', 'url(', '@import', EM_DASH):
        assert banned not in css
    for part in ('color:#1A1E1E!important', 'text-decoration:none!important', 'min-height:44px'):
        assert part in screen
    assert 'opacity:1' in re.search(r'^a\.bw-video small\{([^}]*)\}', screen, re.M)[1].split(';')   # the docs' theme fades every <small>
    assert 'opacity' not in paper
    for part in ('break-inside:avoid', 'background:#fff', 'border:1px solid #1A1E1E'):
        assert part in paper


@pytest.mark.xdist_group('site-pages')   # the group of the tests that build the site
@pytest.mark.parametrize('site', ['default'], indirect=True)   # one build is enough: the bar does not depend on the site's address
def test_the_built_docs_have_the_bar_of_every_ready_video(data, site):  # noqa: F811
    ready = {f'docs/{entry["docs"]}index.html': entry for entry in data['videos'] if story_site.is_ready(entry)}
    assert len(ready) >= len(FIRST_SIX)
    texts = {file.relative_to(site).as_posix(): file.read_text(encoding='utf-8') for file in (site / 'docs').rglob('*.html')}
    assert {name for name, text in texts.items() if '<a class="bw-video"' in text} == set(ready)
    assert {name for name, text in texts.items() if 'data-bw-video-style' in text} == set(ready)
    for name, entry in ready.items():
        text, bar = texts[name], story_site.docs_bar(entry)
        assert text.count('<a class="bw-video"') == text.count('<style data-bw-video-style>') == 1, name
        article = text[text.index('<article'):text.index('</article>')]
        assert article.index(bar) + len(bar) == article.index('<h2'), name
        assert text.index('<style data-bw-video-style>') < text.index('</head>'), name
        assert 'Watch:' not in re.search(r'<meta name="description" content="([^"]*)"', text)[1], name


# ---------------------------------------------------------------- stylesheet and script

def test_the_script_asks_youtube_only_after_a_press():
    script = (SOURCE / 'story.js').read_text(encoding='utf-8')
    assert script.count('youtube-nocookie.com') == script.count('http') == 1
    start = script.index('function play(')
    assert start < script.index('youtube-nocookie.com') < script.index('\n  }\n', start)
    calls = [found.start() for found in re.finditer(r'(?<!function )\bplay\(', script)]
    assert len(calls) == 1 and calls[0] > script.index("document.addEventListener('click'")
    for banned in ('data-yt', 'facade', 'preconnect', EM_DASH):
        assert banned not in script
    assert f'const FRAMES = {story_site.FRAMES};' in script


# A DOM just large enough for story.js: elements with classes, data attributes and a place in a tree. `page` is the page that is open.
HARNESS = r'''
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { inline, story, name } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const FRAMES = Array.from({ length: 24 }, (_, n) => `s${String(n).padStart(2, '0')}.webp`);
const key = attribute => attribute.replace(/^data-/, '').replace(/-(\w)/g, (_, letter) => letter.toUpperCase());
let page;

class Element {
  constructor(tag, names = '', dataset = {}, children = []) {
    Object.assign(this, { tag, dataset, style: {}, children: [], parent: null, box: { top: 700, bottom: 728, height: 28 }, offsetHeight: 1440 });
    this.className = names;
    this.classList = {
      add: one => this.classes.add(one),
      remove: one => this.classes.delete(one),
      contains: one => this.classes.has(one),
      toggle: (one, on) => (on ? this.classes.add(one) : this.classes.delete(one)),
    };
    this.append(...children);
  }
  set className(names) { this.classes = new Set(names.split(' ').filter(Boolean)); }
  append(...nodes) { nodes.forEach(node => { node.parent = this; this.children.push(node); }); }
  remove() { this.parent.children = this.parent.children.filter(node => node !== this); this.parent = null; }
  replaceChildren(...nodes) { [...this.children].forEach(node => node.remove()); this.append(...nodes); }
  after(node) { node.parent = this.parent; this.parent.children.splice(this.parent.children.indexOf(this) + 1, 0, node); }
  cloneNode() { return new Element(this.tag, [...this.classes].join(' '), { ...this.dataset }, this.children.map(node => node.cloneNode())); }
  // Selectors of the form `tag`, `.class` and `[data-x]`, also one inside another.
  matches(selector) {
    const parts = selector.split(' ');
    const [, tag, one, data] = parts.pop().match(/^(\w*)(?:\.([\w-]+))?(?:\[([\w-]+)\])?$/);
    const own = (!tag || tag === this.tag) && (!one || this.classes.has(one)) && (!data || key(data) in this.dataset);
    return own && (!parts.length || Boolean(this.parent?.closest(parts.join(' '))));
  }
  closest(selector) { return this.matches(selector) ? this : this.parent?.closest(selector) ?? null; }
  querySelectorAll(selector) { return this.children.flatMap(node => [...(node.matches(selector) ? [node] : []), ...node.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
  hasAttribute(attribute) { return key(attribute) in this.dataset; }
  setAttribute() {}
  getBoundingClientRect() { return this.box; }
  getContext() { return { clearRect() {}, drawImage: shot => page.drawn.push(shot.src) }; }
  scrollIntoView(options) { page.scrolls.push(options.behavior); }
  focus() { page.focused = this; }
}

// Opens the page as a browser does: the inline script, then story.js, then DOMContentLoaded. `prepare` changes the page before the scripts run.
function open({ reduced = false, script = true, prepare = () => {} } = {}) {
  const link = (id, title, length) => new Element('a', '', { storyYt: id, storyTitle: title, storyLength: length }, [new Element('b')]);
  const large = link('AAAAAAAAAAA', 'First', '0:45');
  const row = link('BBBBBBBBBBB', 'Second', '0:48');
  const player = new Element('div', 'ls-player', {}, [large]);
  const top = new Element('section', '', { chapter: 'top' }, [new Element('figure', 'ls-own ls-hero', {}, [new Element('canvas')])]);
  const one = new Element('section', '', { chapter: 'one', picture: 'one.webp' }, [player, row]);
  top.box = { top: 0, bottom: 1440, height: 1440 };
  one.box = { top: 1440, bottom: 2400, height: 960 };
  const cast = new Element('div', 'ls-cast', {}, [new Element('canvas', '', { state: 'top' })]);
  const words = new Element('div', 'ls-words', {}, [new Element('span', '', { state: 'top' }), new Element('span', '', { state: 'one' })]);
  const main = new Element('main', '', {}, [new Element('div', 'ls-stage', {}, [cast, words]), top, one]);
  const root = new Element('html', '', {}, [main]);
  const listeners = { document: {}, window: {}, motion: {} };
  const listen = target => (type, handler) => { (listeners[target][type] ??= []).push(handler); };
  const motion = { matches: reduced, addEventListener: listen('motion') };
  page = { root, main, top, cast, large, row, player, listeners, motion, created: [], shots: [], drawn: [], scrolls: [], focused: null, error: null };
  prepare(page);
  const context = vm.createContext({
    document: {
      documentElement: root,
      getElementById: id => ({ main, top })[id],
      createElement: tag => { const made = new Element(tag); page.created.push(made); return made; },
      addEventListener: listen('document'),
    },
    matchMedia: query => (query.includes('reduced-motion') ? motion : { matches: true }),
    Image: class { constructor() { this.complete = false; this.naturalWidth = 0; page.shots.push(this); } },
    requestAnimationFrame: run => run(),
    addEventListener: listen('window'),
    innerHeight: 800,
    scrollY: 0,
  });
  vm.runInContext(inline, context);
  assert.ok(moving(), 'the class is there before story.js runs');
  try {
    if (script) vm.runInContext(story, context);
  } catch (error) {
    page.error = error;
  }
  listeners.document.DOMContentLoaded.forEach(handler => handler());
}

const moving = () => page.root.classList.contains('ls-moving');
const requests = () => page.shots.map(shot => shot.src);
const videos = () => page.created.filter(element => element.src?.includes('youtube-nocookie'));

function arrive() {
  page.shots.forEach(shot => Object.assign(shot, { complete: true, naturalWidth: 1152 }));
  page.shots.forEach(shot => shot.onload());
}

function setReduced(on) {
  page.motion.matches = on;
  page.listeners.motion.change.forEach(handler => handler({ matches: on }));
}

function press(link, keys = {}) {
  const event = { target: link.children[0], button: 0, prevented: 0, preventDefault() { this.prevented += 1; }, ...keys };
  page.listeners.document.click.forEach(handler => handler(event));
  return event;
}

function assertPlays(link, id, title, length) {
  assert.equal(press(link).prevented, 1);
  const frames = page.main.querySelectorAll('iframe');
  assert.equal(frames.length, 1);
  assert.equal(frames[0].closest('.ls-player'), page.player);
  assert.ok(frames[0].src.startsWith(`https://www.youtube-nocookie.com/embed/${id}?autoplay=1`), frames[0].src);
  assert.deepEqual(page.player.querySelector('.ls-now').children.map(node => node.textContent), [title, length]);
  assert.equal(page.focused, frames[0]);
}

const cases = {
  'start'() {
    open();
    assert.ifError(page.error);
    assert.ok(moving());
    assert.deepEqual(page.main.querySelectorAll('.ls-on').map(element => element.dataset.state), ['top', 'top', 'top']);  // canvas and both captions
    assert.deepEqual(requests().sort(), FRAMES);
    arrive();
    assert.equal(page.drawn.at(-1), 's23.webp');
  },
  'story.js never runs'() {
    open({ script: false });
    assert.ok(!moving());
  },
  'story.js throws'() {
    const failures = [
      ({ cast }) => cast.remove(),
      ({ top }) => { top.getBoundingClientRect = () => { throw new Error('the first update fails'); }; },
    ];
    for (const prepare of failures) {
      open({ prepare });
      assert.ok(page.error);
      assert.ok(!moving());
      assert.deepEqual([page.listeners.window, page.listeners.motion], [{}, {}]);
      assertPlays(page.large, 'AAAAAAAAAAA', 'First', '0:45');
    }
  },
  'a press plays the video'() {
    open();
    assert.equal(videos().length, 0);
    assertPlays(page.large, 'AAAAAAAAAAA', 'First', '0:45');
    assertPlays(page.row, 'BBBBBBBBBBB', 'Second', '0:48');
    open();
    assertPlays(page.row, 'BBBBBBBBBBB', 'Second', '0:48');
    assert.equal(videos().length, 1);
  },
  'other clicks open the link'() {
    open();
    for (const keys of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
      for (const link of [page.large, page.row]) assert.equal(press(link, keys).prevented, 0, JSON.stringify(keys));
    }
    assert.equal(page.created.filter(element => element.tag === 'iframe').length, 0);
  },
  'reduced motion follows a change'() {
    open({ reduced: true });
    assert.ifError(page.error);
    arrive();
    assert.deepEqual(requests(), ['s00.webp']);
    assert.equal(page.drawn.at(-1), 's00.webp');
    setReduced(false);
    assert.deepEqual(requests().sort(), FRAMES);
    arrive();
    assert.equal(page.drawn.at(-1), 's23.webp');
    press(page.large);
    setReduced(true);
    assert.equal(page.drawn.at(-1), 's00.webp');
    press(page.row);
    assert.deepEqual(page.scrolls, ['smooth', 'auto']);
    setReduced(false);
    assert.deepEqual(requests().sort(), FRAMES);
  },
};
cases[name]();
'''


@pytest.mark.parametrize('name', ['start', 'story.js never runs', 'story.js throws', 'a press plays the video', 'other clicks open the link',
                                  'reduced motion follows a change'])
def test_the_script_in_node(name):
    """The real story.js and the real inline script of the head, run on the small DOM of HARNESS."""
    node = rendered.need_node()
    given = {'inline': re.fullmatch(r'<script>(.*)</script>', story_site.MOVING, re.S)[1], 'name': name,
             'story': (SOURCE / 'story.js').read_text(encoding='utf-8')}
    result = subprocess.run([node, '-e', HARNESS], input=json.dumps(given), capture_output=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr


def test_the_stylesheet(text):
    css = re.sub(r'/\*.*?\*/', '', (SOURCE / 'story.css').read_text(encoding='utf-8'), flags=re.S)
    for banned in ('!important', 'http', 'url(', '@import', '@font-face', EM_DASH):
        assert banned not in css
    assert css.count('{') == css.count('}')
    # Only `clip` on the page's fields: any other overflow on an ancestor would stop the sticky castle. The player is no ancestor of it.
    assert re.findall(r'overflow(?:-[xy])?: *(\w+)', css) == ['clip', 'hidden']
    script = (SOURCE / 'story.js').read_text(encoding='utf-8')
    for name in set(re.findall(r'\.(ls-[a-z]+)', css)):
        assert re.search(rf'\b{name}\b', text + script), f'{name} is not used'
