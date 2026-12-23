"""The parts of the AI Build-Off pages: the matches of scripts/site/ai-build-off/ (matches.json, pictures, downloads, build-off.css).

    load_matches(folder, builds, runs)   the checked matches, with their build and runs
    hero_main, earlier, next_block, ...  the blocks of the main page (/build-test/)
    match_body(...)                      the body of a match page (/build-test/<slug>/)
    copy_assets(...)                     the stylesheet, pictures and downloads of the shown matches

Scores, counts and names come from the builds and runs of build_test_site, never from matches.json. Every value from the data goes through
html.escape; the functions that return plain text (titles, descriptions) leave that to the page.
"""
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from scripts.build_test_site import (BOTBB_URL, CONTROL, LDRAW_URL, NUMBER_WORDS, REPO_URL, RESERVED_IDS, best_run, check_positive_int, e,
                                     files_credit, is_int, join_and, pct, rank, run_button, run_count, slug, standings, unique)

FILE = 'matches.json'
STYLESHEET = 'build-off.css'
ARENA = 'still-arena.webp'
SHARE = 'share-ai-build-off.jpg'   # the share picture of the AI Build-Off pages; it shows no score
MATCH_FIELDS = ('number', 'slug', 'noun', 'build_id', 'runs', 'video', 'length', 'still', 'share', 'transcript')
# start_angles: {run id of the match: whole degrees above the horizon, 0 to 85}, where the camera of that run's 3D window starts.
MATCH_OPTIONAL = ('wrong', 'start_angles', 'steps', 'steps_pdf', 'ldraw')
MAX_START_ANGLE = 85
NEXT_FIELDS = ('noun', 'build_id', 'models', 'still')
RESERVED_SLUGS = RESERVED_IDS | {'all', 'img', 'logos', '3d', 'build-test', 'build-off'}
TOP_ROWS = 5
# A video on YouTube: the address with the video's id, then optionally more of the query or a fragment.
VIDEO_URL = re.compile(r'https://(?:www\.youtube\.com/watch\?v=[A-Za-z0-9_-]+(?:[&#]\S*)?|(?:youtu\.be|www\.youtube\.com/shorts)/[A-Za-z0-9_-]+(?:[?#]\S*)?)')
BEST_RUN_NOTE = "A match shows each AI model's best run; the full test shows all runs."
PLAY = '<span class="a-play"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4.5v15l12.5-7.5z"/></svg></span>'
BOTBB = f'<a href="{e(BOTBB_URL)}">Back of the Box Builds</a>'


# ---------------------------------------------------------------- data

def check_fields(entry, required, optional, context):
    if not isinstance(entry, dict):
        raise ValueError(f'{context}: must be an object, got {entry!r}')
    missing = [name for name in required if name not in entry]
    if missing:
        raise ValueError(f'{context}: missing field {", ".join(missing)}')
    unknown = sorted(set(entry) - set(required) - set(optional))
    if unknown:
        raise ValueError(f'{context}: unknown field {", ".join(unknown)}')


def check_text(value, field, context):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{context}: {field} must be a non-empty string, got {value!r}')


def check_file(folder, name, field, endings, context):
    """A file of the data: a plain name with one of the endings, of a regular file in the folder."""
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name.startswith('.') or CONTROL.search(name):
        raise ValueError(f'{context}: {field} {name!r} must be a plain file name')
    if not name.lower().endswith(endings):
        raise ValueError(f'{context}: {field} {name!r} must end in {" or ".join(endings)}')
    path = folder / name
    if path.is_symlink():
        raise ValueError(f'{context}: {field} {name} must not be a symlink')
    if not path.is_file():
        raise ValueError(f'{context}: {field} {name} is missing in {folder}')


def check_build_id(build_id, builds_by_id, context):
    if not isinstance(build_id, str) or build_id not in builds_by_id:
        raise ValueError(f'{context}: unknown build_id {build_id!r}')


