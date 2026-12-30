"""The videos of the site and the page "Tutorial videos" (scripts/videos_site.py): on the real data, and on small invented data for the rules."""
import json
import re
from html import escape
from types import SimpleNamespace

import pytest
from PIL import Image

from scripts import build_site, site_nav, story_site, videos_site

VIDEO_ID = 'abc-DEF_123'
MISSING = object()   # in the changes to a video: the field is not there at all


def chapter(name, title):
    return {'id': name, 'name': title, 'picture': 'castle.webp', 'ground': '#FFFFFF', 'dark': False, 'text': 'Text.', 'caption': 'Caption',
            'workflows': []}


def story_video(number, where, ready=False):
    entry = {'number': number, 'title': f'Story question {number}?', 'line': f'Line {number}', 'docs': f'how-to/page-{number}/',
             'link': f'Read how to {number}', 'chapter': where, 'order': 1}
    if ready:
        entry.update(youtube=VIDEO_ID, length='1:02', thumbnail=f's{number}.webp')
    return entry


def video(number=31, where='three', ready=True, **changes):
    entry = {'number': number, 'title': f'Other question {number}?', 'docs': f'how-to/page-{number}/#a-part', 'chapter': where}
    if ready:
        entry.update(youtube=VIDEO_ID, length='0:56', thumbnail=f'v{number}.webp')
    entry.update(changes)
    return {key: value for key, value in entry.items() if value is not MISSING}


@pytest.fixture
def made(tmp_path):
    """load(videos, home): invented data in two folders under tmp_path. Chapter two has no ready video."""
    folder, story = tmp_path / 'videos', tmp_path / 'story'
    folder.mkdir()
    story.mkdir()
    for file in (story / 'castle.webp', story / 's1.webp', folder / 'v31.webp', folder / 'v40.webp'):
        Image.new('RGB', (32, 18), 'red').save(file)
    (story / 'story.json').write_text(json.dumps({
        'chapters': [chapter('one', 'First step'), chapter('two', 'Second step'), chapter('three', 'Third step')],
        'videos': [story_video(1, 'one', ready=True), story_video(2, 'two'), story_video(3, 'three')]}))

    def load(videos=None, home=(31, 77, 1)):
        videos = [video(), video(77, 'one', ready=False)] if videos is None else videos
        (folder / 'videos.json').write_text(json.dumps({'home': list(home), 'videos': videos}))
        return videos_site.load(folder, story)
    load.folder, load.story, load.out = folder, story, tmp_path / 'out'
    return load


def docs_pages(out, anchor='a-part'):
    for path in ('how-to/page-1', 'how-to/page-31', 'how-to/page-77'):
        file = out / 'docs' / path / 'index.html'
        file.parent.mkdir(parents=True)
        file.write_text(f'<html><body><h2 id="{anchor}">Part</h2></body></html>', encoding='utf-8')


def main_of(text):
    return text[text.index('<main'):text.index('</main>')]


# ---------------------------------------------------------------- the real data

def test_the_real_data_loads_and_is_counted():
    data = videos_site.load()
    entries = [entry for path in (story_site.FOLDER / 'story.json', videos_site.FOLDER / 'videos.json')
               for entry in json.loads(path.read_text(encoding='utf-8'))['videos']]
    ready = [entry['number'] for entry in entries if 'youtube' in entry]
    assert sorted(entry['number'] for entry in data['videos']) == sorted(ready)
    assert videos_site.sentence(data) == f'{len(ready)} short videos, about a minute each.'
    assert videos_site.sentence(data) in videos_site.render(data)
    assert len(data['chapters']) == 9
    for entry in data['videos']:
        assert (entry['folder'] / entry['thumbnail']).is_file()
        assert (build_site.ROOT / 'docs' / (entry['docs'].partition('#')[0].rstrip('/') + '.md')).is_file(), entry['docs']


# ---------------------------------------------------------------- the page

def test_an_unready_video_appears_nowhere(made):
    data = made()
    text = main_of(videos_site.render(data))
    for part in ('Other question 77?', 'page-77', 'v77', '77', 'Story question 2?', 'Story question 3?'):
        assert part not in text
    assert videos_site.sentence(data) == '2 short videos, about a minute each.'


def test_sentence_for_one_and_two_videos(made):
    data = made()
    assert videos_site.sentence(data) == '2 short videos, about a minute each.'
    assert videos_site.sentence({**data, 'videos': data['videos'][:1]}) == '1 short video, about a minute long.'


def test_chapters_in_story_order_and_empty_ones_left_out(made):
    text = main_of(videos_site.render(made([video(40, 'one'), video()], home=[31])))
    assert re.findall(r'<h2>(.*?)</h2>', text) == ['First step', 'Third step']
    first = text[:text.index('<h2>Third step')]
    assert first.index('Story question 1?') < first.index('Other question 40?')


