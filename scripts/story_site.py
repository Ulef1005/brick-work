"""The page "The life of a set" (/life-of-a-set/): one used castle from the carton to the shelf, in nine chapters with short videos.

    load(folder)        the checked data of scripts/site/life-of-a-set/story.json
    body(data, up)      the page's body, every link on this site relative to `up`
    render(data)        the whole HTML page
    build(out, folder)  writes the page and copies the files it uses
    add_docs_bars(out)  puts a link to each ready video on its page of the built documentation

A video is ready when it has an address, a length and a thumbnail. Until then its question leads to the documentation, and nothing on the page
says that a video is missing. Every text from the data goes through html.escape.
"""
import json
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from scripts.build_off_site import check_fields, check_file, check_text
from scripts.build_test_site import check_positive_int

FOLDER = Path(__file__).resolve().parent / 'site/life-of-a-set'
FILE = 'story.json'
PATH = 'life-of-a-set/'
STYLESHEET, SCRIPT, SHARE = 'story.css', 'story.js', 'share.jpg'
FRAMES = 24   # s00.webp (the finished castle) to s23.webp (its parts apart); story.js draws them into a canvas
YELLOW = '#FFC629'   # the ground of the header and the first field, also the browser bar's colour
CHAPTER_FIELDS = ('id', 'name', 'picture', 'ground', 'dark', 'text', 'caption', 'workflows')
VIDEO_FIELDS = ('number', 'title', 'line', 'docs', 'link', 'chapter', 'order')
READY_FIELDS = ('youtube', 'length', 'thumbnail')   # all three or none
GATE_FIELDS = ('gate', 'line_off')   # both or none: a flag of build_site.SYNC_SHIPPED, and the line shown while that flag is off
RESERVED_IDS = {'top', 'main'}   # anchors the page already has

TITLE = 'The life of a set: check, repair, build and store used sets'
DESCRIPTION = ('Follow a used castle from the carton to the shelf: add it, check its parts, order what is missing, build it in 3D, store it and know '
               'its value. With short videos.')
CASTLE = "Black Monarch's Castle"
CASTLE_CAPTION = f'{CASTLE}, set 6085-1'
PICTURE_SIZE = 'width="1152" height="880"'   # every picture of the castle
PLAY = ('<span class="ls-play"><svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">'
        '<path d="M7 4.5v15l12.5-7.5z" fill="currentColor"/></svg></span>')
# The licence of the castle's 3D model asks for this line on every page that shows it; it stands in the footer (page(credit=...)).
CREDIT = ('<p class="small muted fine life-credit">The castle, set 6085-1, on this page: 3D model by '
          '<a href="https://library.ldraw.org/omr/set/6085-1">Stefan Frenz, LDraw Official Model Repository</a>, '
          '<a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>, converted and rendered for Brick Work. '
          'Parts: LDraw.org Parts Library, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p>')
# story.css alone gives a static page with a picture in each chapter; the class `ls-moving` on <html> turns on the moving stage. This script sets it before
# the first paint, so nothing flashes or jumps. DOMContentLoaded comes after the deferred story.js, also when that file was blocked, is missing, does not
# parse or threw: without the mark `ls-started`, which story.js sets as its last step, the class goes away again and the static page shows.
MOVING = ("<script>(root=>{root.classList.add('ls-moving');document.addEventListener('DOMContentLoaded',()=>{"
          "if(!root.classList.contains('ls-started'))root.classList.remove('ls-moving')})})(document.documentElement)</script>")