def ldraw_steps(path):
    """The number of pieces (type-1 lines) of each step of an LDraw file; a step without pieces is left out."""
    counts = [0]
    for line in Path(path).read_text(encoding='utf-8', errors='replace').splitlines():
        words = line.split()
        if words[:1] == ['1']:
            counts[-1] += 1
        elif words == ['0', 'STEP']:
            counts.append(0)
    return [n for n in counts if n]


def check_slug(name, builds_by_id, runs, context):
    if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name):
        raise ValueError(f'{context}: slug {name!r} must be lowercase letters, digits and single hyphens')
    if name in RESERVED_SLUGS:
        raise ValueError(f'{context}: slug {name!r} is reserved')
    if name in builds_by_id:
        raise ValueError(f'{context}: slug {name!r} is a build id')
    model = next((run['model_name'] for run in runs if slug(run['model_name']) == name), None)
    if model is not None:
        raise ValueError(f'{context}: slug {name!r} is the page of the AI model {model!r}')


def checked_sides(run_ids, build_id, runs, context):
    """The two runs of a match, in the order of the file: each the best run of its AI model on the build."""
    if not isinstance(run_ids, list) or len(run_ids) != 2 or not all(isinstance(i, str) for i in run_ids) or run_ids[0] == run_ids[1]:
        raise ValueError(f'{context}: runs must be two different run ids, got {run_ids!r}')
    by_id = {run['run_id']: run for run in runs}
    sides = []
    for run_id in run_ids:
        run = by_id.get(run_id)
        if run is None:
            raise ValueError(f'{context}: unknown run {run_id!r}')
        if run['build_id'] != build_id:
            raise ValueError(f'{context}: run {run_id!r} is of the build {run["build_id"]!r}, not {build_id!r}')
        sides.append(run)
    if sides[0]['model_name'] == sides[1]['model_name']:
        raise ValueError(f'{context}: both runs are of the AI model {sides[0]["model_name"]!r}')
    for run in sides:
        best = best_run(runs, run['model_name'], build_id)
        if run['run_id'] != best['run_id']:
            raise ValueError(f'{context}: run {run["run_id"]!r} is not the best run of {run["model_name"]}, that is {best["run_id"]!r}')
    return sides


def check_start_angles(angles, run_ids, context):
    """The start angles of the 3D windows: whole degrees above the horizon, by run id of the match."""
    if not isinstance(angles, dict):
        raise ValueError(f'{context}: start_angles must be an object, got {angles!r}')
    for run_id, angle in angles.items():
        if run_id not in run_ids:
            raise ValueError(f'{context}: start_angles names the run {run_id!r}, which is not in this match')
        if not is_int(angle) or not 0 <= angle <= MAX_START_ANGLE:
            raise ValueError(f'{context}: start_angles of {run_id!r} must be whole degrees from 0 to {MAX_START_ANGLE}, got {angle!r}')


def check_steps(entry, folder, build, context):
    """The building steps and downloads of a match: the pictures and the LDraw file must fit the build."""
    if 'steps' in entry:
        steps = entry['steps']
        if not isinstance(steps, list) or len(steps) != build['steps']:
            raise ValueError(f'{context}: steps must be a list of {build["steps"]} pictures, one per step of {build["build_id"]}')
        for name in steps:
            check_file(folder, name, 'steps', ('.webp',), context)
        if 'ldraw' not in entry:
            raise ValueError(f'{context}: steps needs ldraw, the piece count of each step comes from it')
    if 'steps_pdf' in entry:
        check_file(folder, entry['steps_pdf'], 'steps_pdf', ('.pdf',), context)
    if 'ldraw' in entry:
        check_file(folder, entry['ldraw'], 'ldraw', ('.ldr',), context)
        counts = ldraw_steps(folder / entry['ldraw'])
        if sum(counts) != build['pieces']:
            raise ValueError(f'{context}: ldraw {entry["ldraw"]} has {sum(counts)} pieces but {build["build_id"]} has {build["pieces"]}')
        if len(counts) != build['steps']:
            raise ValueError(f'{context}: ldraw {entry["ldraw"]} has {len(counts)} steps with pieces but {build["build_id"]} has {build["steps"]}')


