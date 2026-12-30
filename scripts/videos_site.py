"""All tutorial videos: one loader for them, and the page "Tutorial videos" (/videos/).

    load(folder, story_folder)  the checked, ready videos of life-of-a-set/story.json and videos/videos.json, with the chapters, the home order and the docs targets of unready videos in videos.json
    home_videos(data)           the videos the home page shows, in its order
    sentence(data)              how many videos there are, in words
    card(video, up, guide=...)  the HTML of one video, the same on every page that shows it
    render(data)                the whole HTML page /videos/
    build(out, ...)             writes the page and copies the files it uses

The videos of the story "The life of a set" are checked by story_site; the others stand in videos.json and are checked here in the same way. A video
is ready when it has an address, a length and a thumbnail. Until then it is shown nowhere, and nothing says that a video is missing. Every text from
the data goes through html.escape.
"""
import json
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import quote

from scripts import story_site
from scripts.build_off_site import check_fields, check_file, check_text
from scripts.build_test_site import check_positive_int

FOLDER = Path(__file__).resolve().parent / 'site/videos'
FILE = 'videos.json'
PATH = 'videos/'
STYLESHEET, SCRIPT = 'videos.css', 'videos.js'
YELLOW = '#FFC629'   # the ground of the header, also the browser bar's colour
VIDEO_FIELDS = ('number', 'title', 'docs', 'chapter')
# A folder path under docs/, and unlike in the story it may name a heading on that page.
DOCS_PATTERN = r'(?:[a-z0-9]+(?:-[a-z0-9]+)*/)+(?:#[a-z0-9_-]+)?'
TITLE = 'Tutorial videos'
DESCRIPTION = ('Short videos on Brick Work, sorted by chapter, from buying a set to keeping a collection. Each one answers a question and links '
               'to its guide.')


# ---------------------------------------------------------------- data

def checked_video(entry, folder, chapter_ids, context):
    check_fields(entry, VIDEO_FIELDS, story_site.READY_FIELDS, context)
    check_positive_int(entry['number'], 'number', context)
    check_text(entry['title'], 'title', context)
    story_site.check_pattern(entry['docs'], DOCS_PATTERN, 'docs', 'a folder path under docs/ that ends with /, with or without an #anchor', context)
    if not isinstance(entry['chapter'], str) or entry['chapter'] not in chapter_ids:
        raise ValueError(f'{context}: unknown chapter {entry["chapter"]!r}')
    missing = [field for field in story_site.READY_FIELDS if field not in entry]
    if missing and len(missing) < len(story_site.READY_FIELDS):
        raise ValueError(f'{context}: {", ".join(story_site.READY_FIELDS)} belong together, missing {", ".join(missing)}')
    if not missing:
        story_site.check_pattern(entry['youtube'], r'[A-Za-z0-9_-]{11}', 'youtube', 'the 11 characters of a YouTube video id', context)
        story_site.check_pattern(entry['length'], r'[0-9]+:[0-5][0-9]', 'length', 'like 0:58', context)
        check_file(folder, entry['thumbnail'], 'thumbnail', ('.webp',), context)
    return dict(entry)


def read(folder):
    """The raw content of folder/videos.json, with its two lists."""
    path = folder / FILE
    if not path.is_file():
        raise ValueError(f'{path}: the file is missing')
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise ValueError(f'{path}: not valid JSON: {error}') from None
    check_fields(raw, ('home', 'videos'), (), FILE)
    for field in ('home', 'videos'):
        if not isinstance(raw[field], list) or not raw[field]:
            raise ValueError(f'{FILE}: {field} must be a non-empty list')
    return raw


def load(folder=FOLDER, story_folder=story_site.FOLDER):
    """{'videos', 'chapters', 'home', 'targets'}: the ready videos of both files as plain dicts, the story's chapters (id, name) in their order, the
    numbers of the home page in theirs and the docs targets ({'number', 'docs'}) of the videos in videos.json that are not ready. Numbers are unique
    across both files, ready or not."""
    folder = Path(folder)
    story = story_site.load(story_folder)
    raw = read(folder)
    ids = [chapter['id'] for chapter in story['chapters']]
    others = []
    for n, entry in enumerate(raw['videos'], 1):
        context = f'{FILE}, video {entry["number"]!r}' if isinstance(entry, dict) and 'number' in entry else f'{FILE}, entry {n} of videos'
        others.append(checked_video(entry, folder, ids, context))
    numbers = [video['number'] for video in (*story['videos'], *others)]
    story_site.check_unique(numbers, 'video number', f'{story_site.FILE} and {FILE}')
    for number in raw['home']:
        check_positive_int(number, 'home', FILE)
        if number not in numbers:
            raise ValueError(f'{FILE}: home names the unknown video number {number}')
    story_site.check_unique(raw['home'], 'home number', FILE)
    videos, targets, owners = [], [], {}
    for source, entries, is_other in ((story['folder'], story['videos'], False), (folder, others, True)):
        for entry in entries:
            if not story_site.is_ready(entry):
                if is_other:
                    targets.append({'number': entry['number'], 'docs': entry['docs']})
                continue
            name = entry['thumbnail']
            if owners.setdefault(name, source) != source:
                raise ValueError(f'{FILE}, video {entry["number"]}: the thumbnail name {name} is used in both folders')
            videos.append({**{field: entry[field] for field in (*VIDEO_FIELDS, *story_site.READY_FIELDS)}, 'folder': source})
    chapters = [{'id': chapter['id'], 'name': chapter['name']} for chapter in story['chapters']]
    return {'videos': videos, 'chapters': chapters, 'home': list(raw['home']), 'targets': targets}