# The video bar of a docs page: a light card in both themes. `!important` and `a.bw-video` keep the docs' own link rules (also on hover and focus) off it.
DOCS_BAR_STYLE = '''<style data-bw-video-style>
a.bw-video{box-sizing:border-box;display:flex;align-items:center;gap:14px;min-height:44px;margin:24px 0;padding:12px;border:1px solid #C9CDC8;border-radius:4px;background:#F8F8F6!important;color:#1A1E1E!important;text-decoration:none!important}
a.bw-video .pl{box-sizing:border-box;flex:none;width:48px;height:48px;border-radius:4px;background:#1A1E1E;color:#fff!important;display:grid;place-items:center}
a.bw-video .pl svg{display:block;width:20px;height:20px;color:inherit!important}
a.bw-video b{display:block;font-size:16px;line-height:22px;color:inherit!important}
a.bw-video small{display:block;font-size:14px;line-height:20px;color:#4A524F!important;opacity:1}
a.bw-video:hover{border-color:#1A1E1E}
a.bw-video:focus-visible{outline:2px solid #7334CF;outline-offset:2px}
/* Printers leave out backgrounds, so on paper the play sign is ink in a border. */
@media print{a.bw-video{break-inside:avoid;border-color:#1A1E1E;background:#fff!important}a.bw-video .pl{border:1px solid #1A1E1E;background:#fff;color:#1A1E1E!important}a.bw-video small{color:#1A1E1E!important}}
</style>'''


# ---------------------------------------------------------------- data

def check_pattern(value, pattern, field, wanted, context):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f'{context}: {field} {value!r} must be {wanted}')


def check_unique(values, field, context):
    seen = set()
    for value in values:
        if value in seen:
            raise ValueError(f'{context}: duplicate {field} {value!r}')
        seen.add(value)


def checked_chapter(entry, folder, context):
    check_fields(entry, CHAPTER_FIELDS, (), context)
    check_pattern(entry['id'], r'[a-z][a-z0-9-]*', 'id', 'lowercase letters, digits and hyphens', context)
    if entry['id'] in RESERVED_IDS:
        raise ValueError(f'{context}: id {entry["id"]!r} is reserved')
    for field in ('name', 'text', 'caption'):
        check_text(entry[field], field, context)
    check_file(folder, entry['picture'], 'picture', ('.webp',), context)
    check_pattern(entry['ground'], r'#[0-9A-Fa-f]{6}', 'ground', 'a colour like #F4A9C0', context)
    if not isinstance(entry['dark'], bool):
        raise ValueError(f'{context}: dark must be true or false, got {entry["dark"]!r}')
    if not isinstance(entry['workflows'], list):
        raise ValueError(f'{context}: workflows must be a list')
    for workflow in entry['workflows']:
        check_fields(workflow, ('name', 'page'), (), f'{context}, workflows')
        check_text(workflow['name'], 'name', f'{context}, workflows')
        check_pattern(workflow['page'], r'[a-z0-9]+(?:-[a-z0-9]+)*', 'page', 'the name of a folder under workflows/', f'{context}, workflows')
    return dict(entry)


def check_gate(entry, context):
    """The optional pair `gate` and `line_off` of a video: both or none, and the gate a flag that exists."""
    from scripts import build_site
    missing = [field for field in GATE_FIELDS if field not in entry]
    if len(missing) == len(GATE_FIELDS):
        return
    if missing:
        raise ValueError(f'{context}: {", ".join(GATE_FIELDS)} belong together, missing {", ".join(missing)}')
    if not isinstance(entry['gate'], str) or entry['gate'] not in build_site.SYNC_SHIPPED:
        raise ValueError(f'{context}: unknown gate {entry["gate"]!r}')
    check_text(entry['line_off'], 'line_off', context)


def checked_video(entry, folder, chapter_ids, context):
    check_fields(entry, VIDEO_FIELDS, READY_FIELDS + GATE_FIELDS, context)
    check_positive_int(entry['number'], 'number', context)
    check_positive_int(entry['order'], 'order', context)
    for field in ('title', 'line'):
        check_text(entry[field], field, context)
    if entry['link'] != '':
        check_text(entry['link'], 'link', context)
    check_pattern(entry['docs'], r'(?:[a-z0-9]+(?:-[a-z0-9]+)*/)+', 'docs', 'a folder path under docs/ that ends with /', context)
    if not isinstance(entry['chapter'], str) or entry['chapter'] not in chapter_ids:
        raise ValueError(f'{context}: unknown chapter {entry["chapter"]!r}')
    missing = [field for field in READY_FIELDS if field not in entry]
    if missing and len(missing) < len(READY_FIELDS):
        raise ValueError(f'{context}: {", ".join(READY_FIELDS)} belong together, missing {", ".join(missing)}')
    if not missing:
        check_pattern(entry['youtube'], r'[A-Za-z0-9_-]{11}', 'youtube', 'the 11 characters of a YouTube video id', context)
        check_pattern(entry['length'], r'[0-9]+:[0-5][0-9]', 'length', 'like 0:58', context)
        check_file(folder, entry['thumbnail'], 'thumbnail', ('.webp',), context)
    check_gate(entry, context)
    return dict(entry)