def checked_match(entry, folder, builds_by_id, runs, context):
    """A copy of one entry with its build, sides and folder, after all checks that need no other match."""
    check_fields(entry, MATCH_FIELDS, MATCH_OPTIONAL, context)
    check_positive_int(entry['number'], 'number', context)
    check_slug(entry['slug'], builds_by_id, runs, context)
    check_text(entry['noun'], 'noun', context)
    if 'wrong' in entry:
        check_text(entry['wrong'], 'wrong', context)
    if not isinstance(entry['transcript'], list) or not entry['transcript']:
        raise ValueError(f'{context}: transcript must be a non-empty list of paragraphs')
    for paragraph in entry['transcript']:
        check_text(paragraph, 'transcript paragraph', context)
    if not isinstance(entry['length'], str) or not re.fullmatch(r'[0-9]+:[0-5][0-9]', entry['length']):
        raise ValueError(f'{context}: length {entry["length"]!r} must look like 0:58')
    if entry['video'] != '' and (not isinstance(entry['video'], str) or not VIDEO_URL.fullmatch(entry['video'])):
        raise ValueError(f'{context}: video {entry["video"]!r} must be empty or a YouTube video address')
    check_build_id(entry['build_id'], builds_by_id, context)
    build = builds_by_id[entry['build_id']]
    sides = checked_sides(entry['runs'], entry['build_id'], runs, context)
    if 'start_angles' in entry:
        check_start_angles(entry['start_angles'], entry['runs'], context)
    check_file(folder, entry['still'], 'still', ('.webp',), context)
    check_file(folder, entry['share'], 'share', ('.jpg', '.png'), context)
    check_steps(entry, folder, build, context)
    return {**entry, 'build': build, 'sides': sides, 'folder': folder}


def checked_next(entry, folder, builds_by_id, runs, context):
    check_fields(entry, NEXT_FIELDS, (), context)
    check_text(entry['noun'], 'noun', context)
    check_build_id(entry['build_id'], builds_by_id, context)
    names = entry['models']
    if not isinstance(names, list) or len(names) != 2 or not all(isinstance(name, str) for name in names) or names[0] == names[1]:
        raise ValueError(f'{context}: models must be two different AI models, got {names!r}')
    known = {run['model_name'] for run in runs}
    for name in names:
        if name not in known:
            raise ValueError(f'{context}: unknown AI model {name!r}')
    check_file(folder, entry['still'], 'still', ('.webp',), context)
    return {**entry, 'build': builds_by_id[entry['build_id']], 'folder': folder}


def load_matches(folder, builds, runs):
    """{'matches': [...], 'next': dict or None} from folder/matches.json, newest match first. Each match is a copy of its entry plus `build`,
    `sides` (the two runs, violet corner first) and `folder`; `next` gets `build` and `folder`. Every match is checked, published or not."""
    if folder is None:
        return {'matches': [], 'next': None}
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError(f'{folder}: the match folder must not be a symlink')
    path = folder / FILE
    if path.is_symlink():
        raise ValueError(f'{folder}: {FILE} must not be a symlink')
    if not path.is_file():
        return {'matches': [], 'next': None}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise ValueError(f'{path}: not valid JSON: {error}') from None
    check_fields(raw, ('matches',), ('next',), FILE)
    if not isinstance(raw['matches'], list):
        raise ValueError(f'{FILE}: matches must be a list')
    builds_by_id = {build['build_id']: build for build in builds}
    matches, numbers, slugs = [], set(), set()
    for index, entry in enumerate(raw['matches'], 1):
        named = isinstance(entry, dict) and 'number' in entry
        context = f'{FILE}, match {entry["number"]!r}' if named else f'{FILE}, entry {index} of matches'
        match = checked_match(entry, folder, builds_by_id, runs, context)
        if match['number'] in numbers:
            raise ValueError(f'{context}: duplicate number {match["number"]}')
        if match['slug'] in slugs:
            raise ValueError(f'{context}: duplicate slug {match["slug"]!r}')
        numbers.add(match['number'])
        slugs.add(match['slug'])
        matches.append(match)
    following = checked_next(raw['next'], folder, builds_by_id, runs, f'{FILE}, next') if 'next' in raw else None
    return {'matches': sorted(matches, key=lambda match: -match['number']), 'next': following}