def home_videos(data, limit=9):
    """The first `limit` ready videos of the home order."""
    ready = {video['number']: video for video in data['videos']}
    return [ready[number] for number in data['home'] if number in ready][:limit]


def sentence(data):
    count = len(data['videos'])
    if count == 1:
        return '1 short video, about a minute long.'
    return f'{count} short videos, about a minute each.'


# ---------------------------------------------------------------- markup

def card(video, up, *, guide, length=True):
    """One video: its picture and title as a link to YouTube, which videos.js plays in place. With `guide`, a link to its docs page follows, and its
    hidden words name the video, so that the links can be told apart. `length` shows the video's length behind the title."""
    shown = f' <span class="vd-length">{video["length"]}</span>' if length else ''
    link = (f'<a class="vd-v" {story_site.play_attributes(video)}>'
            f'<img src="{up}videos/{escape(quote(video["thumbnail"]))}" width="640" height="360" alt="" loading="lazy" decoding="async">'
            f'<b><span class="vd-play" aria-hidden="true"></span><span>{escape(video["title"])}{shown}</span></b></a>')
    read_on = (f'<a class="vd-guide" href="{up}docs/{video["docs"]}">Read the guide<span class="vd-sr">: {escape(video["title"])}</span></a>'
               if guide else '')
    return f'<div class="vd-card">{link}{read_on}</div>'


def chapter_section(chapter, videos, up):
    cards = ''.join(card(video, up, guide=True) for video in sorted(videos, key=lambda video: video['number']))
    return f'<section><h2>{escape(chapter["name"])}</h2><div class="vd-grid">{cards}</div></section>'


def render(data):
    """The whole page, always light: its ground has a fixed colour. A chapter without a ready video is left out."""
    from scripts import build_site
    up = '../'
    sections = ''
    for chapter in data['chapters']:
        videos = [video for video in data['videos'] if video['chapter'] == chapter['id']]
        if videos:
            sections += chapter_section(chapter, videos, up)
    body = (f'<h1>Watch it done.</h1><p class="vd-lede">{sentence(data)} Every one starts with a question from the table and shows the answer in '
            f'Brick Work.</p>{sections}')
    head = f'<link rel="stylesheet" href="{up}assets/{STYLESHEET}"><script src="{up}assets/{SCRIPT}" defer></script>'
    return build_site.page(TITLE, body, 1, current='Videos', main='videos', path=PATH, description=DESCRIPTION, head=head, light=True,
                           bar_color=YELLOW, shell=True)


# ---------------------------------------------------------------- files

def check_docs(out, videos):
    """Every video's docs page is in the built documentation, and so is the heading its anchor names."""
    for video in videos:
        path, _, anchor = video['docs'].partition('#')
        context = f'video {video["number"]}'
        file = out / 'docs' / path / 'index.html'
        if not file.is_file():
            raise ValueError(f'{context}: the docs page docs/{video["docs"]} is missing')
        if anchor and not re.search(rf'<[a-z][^<>]*\sid=(["\']){re.escape(anchor)}\1', file.read_text(encoding='utf-8')):
            raise ValueError(f'{context}: the docs page docs/{path} has no element for docs/{video["docs"]}')


def build(out, folder=FOLDER, story_folder=story_site.FOLDER):
    """Write out/videos/index.html, copy the thumbnails beside it and the stylesheet and script to out/assets/. The docs are built before."""
    out = Path(out)
    data = load(folder, story_folder)
    check_docs(out, (*data['videos'], *data['targets']))
    target = out / PATH
    target.mkdir(parents=True, exist_ok=True)
    (target / 'index.html').write_text(render(data), encoding='utf-8')
    for video in data['videos']:
        shutil.copy(video['folder'] / video['thumbnail'], target / video['thumbnail'])
    (out / 'assets').mkdir(exist_ok=True)
    for name in (STYLESHEET, SCRIPT):
        shutil.copy(FOLDER / name, out / 'assets' / name)