def test_the_head_and_the_heading(made):
    text = videos_site.render(made())
    assert '<title>Tutorial videos · Brick Work</title>' in text
    assert len(re.findall(r'<h1\b', text)) == 1 and '<h1>Watch it done.</h1>' in text
    assert ('2 short videos, about a minute each. Every one starts with a question from the table and shows the answer in Brick Work.') in text
    assert len(videos_site.DESCRIPTION) <= 155
    assert '<link rel="stylesheet" href="../assets/videos.css"><script src="../assets/videos.js" defer></script>' in text
    assert '<html lang="en" class="tw-light" data-theme-fixed>' in text and '<main id="main" class="videos">' in text


def test_nothing_is_loaded_from_youtube(made):
    text = videos_site.render(made())
    assert '<iframe' not in text and 'youtube-nocookie' not in text and 'preconnect' not in text
    links = re.findall(r'<a class="vd-v" href="([^"]+)"', text)
    assert links == [f'https://www.youtube.com/watch?v={VIDEO_ID}'] * 2


def test_the_card(made):
    entry = made([video(title='A<b "q"')], home=[31])['videos'][-1]
    text = videos_site.card(entry, '../', guide=True)
    assert 'A<b' not in text and escape('A<b "q"') in text
    assert '<img src="../videos/v31.webp" width="640" height="360" alt="" loading="lazy" decoding="async">' in text
    assert '<span class="vd-length">0:56</span>' in text
    assert (f'<a class="vd-guide" href="../docs/how-to/page-31/#a-part">Read the guide<span class="vd-sr">: {escape(entry["title"])}</span></a>') in text
    plain = videos_site.card(entry, '', guide=False, length=False)
    assert 'vd-guide' not in plain and 'vd-length' not in plain and 'src="videos/v31.webp"' in plain


def test_home_videos_are_the_first_nine_ready_ones_in_home_order(made):
    for number in range(50, 61):
        Image.new('RGB', (32, 18), 'red').save(made.folder / f'v{number}.webp')
    videos = [video(number) for number in range(50, 61)] + [video(77, ready=False)]
    data = made(videos, home=[60, 77, 2, 1, *range(50, 60)])
    assert [entry['number'] for entry in videos_site.home_videos(data)] == [60, 1, *range(50, 57)]


# ---------------------------------------------------------------- wrong data

@pytest.mark.parametrize('changes, message', [
    ({'length': MISSING}, 'belong together, missing length'),
    ({'youtube': MISSING}, 'belong together, missing youtube'),
    ({'thumbnail': 'gone.webp'}, 'thumbnail gone.webp is missing'),
    ({'youtube': 'short'}, 'youtube .* must be the 11 characters'),
    ({'docs': 'how-to/page'}, 'docs .* must be a folder path'),
    ({'docs': '../page/'}, 'docs .* must be a folder path'),
    ({'chapter': 'nowhere'}, "unknown chapter 'nowhere'"),
    ({'line': 'x'}, 'unknown field line'),
    ({'title': MISSING}, 'missing field title'),
])
def test_a_wrong_video_is_an_error_that_names_it(made, changes, message):
    with pytest.raises(ValueError, match=message) as error:
        made([video(**changes)], home=[31])
    assert 'videos.json, video 31' in str(error.value)


@pytest.mark.parametrize('videos, home, message', [
    ([video(), video()], [31], 'duplicate video number 31'),
    ([video(1, ready=False)], [1], 'duplicate video number 1'),
    ([video(2, ready=False)], [2], 'duplicate video number 2'),   # a story video that is not ready
    ([video()], [31, 99], 'unknown video number 99'),
    ([video()], [31, 31], 'duplicate home number 31'),
    ([video(thumbnail='s1.webp')], [31], 'used in both folders'),
])
def test_wrong_data_is_an_error(made, videos, home, message):
    Image.new('RGB', (32, 18), 'red').save(made.folder / 's1.webp')
    with pytest.raises(ValueError, match=message):
        made(videos, home)


# ---------------------------------------------------------------- the build

def test_the_build_writes_the_page_and_its_files(made, monkeypatch):
    made()
    docs_pages(made.out)
    videos_site.build(made.out, made.folder, made.story)
    assert {file.name for file in (made.out / 'videos').iterdir()} == {'index.html', 's1.webp', 'v31.webp'}
    for name in ('videos.css', 'videos.js'):
        assert (made.out / 'assets' / name).is_file()
    calls = []

    def git(command, **kwargs):   # a shallow clone has no dates, so the test brings its own git
        calls.append(command)
        return SimpleNamespace(stdout='false\n' if 'rev-parse' in command else '2026-12-30\n')
    monkeypatch.setattr(build_site.subprocess, 'run', git)
    build_site.build_seo_files(made.out)
    address = f'{build_site.origin()}{build_site.site_base()}videos/'
    assert f'<url><loc>{address}</loc><lastmod>2026-12-30</lastmod></url>' in (made.out / 'sitemap-pages.xml').read_text()
    watched = (videos_site.FOLDER / 'videos.json', story_site.FOLDER / 'story.json', build_site.ROOT / 'scripts/videos_site.py')
    assert any(all(str(file) in command for file in watched) for command in calls)