def published(data, preview=False):
    """The matches to show, newest first: those with a video address, or all in a preview."""
    return [match for match in data['matches'] if preview or match['video']]


def watch_url(match):
    """The video address; the channel for a match without one, which only a preview shows."""
    from scripts import build_site
    return match['video'] or build_site.CHANNEL_URL


def play_data(match):
    """The attribute with which site.js plays the video on the page; the link itself opens YouTube where JavaScript is off."""
    found = re.search(r'(?:[?&]v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]+)', match['video'])
    return f' data-yt="{found[1]}"' if found else ''


def names_of(match):
    return [run['model_name'] for run in match['sides']]


def scores_of(match):
    return [run_count(run) for run in match['sides']]


def has_build_section(match):
    return any(match.get(field) for field in ('steps', 'steps_pdf', 'ldraw'))


# ---------------------------------------------------------------- plain text

def count(n, word):
    return f'{n} {word}' if n == 1 else f'{n} {word}s'


def match_title(match):
    first, second = names_of(match)
    return f'{first} vs {second}: the {match["noun"]}'


def winner(match):
    (first, second), (x, y) = names_of(match), scores_of(match)
    return 'A draw' if x == y else f'{first if x > y else second} wins'


def main_description(n_models):
    return ('Two AI models build the same LEGO model from the instructions. '
            f'Watch the match and see how {n_models} AI models did in the full test.')


def match_description(match):
    first, second = names_of(match)
    both_3d = all(run.get('model_3d') for run in match['sides'])
    if both_3d and match.get('steps_pdf'):
        offer = 'Watch the match, turn both builds in 3D and download the building steps.'
    elif both_3d:
        offer = 'Watch the match and turn both builds in 3D.'
    elif match.get('steps_pdf'):
        offer = 'Watch the match and download the building steps.'
    else:
        offer = 'Watch the match.'
    return f'{first} and {second} build the same {match["build"]["pieces"]}-piece {match["noun"]} from the instructions. {offer}'


# ---------------------------------------------------------------- markup

def picture(file, src, alt):
    with Image.open(file) as image:
        width, height = image.size
    return f'<img src="{e(src)}" alt="{e(alt)}" width="{width}" height="{height}">'


def badge(first, size):
    """The brick seen from above that marks a corner: violet for the first AI model, dark for the other."""
    colour = '#5b35c9' if first else '#39424b'
    studs = ''.join(f'<circle cx="{x}" cy="{y}" r="7" fill="{colour}"/>' for x in (11.5, 28.5) for y in (11.5, 28.5))
    return (f'<svg class="a-badge" width="{size}" height="{size}" viewBox="0 0 40 40" aria-hidden="true">'
            f'<rect width="40" height="40" rx="4" fill="#fff"/>{studs}</svg>')


def video_link(match, base, big):
    """The still with the play mark: the big one plays on the page, the small one of the list leads to the match page.
    `base` is the path from the page to build-test/."""
    text = match['length']
    target = f'href="{e(watch_url(match))}"{play_data(match)}' if big else f'href="{base}{e(match["slug"])}/"'
    still = picture(match['folder'] / match['still'], f'{base}{match["slug"]}/{quote(match["still"])}', '')
    return (f'<a class="a-vid" {target} aria-label="{e(f"Watch match {match["number"]}, {text}")}">'
            f'{still}{PLAY}<span class="a-len">{e(text)}</span></a>')


def designers(builds):
    return join_and(e(name) for name in unique(build['designer'] for build in builds))