def named(entry, field, kind, index):
    """How an error names an entry: by its own id or number, or by its place in the list when it has none."""
    return f'{FILE}, {kind} {entry[field]!r}' if isinstance(entry, dict) and field in entry else f'{FILE}, entry {index} of {kind}s'


def load(folder):
    """{'folder', 'chapters', 'videos'} from folder/story.json, checked. Each chapter is a copy of its entry plus `videos`: its videos by `order`."""
    folder = Path(folder)
    path = folder / FILE
    if not path.is_file():
        raise ValueError(f'{path}: the file is missing')
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise ValueError(f'{path}: not valid JSON: {error}') from None
    check_fields(raw, ('chapters', 'videos'), (), FILE)
    for field in ('chapters', 'videos'):
        if not isinstance(raw[field], list) or not raw[field]:
            raise ValueError(f'{FILE}: {field} must be a non-empty list')
    chapters = [checked_chapter(entry, folder, named(entry, 'id', 'chapter', n)) for n, entry in enumerate(raw['chapters'], 1)]
    ids = [chapter['id'] for chapter in chapters]
    check_unique(ids, 'chapter', FILE)
    videos = [checked_video(entry, folder, ids, named(entry, 'number', 'video', n)) for n, entry in enumerate(raw['videos'], 1)]
    check_unique([video['number'] for video in videos], 'video number', FILE)
    for chapter in chapters:
        context = f'{FILE}, chapter {chapter["id"]!r}'
        chapter['videos'] = sorted((video for video in videos if video['chapter'] == chapter['id']), key=lambda video: video['order'])
        if not chapter['videos']:
            raise ValueError(f'{context}: has no video')
        check_unique([video['order'] for video in chapter['videos']], 'order', context)
        if not chapter['videos'][0]['link']:
            raise ValueError(f'{context}: its first video, number {chapter["videos"][0]["number"]}, needs link words')
    return {'folder': folder, 'chapters': chapters, 'videos': videos}


def is_ready(video):
    return 'youtube' in video


def player_video(chapter):
    """The video in the chapter's large player: the first ready one, or None."""
    return next((video for video in chapter['videos'] if is_ready(video)), None)


def row_videos(chapter):
    """The videos listed under the player: neither the first one, which is the chapter's heading, nor the one in the player."""
    playing = player_video(chapter)
    return [video for video in chapter['videos'][1:] if video is not playing]


# ---------------------------------------------------------------- markup

def image(folder, name, alt):
    with Image.open(folder / name) as picture:
        width, height = picture.size
    return f'<img src="{escape(quote(name))}" alt="{escape(alt)}" width="{width}" height="{height}" loading="lazy" decoding="async">'


def play_attributes(video):
    """The link opens YouTube; story.js reads the data attributes and plays the video on the page instead."""
    return (f'href="https://www.youtube.com/watch?v={video["youtube"]}" data-story-yt="{video["youtube"]}" '
            f'data-story-title="{escape(video["title"])}" data-story-length="{video["length"]}"')


def player(chapter, folder):
    video = player_video(chapter)
    if video is None:
        return ''
    label = escape(f'Watch the video: {video["title"]}, {video["length"]}')
    return (f'<div class="ls-player"><a class="ls-video" {play_attributes(video)} aria-label="{label}">{image(folder, video["thumbnail"], "")}'
            f'<span class="ls-bar">{PLAY}<b>Watch the video</b><span class="ls-len">{video["length"]}</span></span></a></div>'
            '<p class="ls-fine">The video plays here. YouTube loads only after you press play.</p>')