def test_a_missing_docs_page_fails_the_build(made):
    made()
    with pytest.raises(ValueError, match=r'video 1: the docs page docs/how-to/page-1/ is missing'):
        videos_site.build(made.out, made.folder, made.story)


def test_a_missing_anchor_fails_the_build(made):
    made()
    docs_pages(made.out, anchor='another-part')
    with pytest.raises(ValueError, match=r'video 31: .* docs/how-to/page-31/#a-part'):
        videos_site.build(made.out, made.folder, made.story)


def test_an_unready_videos_docs_page_and_anchor_are_checked(made):
    made()
    docs_pages(made.out)
    page_77 = made.out / 'docs' / 'how-to/page-77' / 'index.html'
    page_77.write_text('<html><body><h2 id="another-part">Part</h2></body></html>', encoding='utf-8')
    with pytest.raises(ValueError, match=r'video 77: .* docs/how-to/page-77/#a-part'):
        videos_site.build(made.out, made.folder, made.story)
    page_77.unlink()
    with pytest.raises(ValueError, match=r'video 77: the docs page docs/how-to/page-77/#a-part is missing'):
        videos_site.build(made.out, made.folder, made.story)
    page_77.write_text('<html><body><h2 id="a-part">Part</h2></body></html>', encoding='utf-8')
    videos_site.build(made.out, made.folder, made.story)
    built = main_of((made.out / 'videos' / 'index.html').read_text(encoding='utf-8'))
    for part in ('Other question 77?', 'page-77', 'v77', '77'):
        assert part not in built


# ---------------------------------------------------------------- the site around it

@pytest.mark.parametrize('entries', [build_site.NAV_BASE, site_nav.LINKS_BASE], ids=['site', 'docs and demo'])
def test_videos_stands_after_demo(entries):
    assert entries[entries.index(('Demo', 'demo/')) + 1] == ('Videos', 'videos/')


def test_the_footer_links_every_page_of_the_top_bar():
    text = build_site.page('T', '<p>B</p>', 1, current=None)
    footer = text[text.index('<footer'):text.index('</footer>')]
    for name, path in build_site.nav_items():
        assert f'<li><a href="../{path}">{name}</a></li>' in footer


def test_the_words_elsewhere():
    address = f'{build_site.origin()}{build_site.site_base()}videos/'
    assert f'- [Tutorial videos]({address}): every short video by chapter' in build_site.llms_txt()


def _css_blocks(css):
    """Yield (outer_selectors, selector, declarations_text) for every rule block in CSS, stripping comments."""
    text = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    stack = []
    buf = []
    for ch in text:
        if ch == '{':
            selector = ' '.join(''.join(buf).split())
            buf = []
            stack.append((selector, []))
        elif ch == '}':
            if buf and stack:
                stack[-1][1].append(''.join(buf))
            buf = []
            selector, decls = stack.pop()
            outer = tuple(item[0] for item in stack)
            yield outer, selector, ''.join(decls).strip()
        elif ch == ';':
            buf.append(ch)
            if stack:
                stack[-1][1].append(''.join(buf))
            buf = []
        else:
            buf.append(ch)


def _declarations(body):
    decls = {}
    for item in body.split(';'):
        if ':' in item:
            prop, value = item.split(':', 1)
            decls[prop.strip().lower()] = ' '.join(value.split())
    return decls


def test_the_stylesheet():
    css = (videos_site.FOLDER / 'videos.css').read_text(encoding='utf-8')
    assert css.count('{') == css.count('}')
    for banned in ('!important', 'http', 'url(', '@import'):
        assert banned not in css
    assert 'hyphens: manual' in css and '-webkit-hyphens: manual' in css and 'hyphens: auto' not in css


def test_header_rules_only_apply_to_the_videos_page():
    css = (videos_site.FOLDER / 'videos.css').read_text(encoding='utf-8')
    blocks = list(_css_blocks(css))
    header_rules = [(outer, selector, _declarations(decls)) for outer, selector, decls in blocks
                    if re.search(r'\.(?:top|menu)(?![\w-])', selector)]
    assert header_rules
    for outer, selector, _ in header_rules:
        assert any(':has(main.videos)' in part for part in outer), (outer, selector)
    scoped = [_declarations(decls) for outer, selector, decls in blocks
              if not outer and ':has(main.videos)' in selector]
    assert scoped
    top_bgs = [decls['background'] for outer, selector, decls in header_rules
               if outer and ':has(main.videos)' in outer[0]
               and '.top' in [' '.join(part.split()) for part in selector.split(',')]
               and 'background' in decls]
    assert top_bgs
    bg = top_bgs[-1]
    if bg.startswith('var(') and bg.endswith(')'):
        bg = scoped[0].get(bg[4:-1].strip().lower(), '')
    assert bg.upper() == videos_site.YELLOW