def credit(*builds, voice=True):
    """The credit line of the builds' files; `voice` adds the note on the video's voice."""
    note = ' <span class="a-nb">AI-generated voice.</span>' if voice else ''
    return f'<p class="a-credit">{files_credit(designers(builds), BOTBB)}{note}</p>'


def team(name, first):
    return f'<div class="a-team{" v" if first else ""}">{badge(first, 56)}<span class="a-name">{e(name)}</span></div>'


def disclosure(cls, show, hide, body):
    return f'<details class="{cls}"><summary><span class="sh">{show}</span><span class="hi">{hide}</span></summary>{body}</details>'


def board(match, base, acts):
    """The scoreboard of a match with the closed result, then the buttons `acts` (HTML) and the credit line."""
    build = match['build']
    (first, second), (x, y) = names_of(match), scores_of(match)
    final = (f'<div class="a-final"><span class="a-num">{x}</span><div class="a-win"><b>{e(winner(match))}</b></div>'
             f'<span class="a-num">{y}</span></div>')
    return (f'<div class="a-board"><div class="a-in"><div class="a-strip"><b>Match {match["number"]}: the {e(match["noun"])}</b>'
            f'<span>{count(build["pieces"], "piece")}, {count(build["steps"], "step")}</span></div>{video_link(match, base, True)}'
            f'<div class="a-teams">{team(first, True)}<span class="a-vs">vs</span>{team(second, False)}</div>'
            f'{disclosure("a-res", "Show the result", "Hide the result", final)}</div></div>'
            f'<div class="a-acts">{acts}</div>{credit(build)}')


def row(match, base):
    """One line of the list of matches, with its result."""
    (first, second), (x, y) = names_of(match), scores_of(match)

    def side(name, is_first, won):
        cls = 'a-side' + (' l' if is_first else '') + (' w' if won else '')
        return f'<span class="{cls}">{badge(is_first, 26)}<span>{e(name)}</span></span>'

    def score(value, won):
        return f'<b{" class=\"w\"" if won else ""}>{value}</b>'
    return (f'<div class="a-row">{video_link(match, base, False)}'
            f'<h3>The {e(match["noun"])}<small>Match {match["number"]} · {count(match["build"]["pieces"], "piece")}</small></h3>'
            f'{side(first, True, x > y)}<span class="a-sc">{score(x, x > y)}{score(y, y > x)}</span>{side(second, False, y > x)}'
            f'<a class="a-link" href="{base}{e(match["slug"])}/" aria-label="{e("Match page: " + match_title(match))}">Match page</a></div>')


def section(cls, title, sub, body, id=None):
    """A section with its heading. `title`, `sub` and `body` are HTML: the caller escapes values from the data."""
    classes = f'a-sec {cls}'.strip()
    anchor = f' id="{e(id)}"' if id else ''
    under = f'<p class="a-sub">{sub}</p>' if sub else ''
    return f'<div class="{classes}"{anchor}><div><div><h2 class="a-h">{title}</h2>{under}</div>{body}</div></div>'


def watch_button(match):
    return f'<a class="a-btn gold" href="{e(watch_url(match))}"{play_data(match)}>Watch the match</a>'


def hero_main(matches, extra=''):
    """The top of the main page with the newest of the shown matches; `extra` is HTML put after the lede."""
    from scripts import build_site
    newest = ''
    if matches:
        match = matches[0]
        acts = watch_button(match)
        if has_build_section(match):
            acts += f'<a class="a-btn" href="{e(match["slug"])}/#build">Build the {e(match["noun"])} yourself</a>'
        acts += f'<a class="a-link" href="{e(build_site.CHANNEL_URL)}">Subscribe on YouTube</a>'
        newest = board(match, '', acts)
    return ('<div class="a-hero"><h1 class="a-title">AI Build-Off</h1>'
            f'<p class="a-lede">Two AI models, one set of building instructions. Who builds it right?</p>{extra}{newest}</div>')