def shown_line(video):
    """The video's line, or its `line_off` while its gate is off. The flag is read here, not on load, so the page follows it as it is at render time."""
    from scripts import build_site
    return video['line_off'] if 'gate' in video and not build_site.SYNC_SHIPPED[video['gate']] else video['line']


def row(video, up):
    """A question of the chapter: with a play button when its video is ready, else a link to the documentation."""
    docs, title, line = f'{up}docs/{video["docs"]}', escape(video['title']), escape(shown_line(video))
    if not is_ready(video):
        return f'<li><a href="{docs}"><b>{title}</b><span>{line}</span></a></li>'
    return (f'<li class="ls-has"><a class="ls-go" {play_attributes(video)}>{PLAY}<span><b>{title}</b><span>{line}, {video["length"]}</span></span></a>'
            f'<a class="ls-read" href="{docs}" aria-label="Read: {line}">Read</a></li>')


def chapter_links(chapter, up):
    first = chapter['videos'][0]
    links = [(f'docs/{first["docs"]}', first['link']), ('demo/', 'Try it in the demo')]
    links += [(f'workflows/{workflow["page"]}/', workflow['name']) for workflow in chapter['workflows']]
    return '<ul class="ls-links">' + ''.join(f'<li><a href="{up}{href}">{escape(label)}</a></li>' for href, label in links) + '</ul>'


def chapter_section(chapter, folder, up):
    install = f'<p class="ls-btns"><a class="ls-btn ls-main" href="{up}install/">Install Brick Work</a></p>' if chapter['id'] == 'setup' else ''
    rows = ''.join(row(video, up) for video in row_videos(chapter))
    asks = f'<ul class="ls-asks">{rows}</ul>' if rows else ''
    dark = ' data-dark' if chapter['dark'] else ''
    return (f'<section id="{chapter["id"]}" data-chapter="{chapter["id"]}" data-picture="{escape(quote(chapter["picture"]))}"{dark} '
            f'style="--ls-ground:{chapter["ground"]}"><div class="ls-inner"><div class="ls-text"><p class="ls-step">{escape(chapter["name"])}</p>'
            f'<h2>{escape(chapter["videos"][0]["title"])}</h2><p>{escape(chapter["text"])}</p>{install}{player(chapter, folder)}'
            f'{chapter_links(chapter, up)}{asks}</div><figure class="ls-own">{image(folder, chapter["picture"], chapter["caption"])}'
            f'<figcaption>{escape(chapter["caption"])}</figcaption></figure></div></section>')


def stage(chapters):
    """The castle beside the text on a wide screen: story.js fills it and shows the caption of the current chapter. Hidden unless story.js runs (MOVING);
    then each chapter's own picture and caption show instead."""
    captions = [('top', CASTLE_CAPTION)] + [(chapter['id'], chapter['caption']) for chapter in chapters]
    spans = ''.join(f'<span data-state="{name}">{escape(caption)}</span>' for name, caption in captions)
    return (f'<div class="ls-stage"><div class="ls-stick"><div class="ls-cast" aria-hidden="true"><canvas {PICTURE_SIZE} data-state="top"></canvas></div>'
            f'<div class="ls-words"><p class="ls-cap">{spans}</p></div></div></div>')


def hero(chapters, up):
    contents = ''.join(f'<li><a href="#{chapter["id"]}">{escape(chapter["name"])}</a></li>' for chapter in chapters)
    return ('<section id="top" data-chapter="top"><div class="ls-inner"><div class="ls-text"><h1>The life of a set</h1>'
            '<p class="ls-lede">A used castle arrives as a box of parts. Follow it from the carton to the shelf, and see what Brick Work does at each '
            f'step.</p><p class="ls-btns"><a class="ls-btn ls-main" href="{up}demo/">Try the demo</a>'
            f'<a class="ls-btn" href="{up}install/">Install Brick Work</a></p><ul class="ls-toc">{contents}</ul></div>'
            f'<figure class="ls-own ls-hero"><canvas {PICTURE_SIZE} role="img" '
            f'aria-label="{escape(CASTLE)}: its parts fly together into the finished castle"></canvas>'
            f'<img src="s00.webp" {PICTURE_SIZE} alt="{escape(CASTLE)}, finished" loading="lazy" decoding="async">'
            f'<figcaption>{escape(CASTLE_CAPTION)}</figcaption></figure></div></section>')