def demo_strip(up):
    return ('<div class="a-sec a-bw"><div><p><b>Brick Work</b> is a free, self-hosted app for your brick collection. '
            'It shows which pieces your sets are missing.</p>'
            f'<a class="a-btn" href="{e(up)}demo/collection/sets/">Try the demo</a></div></div>')


def earlier(matches):
    """The main page's list of all shown matches but the newest, or ''."""
    if len(matches) < 2:
        return ''
    return section('', 'Earlier matches', '', f'<div class="a-rows">{"".join(row(match, "") for match in matches[1:])}</div>')


def next_block(data, base):
    """The announcement of the next match, or ''."""
    following = data['next']
    if following is None:
        return ''
    noun, build = following['noun'], following['build']
    first, second = following['models']
    still = picture(following['folder'] / following['still'], f'{base}build-off/{quote(following["still"])}', f'The {noun} on the arena floor')
    return (f'<div class="a-sec"><div class="a-next"><span class="a-vid">{still}</span><div><h2 class="a-h">Next: the {e(noun)}</h2>'
            f'<p class="a-sub">{e(first)} vs {e(second)}. {count(build["pieces"], "piece")} in {count(build["steps"], "step")}.</p>'
            f'{credit(build, voice=False)}</div></div></div>')


def how_block():
    items = (('Same start', 'Each AI model gets the same pieces, the same pictures and the same rules.'),
             ('One answer', 'It says where every piece goes, without seeing the result.'),
             ('We build it', 'A piece counts only if shape, colour, place and turn all match.'))
    steps = ''.join(f'<li><b>{title}</b>{text}</li>' for title, text in items)
    return section('', 'How a match works', '', f'<ol class="a-how">{steps}</ol><p class="a-credit">{BEST_RUN_NOTE}</p>')


# ---------------------------------------------------------------- the match page

def match_hero(match):
    """The top of the match page. Its 3D buttons keep the result back, like the closed result of the board."""
    acts = watch_button(match)
    for run in match['sides']:
        model = run['model_name']
        acts += run_button(match['build'], run, model, None, '../', label=f'Turn {model} in 3D', cls='a-btn', noun=match['noun'],
                           elevation=match.get('start_angles', {}).get(run['run_id']))
    if has_build_section(match):
        acts += f'<a class="a-link" href="#build">Build the {e(match["noun"])} yourself</a>'
    return (f'<div class="a-hero"><p class="a-crumb"><a href="../">All matches</a></p><h1 class="a-title m">{e(match_title(match))}</h1>'
            f'{board(match, "../", acts)}</div>')


def wrong_section(match):
    details = ''
    if match.get('wrong'):
        details = disclosure('a-res a-wrong', 'Show what went wrong', 'Hide what went wrong',
                             f'<div class="a-call"><b>Wrong piece</b><p>{e(match["wrong"])}</p></div>')
    return f'<div class="a-sec"><div>{details}<p class="a-credit">{BEST_RUN_NOTE}</p></div></div>'


def build_section(match, following):
    """The step pictures and the downloads, or '' for a match with neither."""
    if not has_build_section(match):
        return ''
    build, noun = match['build'], match['noun']
    figures = ''
    if match.get('steps'):
        counts = ldraw_steps(match['folder'] / match['ldraw'])
        for number, (name, pieces) in enumerate(zip(match['steps'], counts), 1):
            figures += (f'<figure>{picture(match["folder"] / name, quote(name), f"Step {number}")}'
                        f'<figcaption>Step {number}: {count(pieces, "piece")}</figcaption></figure>')
        figures = f'<div class="a-steps">{figures}</div>'

    def card(title, text, link):
        return f'<div><h3>{title}</h3><p>{text}</p>{link}</div>'

    def download(name, label):
        return f'<a class="a-btn gold" href="{e(quote(name))}" download>{label}</a>'
    cards = ''
    if match.get('steps_pdf'):
        cards += card('The building steps', f'All {count(build["steps"], "step")}, the same pictures the AI models got.',
                      download(match['steps_pdf'], 'Download PDF'))
    if match.get('ldraw'):
        cards += card('The correct model', f'LDraw file with {count(build["pieces"], "piece")}.', download(match['ldraw'], 'Download LDraw file'))
    nouns = unique([noun] + ([following['noun']] if following else []))
    cards += card('How the test works', 'The code that asks the AI models and scores their builds. '
                  f'It does not hold {join_and(f"the {e(name)}" for name in nouns)}.',
                  f'<a class="a-btn" href="{e(REPO_URL)}">Open on GitHub</a>')
    fine = (f'<p class="a-fine">The building steps and the model are shared with the permission of {BOTBB}. Files by {designers([build])}. '
            'They are not under the MIT licence of the code.</p>')
    return section('lit', f'Build the {e(noun)} yourself', 'Pink marks the pieces that are new in a step.' if figures else '',
                   f'{figures}<div class="a-dl">{cards}</div>{fine}', id='build')


def best_section(match, builds, runs):
    """The best AI models at the build of the match: all of them in one ranking, however many runs each has."""
    rows = rank(standings(builds, runs, match['build_id']))
    if len(rows) > TOP_ROWS:
        sub = f'The {NUMBER_WORDS[TOP_ROWS]} best of {len(rows)} AI models, pieces fully right.'
    else:
        sub = f'All {len(rows)} AI models, pieces fully right.'
    items = ''.join(f'<li><i>{e(r["label"])}</i><span>{e(r["model"])}</span><b>{pct(r["best"])}</b></li>' for r in rows[:TOP_ROWS])
    return section('', f'Best at the {e(match["noun"])}', sub,
                   f'<ol class="a-top">{items}</ol><div><a class="a-link" href="../#results">Full league table</a></div>')


def transcript_section(match):
    said = ''.join(f'<p>{e(paragraph)}</p>' for paragraph in match['transcript'])
    return section('', 'Transcript', '', disclosure('a-res a-wrong', 'Show the transcript', 'Hide the transcript', f'<div class="a-said">{said}</div>'))


def closing_credits(match, following):
    builds = [match['build']]
    if following and following['build_id'] != match['build_id']:
        builds.append(following['build'])
    names = join_and(e(build['name']) for build in builds)
    sources = join_and(e(source) for source in unique(re.sub(r',\s*pages?\b.*$', '', build['source']) for build in builds))
    return (f'<div class="a-sec"><div><p class="a-fine">{names} from {sources}. Files by {designers(builds)}, with the permission of {BOTBB}. '
            f'Part shapes: the LDraw parts library, <a href="{e(LDRAW_URL)}">LDraw.org</a>. '
            "The AI models' names belong to their owners. AI-generated voice.</p></div></div>")


def match_body(match, data, builds, runs, dialog):
    """The body of the page build-test/<slug>/. `dialog` is the HTML of the 3D dialog with its opener, or ''."""
    following = data['next']
    return ('<div class="site">' + match_hero(match) + wrong_section(match) + build_section(match, following)
            + best_section(match, builds, runs) + transcript_section(match) + next_block(data, '../')
            + closing_credits(match, following) + dialog + '</div>')


# ---------------------------------------------------------------- files

def copy_assets(target, folder, shown, data):
    """Copy the shared files to target/build-off/ and those of each shown match to target/<slug>/; `target` is the built build-test folder."""
    target, folder = Path(target), Path(folder)
    shared = [STYLESHEET, ARENA, SHARE] + ([data['next']['still']] if data['next'] else [])
    folders = {'build-off': shared}
    for match in shown:
        folders[match['slug']] = [match['still'], match['share'], *match.get('steps', []),
                                  *(match[field] for field in ('steps_pdf', 'ldraw') if field in match)]
    for name, files in folders.items():
        (target / name).mkdir(parents=True, exist_ok=True)
        for file in files:
            shutil.copy(folder / file, target / name / file)