def body(data, up):
    chapters = data['chapters']
    return stage(chapters) + hero(chapters, up) + ''.join(chapter_section(chapter, data['folder'], up) for chapter in chapters)


def render(data):
    """The whole page, always light: its fields have fixed colours."""
    from scripts import build_site
    head = f'<link rel="stylesheet" href="{STYLESHEET}">{MOVING}<script src="{SCRIPT}" defer></script>'
    return build_site.page(TITLE, body(data, '../'), 1, current='How it works', main='home', path=PATH, description=DESCRIPTION, head=head,
                           image=f'{build_site.origin()}{build_site.site_base()}{PATH}{SHARE}', light=True, bar_color=YELLOW, credit=CREDIT,
                           shell=True)


# ---------------------------------------------------------------- files

def files(data):
    """The names of the files the page uses. The thumbnail of a video that has only a row is not shown, so it is not among them."""
    shown = [player_video(chapter) for chapter in data['chapters']]
    return [STYLESHEET, SCRIPT, SHARE, *(f's{n:02}.webp' for n in range(FRAMES)), *(chapter['picture'] for chapter in data['chapters']),
            *(video['thumbnail'] for video in shown if video)]


def build(out, folder):
    """Write out/life-of-a-set/index.html and copy the files it uses beside it."""
    data = load(folder)
    target = Path(out) / PATH
    target.mkdir(parents=True, exist_ok=True)
    (target / 'index.html').write_text(render(data), encoding='utf-8')
    for name in files(data):
        shutil.copy(data['folder'] / name, target / name)


# ---------------------------------------------------------------- the documentation

def docs_bar(video):
    """The link to a ready video on its docs page: plain, so the documentation itself loads nothing from YouTube."""
    return (f'<a class="bw-video" href="https://www.youtube.com/watch?v={video["youtube"]}"><span class="pl">'
            '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M7 4.5v15l12.5-7.5z" fill="currentColor"/></svg></span>'
            f'<span><b>Watch: {escape(video["title"])}</b><small>{video["length"]} · opens on YouTube</small></span></a>')


def add_docs_bars(out, folder=FOLDER):
    """Put the bar of every ready video before the first section of its built docs page, out/docs/<docs>index.html, and the bar's style in that page's head,
    where the top bar's style is too. A page that already has exactly this bar is left as it is, so a second pass is harmless. Two ready videos for one
    page, a missing page, a page without a section and a page with another bar are errors: a bar must never silently go missing or stay out of date.
    Every page is checked before the first one is written, so an error leaves all of them as they were."""
    owners, changed = {}, {}
    for video in sorted(filter(is_ready, load(folder)['videos']), key=lambda video: video['number']):
        context = f'{FILE}, video {video["number"]}'
        name = f'docs/{video["docs"]}index.html'
        if name in owners:
            raise ValueError(f'{context}: {name} already has the bar of video {owners[name]}; a page shows one bar')
        owners[name] = video['number']
        file = Path(out) / name
        if not file.is_file():
            raise ValueError(f'{context}: the docs page {name} is missing')
        text, bar = file.read_text(encoding='utf-8'), docs_bar(video)
        if '<a class="bw-video"' in text:
            if re.findall(r'<a class="bw-video".*?</a>', text, re.S) != [bar]:
                raise ValueError(f'{context}: the docs page {name} already has a video bar that is not the one of this video')
            continue
        head = text.find('</head>')
        article = re.search(r'<article\b.*?</article>', text, re.S)   # the page's own text: the sidebars and the table of contents are outside it
        section = re.search(r'<h2\b', article[0]) if article else None
        if head == -1 or section is None:
            raise ValueError(f'{context}: the docs page {name} has no {"<head>" if head == -1 else "section (<h2>) in its article"} for the video bar')
        at = article.start() + section.start()
        changed[file] = text[:head] + DOCS_BAR_STYLE + text[head:at] + bar + text[at:]
    for file, text in changed.items():
        file.write_text(text, encoding='utf-8')
