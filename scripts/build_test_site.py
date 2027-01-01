"""The build test page (/build-test/): a data-driven main page from scripts/site/build-test/ (builds.json, runs/*.json, img/*.webp).

    build_test(out, folder, matches)   writes out/build-test/: the main page, the pages of the AI models, the gallery and the match pages

The matches of the AI Build-Off come from scripts/build_off_site.py. The page works without JavaScript: the build tabs are links to
sections that `:target` shows; only the "Turn in 3D" dialog of the main page and the AI model pages needs it. Every value from the data goes through html.escape.
"""
import datetime
import hashlib
import html
import json
import math
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

SCHEMA = 1
LICENCE = 'permission:backoftheboxbuilds'
REPO_URL = 'https://github.com/Ulef1005/build-test'
LDRAW_URL = 'https://www.ldraw.org/'
OMR_CASTLE_URL = 'https://library.ldraw.org/omr/set/6085-1'
CC_BY_URL = 'https://creativecommons.org/licenses/by/2.0/'
BOTBB_URL = 'https://www.backoftheboxbuilds.com/'
BOTBB = f'<a class="link" href="{BOTBB_URL}">Back of the Box Builds</a>'
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December')
DESCRIPTION = '{n} AI models each built the same {b} models from a picture and the instructions. See how many pieces each got exactly right.'
RESERVED_IDS = frozenset({'all', 'results', 'how', 'score', 'cost', 'main'})


ROOT = Path(__file__).resolve().parent.parent
BUILD_OFF_DIR = ROOT / 'scripts/site/ai-build-off'   # the main page needs its stylesheet and arena picture even without a match folder
FIRST_PARTS = 8     # the kinds of piece the main page shows before "Show all"
THREE_DIR = ROOT / 'static/brickwork/vendor/three-0.181.2'
VIEWER_JS = ROOT / 'scripts/site/build-test-3d.js'
VIEWER_FIT_JS = ROOT / 'scripts/site/build-test-3d-fit.js'
# The three.js files the viewer loads, relative to the vendored folder; they keep their place under out/build-test/3d/three/.
THREE_FILES = ('LICENSE', 'build/three.core.min.js', 'build/three.module.min.js', 'examples/jsm/controls/OrbitControls.js',
               'examples/jsm/environments/RoomEnvironment.js', 'examples/jsm/libs/meshopt_decoder.module.js',
               'examples/jsm/loaders/GLTFLoader.js', 'examples/jsm/utils/BufferGeometryUtils.js')
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def e(value):
    return html.escape(str(value), quote=True)


LOGO_DIR = Path(__file__).resolve().parent / 'site' / 'provider-logos'
PROVIDER_LOGOS = {
    'anthropic': 'anthropic', 'openai': 'openai', 'google': 'google', 'deepseek': 'deepseek',
    'moonshot ai': 'moonshotai', 'moonshotai': 'moonshotai', 'moonshot': 'moonshotai',
    'mistral': 'mistral', 'mistral ai': 'mistral',
    'qwen': 'qwen', 'alibaba': 'qwen', 'meta': 'meta',
    'minimax': 'minimax', 'nvidia': 'nvidia', 'tencent': 'tencent', 'mistralai': 'mistral',
}
PROVIDER_NAMES = {
    'anthropic': 'Anthropic', 'openai': 'OpenAI', 'google': 'Google', 'deepseek': 'DeepSeek', 'moonshotai': 'Moonshot AI',
    'qwen': 'Qwen', 'meta': 'Meta', 'minimax': 'MiniMax', 'nvidia': 'NVIDIA', 'tencent': 'Tencent', 'z-ai': 'Z.ai',
    'mistralai': 'Mistral AI', 'xiaomi': 'Xiaomi', 'x-ai': 'xAI',
}


def provider_name(provider):
    """The shown name of a provider; an unknown one is shown as given."""
    if not isinstance(provider, str):
        return provider
    return PROVIDER_NAMES.get(provider.strip().lower(), provider)


def provider_logo(provider):
    """The file stem of a provider's logo, or None."""
    if not isinstance(provider, str):
        return None
    return PROVIDER_LOGOS.get(provider.strip().lower())


MONO_LOGOS = {'anthropic', 'moonshotai', 'openai'}   # drawn in currentColor, which is black inside an img: inverted in dark mode


def logo(provider, up, big=False):
    """The logo img before a model name, or '' for an unknown provider. `up` is the path from the page to build-test/."""
    stem = provider_logo(provider)
    if stem is None:
        return ''
    css = ('bt-logo big' if big else 'bt-logo') + (' mono' if stem in MONO_LOGOS else '')
    return f'<img class="{css}" src="{up}logos/{stem}.svg" alt="" width="16" height="16">'


def any_logo(runs):
    return any(provider_logo(run.get('provider')) for run in runs or [])


SHARE_FORMAT = 'share-5: the score is an average over the builds'   # change it whenever the share pictures' text or figures change


def data_digest(folder):
    """sha256 (hex) of builds.json and every runs/*.json in sorted name order, bytes only: it ties the share pictures to their data."""
    folder = Path(folder)
    digest = hashlib.sha256(SHARE_FORMAT.encode())   # a change to the share pictures' text invalidates old pictures too
    digest.update(digest_bytes((folder / 'builds.json').read_bytes()))
    for file in sorted((folder / 'runs').glob('*.json'), key=lambda f: f.name):
        digest.update(digest_bytes(file.read_bytes()))
    return digest.hexdigest()


# The optional 3D fields of the data: they change no share picture, so the digest leaves them out.
FIELDS_3D = ('model_3d', 'piece_marks', 'left_out_pieces', 'display_fit')
_FIELD_3D = (r'"(?:' + '|'.join(FIELDS_3D) + r')"\s*:\s*(?:"(?:[^"\\]|\\.)*"|null|\[[^\[\]{}]*\]|\{(?:[^{}\[\]]|\[[^\[\]]*\])*\})').encode()
# A field goes with the comma and white space before it; a first field, which has none before it, with those after it. So the rest of the
# text keeps its bytes (the layout of an indented file too), and a file with these fields hashes like the same file without them.
FIELDS_3D_RE = re.compile(rb'\s*,\s*' + _FIELD_3D + rb'|' + _FIELD_3D + rb'\s*,\s*')


def digest_bytes(raw):
    """The bytes of a data file for the digest, with the 3D fields cut out of the text (their values are checked plain strings, numbers and
    lists of them); a file without such a field is hashed as it is, which keeps the digest of data from before them."""
    return FIELDS_3D_RE.sub(b'', raw) if any(f'"{name}"'.encode() in raw for name in FIELDS_3D) else raw


def current_share_pictures(folder, expected):
    """The names of `expected` that img/share.json lists, when its digest matches the data and every listed picture is a PNG; else {}."""
    folder = Path(folder)
    try:
        info = json.loads((folder / 'img' / 'share.json').read_text())
        if not isinstance(info, dict) or info.get('data') != data_digest(folder) or not isinstance(info.get('pictures'), list):
            return set()
        listed = info['pictures']
        for name in listed:
            check_picture_file(folder, name, 'share picture')
            with open(folder / 'img' / name, 'rb') as handle:
                if handle.read(8) != PNG_SIGNATURE:
                    return set()
    except (OSError, ValueError):
        return set()
    return {name for name in expected if name in listed}


def slug(name):
    """The folder of a model's page: lowercase, non-alphanumeric runs collapsed to '-' and trimmed."""
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def mean(values):
    values = list(values)
    return sum(values) / len(values)


# ---------------------------------------------------------------- data

def check_picture_name(name, context):
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name.startswith('.'):
        raise ValueError(f'{context}: picture name {name!r} must be a plain file name')


def check_https_url(url, field, context):
    if not isinstance(url, str) or not url.startswith('https://'):
        raise ValueError(f'{context}: {field} {url!r} must start with https://')


def check_picture_file(folder, name, context):
    check_picture_name(name, context)
    path = folder / 'img' / name
    if path.is_symlink():
        raise ValueError(f'{context}: the picture img/{name} must not be a symlink')
    if not path.is_file():
        raise ValueError(f'{context}: the picture img/{name} is missing in {folder}')
    if not path.resolve().is_relative_to((folder / 'img').resolve()):
        raise ValueError(f'{context}: the picture img/{name} must lie inside the img folder')


def check_model_3d(folder, name, context):
    """A 3D model of the data: a plain `.glb` file name, not a share picture's, that exists in the data folder's models/ folder."""
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name.startswith('.') or CONTROL.search(name):
        raise ValueError(f'{context}: model_3d name {name!r} must be a plain file name')
    if name.lower().startswith('share-') or not name.lower().endswith('.glb'):
        raise ValueError(f'{context}: model_3d name {name!r} must end in .glb and must not start with "share-"')
    path = folder / 'models' / name
    if path.is_symlink():
        raise ValueError(f'{context}: the 3D model models/{name} must not be a symlink')
    if not path.is_file():
        raise ValueError(f'{context}: the 3D model models/{name} is missing in {folder}')
    if not path.resolve().is_relative_to((folder / 'models').resolve()):
        raise ValueError(f'{context}: the 3D model models/{name} must lie inside the models folder')
    side = path.with_name(name[:-4] + '.bw.json')
    if side.is_symlink():
        raise ValueError(f'{context}: models/{side.name} must not be a symlink')


def ldr_lines(folder, stem):
    """The number of type-1 lines (pieces) of folder/models/<stem>.ldr, or None when there is no such file."""
    path = Path(folder) / 'models' / f'{stem}.ldr'
    if not path.is_file():
        return None
    return sum(1 for line in path.read_text(errors='replace').splitlines() if line.split(None, 1)[:1] == ['1'])


def check_marks_3d(run, file, folder, build):
    """The optional marks of a run's 3D model: piece_marks (a string of F, C and X, one per type-1 line of models/<run_id>.ldr),
    left_out_pieces (lines of the build's instructions model, models/<build_id>.ldr) and display_fit (how the run's model is turned and moved)."""
    rid = run['run_id']
    if not isinstance(rid, str) or not rid or '/' in rid or '\\' in rid or rid.startswith('.') or CONTROL.search(rid):
        raise ValueError(f'{file}: run_id {rid!r} must be a plain file name')
    marks = run.get('piece_marks')
    if marks is not None:
        if not isinstance(marks, str) or re.search(r'[^FCX]', marks):
            raise ValueError(f'{file}: piece_marks must be a string of F, C and X')
        lines = ldr_lines(folder, run['run_id']) if run.get('model_3d') else None
        if lines is not None and lines != len(marks):
            raise ValueError(f'{file}: piece_marks has {len(marks)} marks but models/{run["run_id"]}.ldr has {lines} pieces')
    left = run.get('left_out_pieces')
    if left is not None:
        if not isinstance(left, list) or not all(is_int(i) and i >= 0 for i in left) or len(set(left)) != len(left):
            raise ValueError(f'{file}: left_out_pieces must be a list of different whole numbers from 0')
        if run.get('model_3d') and build.get('model_3d'):
            count = ldr_lines(folder, build['build_id'])
            count = build['pieces'] if count is None else count
            if any(i >= count for i in left):
                raise ValueError(f'{file}: left_out_pieces has a piece beyond the {count} pieces of the instructions model')
    fit = run.get('display_fit')
    if fit is not None:
        if (not isinstance(fit, dict) or set(fit) != {'turn', 'shift'} or fit['turn'] not in (0, 90, 180, 270) or isinstance(fit['turn'], bool)
                or not isinstance(fit['shift'], list) or len(fit['shift']) != 3 or not all(is_number(v) for v in fit['shift'])):
            raise ValueError(f'{file}: display_fit must be {{"turn": 0, 90, 180 or 270, "shift": [x, y, z]}}')


def check_data_picture(folder, name, context):
    """A picture of the data: a plain file name that is not a share picture's (share-*, written by build_test_share.py)."""
    check_picture_name(name, context)
    if name.lower().startswith('share-') or name.lower() == 'share.json':
        raise ValueError(f'{context}: picture name {name!r} must not start with "share-" or be share.json (reserved for the share pictures)')
    check_picture_file(folder, name, context)


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def check_positive_int(value, field, context):
    if not is_int(value) or value <= 0:
        raise ValueError(f'{context}: {field} must be a positive integer, got {value!r}')


def build_pictures(build):
    return [build['picture'], *(build.get('pictures') or {}).values(), *(part['picture'] for part in (build.get('parts') or []))]


def check_run(run, file, builds_by_id):
    """The data checks of one run (file is the file name, for messages)."""
    total = run['pieces_total']
    if not is_int(total) or total <= 0:
        raise ValueError(f'{file}: pieces_total must be positive, got {total!r}')
    if total != builds_by_id[run['build_id']]['pieces']:
        raise ValueError(f'{file}: pieces_total {total!r} differs from the build\'s pieces {builds_by_id[run["build_id"]]["pieces"]!r}')
    run_steps = run.get('steps_total')
    if run_steps is not None and run_steps != builds_by_id[run['build_id']]['steps']:
        raise ValueError(f'{file}: steps_total {run_steps!r} differs from the build\'s steps {builds_by_id[run["build_id"]]["steps"]!r}')
    status = run.get('status')
    if not isinstance(status, str) or status not in ('ok', 'failed'):
        raise ValueError(f'{file}: status must be "ok" or "failed", got {status!r}')
    is_ok = status == 'ok'
    provider = run.get('provider')
    if is_ok and (not isinstance(provider, str) or not provider.strip()):     # a failed run is dropped: it needs no provider
        raise ValueError(f'{file}: provider must be a non-empty string, got {provider!r}')
    for field in ('fully_right', 'place_any_colour'):
        counts = run.get(field)
        if not isinstance(counts, dict):
            if is_ok or counts is not None:
                raise ValueError(f'{file}: {field} must be an object of counts')
            counts = {}
        if is_ok:
            for key in ('4', '8', '20'):
                if key not in counts:
                    raise ValueError(f'{file}: {field} is missing the key {key!r}')
        for key, value in counts.items():
            if not is_int(value) or not 0 <= value <= total:
                raise ValueError(f'{file}: {field}[{key!r}] must be an integer from 0 to pieces_total ({total}), got {value!r}')
    steps_total = builds_by_id[run['build_id']]['steps']
    steps_ok = run.get('steps_before_first_mistake')
    if is_ok or steps_ok is not None:
        if not is_int(steps_ok) or not 0 <= steps_ok <= steps_total:
            raise ValueError(f'{file}: steps_before_first_mistake must be an integer from 0 to steps_total ({steps_total}), got {steps_ok!r}')
    if is_ok and 'first_mistake_step' in run:
        expected = steps_ok + 1 if steps_ok + 1 <= steps_total else None
        if run['first_mistake_step'] != expected or isinstance(run['first_mistake_step'], bool):
            raise ValueError(f'{file}: first_mistake_step {run["first_mistake_step"]!r} must be {expected!r} '
                             '(steps_before_first_mistake + 1, or null when that is past the last step)')
    run_cost = run.get('cost')
    if run_cost is not None and not isinstance(run_cost, dict):
        raise ValueError(f'{file}: cost must be an object or null, got {run_cost!r}')
    if isinstance(run_cost, dict):
        if run_cost.get('kind') not in ('usd', 'subscription', 'free', 'unknown'):
            raise ValueError(f'{file}: cost.kind {run_cost.get("kind")!r} must be usd, subscription, free or unknown')
        usd = run_cost.get('usd')
        if usd is not None and (not is_number(usd) or usd < 0):
            raise ValueError(f'{file}: cost.usd must be a number of at least 0, got {usd!r}')
    list_usd = run.get('cost_list_usd')
    if list_usd is not None and (not is_number(list_usd) or list_usd < 0):
        raise ValueError(f'{file}: cost_list_usd must be a number of at least 0, got {list_usd!r}')
    date = run.get('run_date')
    try:
        if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
            raise ValueError
        datetime.date.fromisoformat(date)
    except ValueError:
        raise ValueError(f'{file}: run_date {date!r} must be an ISO date (YYYY-MM-DD)') from None
    if 'price_basis' in run and run['price_basis'] not in ('batch', 'live', 'list'):
        raise ValueError(f'{file}: price_basis {run["price_basis"]!r} must be "batch", "live" or "list"')
    if 'via' in run and run['via'] != 'subscription':
        raise ValueError(f'{file}: via {run["via"]!r} must be "subscription"')
    if 'via' in run and run.get('tokens_out') is not None and (type(run['tokens_out']) is not int or run['tokens_out'] < 0):
        raise ValueError(f'{file}: tokens_out {run["tokens_out"]!r} must be a whole number, 0 or more')
    cells = run.get('cells')
    if cells is not None and (not isinstance(cells, str) or len(cells) != total or not re.fullmatch(r'[FCX]*', cells)):
        raise ValueError(f'{file}: cells must be a string of F, C or X, one per piece (pieces_total {total}), got {cells!r}')
    if is_ok and cells is not None:
        fully, colour = cells.count('F'), cells.count('C')
        if fully != run['fully_right']['4']:
            raise ValueError(f'{file}: cells has {fully} F but fully_right["4"] is {run["fully_right"]["4"]!r}')
        if fully + colour != run['place_any_colour']['4']:
            raise ValueError(f'{file}: cells has {fully + colour} F and C but place_any_colour["4"] is {run["place_any_colour"]["4"]!r}')
    if run.get('picture') is not None:
        check_picture_name(run['picture'], file)
    if run.get('model_3d') is not None:
        check_picture_name(run['model_3d'], file)


def load(folder):
    """(builds, runs) of load_full: the same checks, without the names of the AI models that were dropped."""
    builds, runs, _ = load_full(folder)
    return builds, runs


def load_full(folder):
    """(builds, runs, dropped) from folder/builds.json and folder/runs/*.json; dropped is the sorted (case-blind) list of the names of
    the AI models left out for having no scored run on some build. Validates schema, licence, ids, URLs, picture names/files,
    non-empty data, run data, complete model coverage, and unique run ids and model slugs."""
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError(f'{folder}: the data folder must not be a symlink')
    for sub in ('runs', 'img', 'models'):
        if (folder / sub).is_symlink():
            raise ValueError(f'{folder}: the {sub} folder must not be a symlink')
        if (folder / sub).is_dir():
            for file in (folder / sub).iterdir():
                if file.is_symlink():
                    raise ValueError(f'{sub}/{file.name}: a file must not be a symlink')
    if (folder / 'builds.json').is_symlink():
        raise ValueError(f'{folder}: builds.json must not be a symlink')
    data = json.loads((folder / 'builds.json').read_text())
    if data.get('schema') != SCHEMA:
        raise ValueError(f'builds.json: schema {data.get("schema")!r}, expected {SCHEMA}')
    builds = data['builds']
    if not builds:
        raise ValueError('builds.json: builds list must not be empty')
    known = set()
    for build in builds:
        build_id = build['build_id']
        if not isinstance(build_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', build_id):
            raise ValueError(f'build_id {build_id!r} must start with a lowercase letter and contain only lowercase letters, digits and hyphens')
        if build_id in RESERVED_IDS:
            raise ValueError(f'build_id {build_id!r} is reserved')
        if build_id in known:
            raise ValueError(f'duplicate build_id {build_id!r}')
        known.add(build_id)
        if build.get('licence') != LICENCE:
            raise ValueError(f'{build_id}: licence {build.get("licence")!r} is not allowed, only {LICENCE!r}')
        check_positive_int(build['pieces'], 'pieces', build_id)
        check_positive_int(build['steps'], 'steps', build_id)
        for part in build.get('parts') or []:
            check_positive_int(part['count'], 'part count', build_id)
        check_https_url(build.get('moc_url'), 'moc_url', build_id)
        if build.get('designer_url') is not None:
            check_https_url(build['designer_url'], 'designer_url', build_id)
        if isinstance(build.get('name'), str) and CONTROL.search(build['name']):
            raise ValueError(f'{build_id}: the build name {build["name"]!r} must not contain control characters or newlines')
        for name in build_pictures(build):
            check_data_picture(folder, name, build_id)
        if build.get('model_3d') is not None:
            check_model_3d(folder, build['model_3d'], build_id)
    builds_by_id = {b['build_id']: b for b in builds}
    runs = []
    seen_runs, model_slugs, model_builds, run_files = set(), {}, {}, {}
    for file in sorted((folder / 'runs').glob('*.json')):
        run = json.loads(file.read_text())
        if run.get('schema') != SCHEMA:
            raise ValueError(f'{file.name}: schema {run.get("schema")!r}, expected {SCHEMA}')
        if run.get('build_id') not in known:
            raise ValueError(f'{file.name}: unknown build_id {run.get("build_id")!r}')
        if 'run_id' not in run:
            raise ValueError(f'{file.name}: run_id is missing')
        run_id = run['run_id']
        if run_id in seen_runs:
            raise ValueError(f'{file.name}: duplicate run_id {run_id!r}')
        seen_runs.add(run_id)
        check_run(run, file.name, builds_by_id)
        if run.get('picture') is not None:
            check_data_picture(folder, run['picture'], file.name)
        if run.get('model_3d') is not None:
            check_model_3d(folder, run['model_3d'], file.name)
        check_marks_3d(run, file.name, folder, builds_by_id[run['build_id']])
        model_name = run.get('model_name')
        if not isinstance(model_name, str) or not model_name.strip():
            raise ValueError(f'{file.name}: model_name {model_name!r} must be a non-empty string')
        if CONTROL.search(model_name):
            raise ValueError(f'{file.name}: model_name {model_name!r} must not contain control characters or newlines')
        model_slug = slug(model_name)
        if not model_slug:
            raise ValueError(f'{file.name}: model_name {model_name!r} produces an empty slug')
        if model_slug in model_slugs and model_slugs[model_slug] != model_name:
            raise ValueError(f'{file.name}: model_name {model_name!r} and {model_slugs[model_slug]!r} share slug {model_slug!r}')
        if model_slug in ('all', 'img', 'logos', 'build-test', 'build-off', '3d'):
            raise ValueError(f'{file.name}: model_name {model_name!r} produces the reserved slug {model_slug!r}')
        model_slugs[model_slug] = model_name
        if run['status'] != 'ok':
            continue     # a failed run is checked, then dropped: not counted, not shown, not ranked
        model_builds.setdefault(model_name, set()).add(run['build_id'])
        runs.append(run)
        run_files[run['run_id']] = file.name
    partial = sorted(name for name, covered in model_builds.items() if known - covered)
    if partial:   # a model with no scored run on some build cannot be ranked against the others: left out, like a model with none
        print(f'build test: not shown, no scored run on every build: {", ".join(partial)}', file=sys.stderr)
        runs = [run for run in runs if run['model_name'] not in partial]
        model_builds = {name: covered for name, covered in model_builds.items() if name not in partial}
    for name in via_models(runs):   # the page names the AI model, not the run, and compares it with the ones that ran through the API
        if any(run['model_name'] == name and 'via' not in run for run in runs):
            raise ValueError(f'{folder}: {name} has runs through a subscription and runs without "via"; all its runs must be the same')
    dropped = sorted(partial, key=lambda name: (name.casefold(), name))
    if any(r.get('cost_list_usd') is not None for r in runs):   # one price basis for all: a list cost on some runs only would mix bases
        for r in runs:
            if isinstance(r.get('cost'), dict) and r['cost'].get('kind') == 'usd' and r.get('cost_list_usd') is None:
                raise ValueError(f'{run_files[r["run_id"]]}: cost_list_usd is missing, but other shown runs have it; every run with a usd cost needs it')
    if not runs:
        raise ValueError(f'{folder}: no runs found in runs/ (failed runs are dropped)')
    run_builds = {run['run_id']: run['build_id'] for run in runs}
    for build in builds:
        scored = build.get('scored_run_id')
        has_scored_picture = bool((build.get('pictures') or {}).get('scored'))
        if scored is not None and has_scored_picture and (not isinstance(scored, str) or run_builds.get(scored) != build['build_id']):
            raise ValueError(f'{build["build_id"]}: scored_run_id {scored!r} must be the run_id of a run of this build')
    return builds, runs, dropped


def share(run, field='fully_right', key='4'):
    """The share of the build's pieces in one count of one (scored) run."""
    return run[field][key] / run['pieces_total']


def steps_before(run):
    return run['steps_before_first_mistake']


def best_run(runs, model, build_id):
    """The best run of one AI model on one build: the highest fully_right['4']; on a tie the lower run number (the order of runs_of).
    None when the model has no run of the build."""
    mine = runs_of(runs, model, build_id)
    return max(mine, key=lambda r: r['fully_right']['4']) if mine else None     # max keeps the first of equal runs


def standings(builds, runs, build_id=None):
    """One row per AI model (all builds, or one build). Every figure is from the best run of each build, then the mean over the
    builds, so every build counts the same."""
    ids = [b['build_id'] for b in builds if build_id in (None, b['build_id'])]
    if not ids:
        raise ValueError(f'unknown build_id {build_id!r}')
    models = {}
    for run in runs:
        if run['build_id'] in ids:
            models.setdefault(run['model_name'], []).append(run)
    rows = []
    for name, mine in models.items():
        best_runs = {i: best_run(mine, name, i) for i in ids if any(r['build_id'] == i for r in mine)}
        picked = list(best_runs.values())

        def over_builds(value, picked=picked):
            return mean(value(r) for r in picked)
        costs = [r.get('cost') for r in picked]
        if any(not isinstance(c, dict) or c.get('kind') in (None, 'unknown') or (c['kind'] == 'usd' and c.get('usd') is None) for c in costs):
            cost = 'unknown'
        else:
            kinds = {c['kind'] for c in costs}
            if kinds == {'usd'}:
                cost = mean(r['cost']['usd'] for r in picked)
            elif len(kinds) == 1:
                cost = kinds.pop()
            else:
                cost = 'mixed'
        cost_list = not isinstance(cost, str) and all(is_number(r.get('cost_list_usd')) for r in picked)
        if cost_list:
            cost = mean(r['cost_list_usd'] for r in picked)
        rows.append({'model': name, 'slug': slug(name), 'provider': mine[0]['provider'],
                     'best': over_builds(share),
                     'within_one_stud': over_builds(lambda r: share(r, 'fully_right', '20')),
                     'close': over_builds(lambda r: share(r, 'fully_right', '8')),
                     'any_colour': over_builds(lambda r: share(r, 'place_any_colour', '4')),
                     'any_close': over_builds(lambda r: share(r, 'place_any_colour', '8')),
                     'any_stud': over_builds(lambda r: share(r, 'place_any_colour', '20')),
                     'steps_before': over_builds(steps_before),
                     'cost': cost, 'cost_list': cost_list, 'runs': len(mine), 'best_runs': best_runs})
    return rows


def same_mean(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def rank(rows):
    """Rows by best, best first, with `rank` (competition ranking), `label` ('3' or '=3'), `tied` and `next_rank`. Models whose
    `best` values are math.isclose share the rank (the first of the group is the anchor; only it is compared)."""
    ordered = sorted(rows, key=lambda row: -row['best'])
    out = []
    start = 0
    while start < len(ordered):
        anchor = ordered[start]
        end = start + 1
        while end < len(ordered) and same_mean(anchor['best'], ordered[end]['best']):
            end += 1
        position, size = start + 1, end - start
        for row in ordered[start:end]:
            out.append({**row, 'rank': position, 'tied': size > 1, 'label': f'={position}' if size > 1 else str(position),
                        'next_rank': position + size})
        start = end
    return out


def random_line(builds, build_id=None):
    """The share of pieces fully right by guessing: the mean of random_baseline / pieces over the builds (or one build)."""
    chosen = [b for b in builds if build_id in (None, b['build_id'])]
    if not chosen:
        raise ValueError(f'unknown build_id {build_id!r}')
    return mean(b['random_baseline'] / b['pieces'] for b in chosen)


def single_models(builds, runs):
    """The AI models with exactly one scored run on every build. Empty when every model is single-run (then there is one group)."""
    per_pair = {}
    for run in runs:
        key = (run['model_name'], run['build_id'])
        per_pair[key] = per_pair.get(key, 0) + 1
    names = {run['model_name'] for run in runs}
    single = {name for name in names if all(per_pair.get((name, b['build_id']), 0) == 1 for b in builds)}
    return set() if single == names else single


def grouped_rank(builds, runs, build_id=None):
    """(main, single): the ranked rows of the AI models with 2 or more runs on some build, and of those with one run of each build.
    Each group is ranked on its own."""
    rows = standings(builds, runs, build_id)
    single = single_models(builds, runs)
    return rank([r for r in rows if r['model'] not in single]), rank([r for r in rows if r['model'] in single])


SINGLE_TITLE = 'One run of each build'
SINGLE_SUFFIX = ' among the AI models with one run of each build'
SINGLE_NOTE = 'One run of each build: these AI models ran once per build, so they had fewer chances. They are ranked on their own.'


# ---------------------------------------------------------------- markup

def pct(value):
    return f'{value * 100:.0f}%'


def img(src, alt, base='img/'):
    return f'<img src="{base}{e(src)}" alt="{e(alt)}" loading="lazy" decoding="async">'


def ordinal(n):
    suffix = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f'{n}{suffix}'


def join_list(items):
    items = list(items)
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


NUMBER_WORDS = {2: 'two', 3: 'three', 4: 'four', 5: 'five', 6: 'six', 7: 'seven', 8: 'eight', 9: 'nine', 10: 'ten'}


def runs_of(runs, model, build_id):
    """The runs of one AI model on one build, in run order: the trailing number of run_id as an integer, then run_id."""
    def order(r):
        run_id = str(r.get('run_id', ''))
        found = re.search(r'-(\d+)$', run_id)
        return (int(found.group(1)) if found else 0, run_id)
    return sorted((r for r in runs if r['model_name'] == model and r['build_id'] == build_id), key=order)


def run_count(run, key='4'):
    return run['fully_right'][key]


def range_text(values):
    values = list(values)
    return str(min(values)) if min(values) == max(values) else f'{min(values)} to {max(values)}'


def cell_strip(cells):
    """One square per piece: F filled, C outlined, X hatched."""
    fully, colour = cells.count('F'), cells.count('C')
    label = f'{fully} fully right, {colour} wrong colour, {len(cells) - fully - colour} wrong place or left out'
    squares = ''.join(f'<i class="{ {"F": "f", "C": "c"}.get(k, "x") }"></i>' for k in cells)
    return f'<span class="bt-cells" role="img" aria-label="{e(label)}">{squares}</span>'


def metric_rank(rows, key, row):
    """The rank on one metric, in the table's form: '3', or '=3' when another model is tied on it."""
    position = 1 + sum(1 for other in rows if other[key] > row[key] and not same_mean(other[key], row[key]))
    tied = any(other is not row and same_mean(other[key], row[key]) for other in rows)
    return f'={position}' if tied else str(position)


def date_text(iso):
    year, month, day = (int(part) for part in iso.split('-'))
    return f'{day} {MONTHS[month - 1]} {year}'


def dates_text(isos):
    """The distinct dates, oldest first; a month and year (or a year) that all share is written once."""
    days = sorted(set(isos))
    full = [date_text(iso) for iso in days]
    if len({iso[:7] for iso in days}) == 1:
        shared = full[0].split(' ', 1)[1]
    elif len({iso[:4] for iso in days}) == 1:
        shared = days[0][:4]
    else:
        return join_list(full)
    return f'{join_list(text.removesuffix(" " + shared) for text in full)} {shared}'


def via_models(runs):
    """The AI models with a run through a subscription, in the order of their first such run in `runs`."""
    return unique(run['model_name'] for run in runs if run.get('via') == 'subscription')


def in_rank_order(runs, ranked):
    """The runs sorted by the place of their AI model in the ranked rows."""
    order = [row['model'] for row in ranked]
    return sorted(runs, key=lambda run: order.index(run['model_name']))


def via_sentence(names):
    """Which AI models ran through a subscription, or '' for none. The names are used as given: HTML callers escape them."""
    return f'{join_list(names)} ran through a Claude subscription, not through the API like the other AI models.' if names else ''


SEEN_NOTE = 'The builds are on a public website, so an AI model may have seen them before the test.'


def average_text(builds):
    """What a score over several builds is: each build's share counts the same, so it is not a share of all the pieces."""
    return '' if len(builds) == 1 else f' on average over the {NUMBER_WORDS.get(len(builds), len(builds))} builds'


def best_runs_text(row, builds):
    """'156 of 161 pieces on House 1 and 25 of 26 on Car 2': the counts behind a row's score."""
    parts = [(run_count(row['best_runs'][b['build_id']]), b) for b in builds if b['build_id'] in row['best_runs']]
    return join_list(f'{n} of {b["pieces"]}{" pieces" if i == 0 else ""} on {b["name"]}' for i, (n, b) in enumerate(parts))


def via_limit_text(runs):
    """That the answer limit did not apply to the subscription runs, with their longest answer (rounded up) when every run has its count."""
    tokens = [run.get('tokens_out') for run in runs if run.get('via') == 'subscription']
    text = 'our limit of 100,000 tokens per answer did not apply there'
    if tokens and all(is_number(n) for n in tokens):
        text += f'; none of these runs passed {math.ceil(max(tokens) / 1000) * 1000:,}'
    return text + '.'


def cost_text(cost):
    return e(cost) if isinstance(cost, str) else f'${cost:.2f}'


def table(builds, runs, build_id, up, only=None, mark=None, label='Results table', score_first=False):
    """The results table. `only` limits it to some AI models (an excerpt), `mark` marks one model's row, `score_first` puts the column
    "Fully right" before the bars."""
    main, single = grouped_rank(builds, runs, build_id)
    rnd = random_line(builds, build_id)

    def rows_html(rows):
        body = ''
        for row in rows:
            if only is not None and row['model'] not in only:
                continue
            body += one_row(row)
        return body

    def one_row(row):
        bar = (f'<div class="bt-bar" style="--m:{row["best"] * 100:.2f}%;--r:{rnd * 100:.2f}%">'
               '<span class="bt-fill"></span><span class="bt-rand"></span></div>')
        me = ' class="bt-me" aria-current="true"' if row['model'] == mark else ''
        cells = [f'<td class="bt-barcell">{bar}</td>', f'<td class="mono bt-main">{pct(row["best"])}</td>']
        return (f'<tr{me}><td class="bt-rank mono">{e(row["label"])}</td>'
                f'<th scope="row"><a href="{up}build-test/{e(row["slug"])}/">{logo(row["provider"], up[3:])}{e(row["model"])}</a><span class="bt-prov">{e(provider_name(row["provider"]))}</span></th>'
                f'{"".join(reversed(cells) if score_first else cells)}<td class="mono">{pct(row["within_one_stud"])}</td>'
                f'<td class="mono">{pct(row["any_colour"])}</td>'
                f'<td class="mono">{row["steps_before"]:.1f}</td><td class="mono">{cost_text(row["cost"])}</td></tr>')

    body = rows_html(main)
    single_body = rows_html(single)
    heads = [f'<th scope="col" class="bt-barhead">Share of the pieces, 0 to 100%<span class="bt-randkey">Random guessing {rnd * 100:.1f}%</span></th>',
             '<th scope="col">Fully right</th>']
    head = ('<tr><th scope="col">Rank</th><th scope="col">AI model</th>'
            f'{"".join(reversed(heads) if score_first else heads)}<th scope="col">Within one stud</th>'
            '<th scope="col">Right place, any colour</th><th scope="col">Steps before first mistake</th><th scope="col">Cost per run</th></tr>')
    return (f'<div class="bt-scroll" tabindex="0" role="region" aria-label="{e(label)}"><table class="bt-table"><thead>{head}</thead>'
            f'{f"<tbody>{body}</tbody>" if body else ""}'
            + (f'<tbody class="bt-single"><tr class="bt-group"><th scope="rowgroup" colspan="8">{SINGLE_TITLE}</th></tr>{single_body}</tbody>'
               if single_body else '')
            + '</table></div>'), main, single


LABEL_HEIGHT, LABEL_CHAR_WIDTH = 14, 7.0     # the dot label's line height and its estimated width per character, at 12px
DOT_CLEARANCE = 7                               # half the box around a dot that no label may cover


def place_labels(dots, width, top=0, bottom=None):
    """Positions for the dot labels of the cost chart, so that no two labels overlap. `dots` is a list of (x, y, name); the result is a
    list in the same order of {'anchor', 'x', 'y', 'box'} (box = left, top, right, bottom) or None when the label was dropped. A label goes
    in order of y, to the right of its dot (to the left near the right edge); when it would overlap a placed label it tries the other
    side, then up to three steps of one line down and up (labels also keep clear of every dot); a label that still does not fit is dropped (the dot stays, with its title)."""
    result = [None] * len(dots)
    boxes = [(x - DOT_CLEARANCE, y - DOT_CLEARANCE, x + DOT_CLEARANCE, y + DOT_CLEARANCE) for x, y, _ in dots]   # no label over a dot
    for index in sorted(range(len(dots)), key=lambda i: (dots[i][1], dots[i][0])):
        x, y, name = dots[index]
        text_width = len(name) * LABEL_CHAR_WIDTH
        first = 'end' if x > width * 0.7 else 'start'
        other = 'start' if first == 'end' else 'end'
        tries = [(first, 0), (other, 0)]
        for step in (1, 2, 3):
            tries += [(side, shift * step * LABEL_HEIGHT) for side in (first, other) for shift in (1, -1)]
        for side, shift in tries:
            text_x = x + (10 if side == 'start' else -10)
            text_y = y + 4 + shift
            box = (text_x if side == 'start' else text_x - text_width, text_y - 11,
                   text_x + text_width if side == 'start' else text_x, text_y + 3)
            if box[0] < 0 or box[2] > width or box[1] < top or (bottom is not None and box[3] > bottom):   # inside the plot area
                continue
            if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in boxes):
                continue
            boxes.append(box)
            result[index] = {'anchor': side, 'x': text_x, 'y': text_y, 'box': box}
            break
    return result


def cost_chart(rows):
    """An inline SVG scatter: x = cost per run (log scale), y = fully right. Only models with a usd cost > 0 are drawn."""
    points = [row for row in rows if not isinstance(row['cost'], str) and row['cost'] > 0]
    if not points:
        return ''
    width, height, left, right, top, bottom = 640, 360, 56, 24, 16, 44
    lo, hi = min(p['cost'] for p in points) / 1.6, max(p['cost'] for p in points) * 1.6
    span = math.log(hi) - math.log(lo)
    x_of = lambda cost: left + (math.log(cost) - math.log(lo)) / span * (width - left - right)
    y_of = lambda value: top + (1 - value) * (height - top - bottom)
    ticks = [m * 10.0 ** k for k in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1) for m in (1, 2, 5) if lo <= m * 10.0 ** k <= hi]
    parts = [f'<svg class="bt-chart" viewBox="0 0 {width} {height}" role="img" '
             'aria-label="Cost per run and score: one dot per AI model, cost on a log scale, share of pieces fully right">']
    for step in (0, .25, .5, .75, 1):
        parts.append(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y_of(step):.1f}" y2="{y_of(step):.1f}"/>'
                     f'<text class="tick" x="{left - 8}" y="{y_of(step) + 4:.1f}" text-anchor="end">{step * 100:.0f}%</text>')
    for tick in ticks:
        label = f'${tick:.2f}' if tick >= 0.01 else f'${tick:g}'
        parts.append(f'<line class="grid" x1="{x_of(tick):.1f}" x2="{x_of(tick):.1f}" y1="{top}" y2="{height - bottom}"/>'
                     f'<text class="tick" x="{x_of(tick):.1f}" y="{height - bottom + 18}" text-anchor="middle">{label}</text>')
    parts.append(f'<text class="axis" x="{(left + width - right) / 2:.0f}" y="{height - 6}" text-anchor="middle">Cost per run (log scale)</text>')
    spots = [(x_of(p['cost']), y_of(p['best'])) for p in points]
    placed = place_labels([(x, y, p['model']) for (x, y), p in zip(spots, points)], width, 0, height - bottom)
    for (x, y), p, spot in zip(spots, points, placed):
        label = ''
        if spot is not None:
            anchor, text_x, text_y = spot['anchor'], spot['x'], spot['y']
            label = f'<text class="dotlabel" x="{text_x:.1f}" y="{text_y:.1f}" text-anchor="{anchor}">{e(p["model"])}</text>'
        parts.append(f'<g><title>{e(p["model"])}: {cost_text(p["cost"])}, {pct(p["best"])}</title><circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="6"/>{label}</g>')
    parts.append('</svg>')
    return ''.join(parts)


def join_and(items):
    return ' and '.join(items)


def unique(values):
    return list(dict.fromkeys(values))


def files_credit(names, link=BOTBB):
    """The sentence on who made the files. `names` and `link` are HTML: the caller escapes the names."""
    return f'Files by {names}, with the permission of {link}.'


def credits(builds, runs=None, owned='The names and logos'):
    """The credits of the builds, parts, code and logos; `owned` starts the sentence on who owns the names."""
    names = join_and(e(b['name']) for b in builds)
    sources = join_and(e(re.sub(r',\s*pages?\b.*$', '', s)) for s in unique(b['source'] for b in builds))
    designers = join_and(e(d) for d in unique(b['designer'] for b in builds))
    urls = unique(b['moc_url'] for b in builds)
    if len(urls) == 1:
        links = f'<a class="link" href="{e(urls[0])}">See {names} on their page.</a>'
    else:
        links = ' '.join(f'<a class="link" href="{e(b["moc_url"])}">See {e(b["name"])} on their page.</a>' for b in builds)
    verb = 'was' if len(builds) == 1 else 'were'
    logos = (f'<p class="small">Provider logos: Lobe Icons (MIT). {owned} belong to their owners.</p>'
             if any_logo(runs) else '')
    return (f'<p class="small">Our test builds, {names} from {sources}, {verb} kindly provided by {BOTBB}, '
            f'home of free building instructions for the LEGO models that once came only as pictures. Files by {designers}. {links}</p>'
            f'<p class="small">Part shapes: the LDraw parts library, <a class="link" href="{LDRAW_URL}">LDraw.org</a></p>'
            f'<p class="small">The test code is in a public repository. <a class="link" href="{REPO_URL}">See the code on GitHub</a></p>'
            f'{logos}')


def not_shown_html(rows):
    """The "Not shown" line: the models without a dot in the cost chart, grouped by the reason."""
    reasons = {}
    for r in rows:
        cost = r['cost']
        if cost in ('subscription', 'free'):
            reason = 'subscription or free, no cost per run'
        elif cost == 'unknown':
            reason = 'cost not known'
        elif cost == 'mixed':
            reason = 'cost kinds differ between runs'
        elif not isinstance(cost, str) and cost <= 0:
            reason = 'no cost'
        else:
            continue
        reasons.setdefault(reason, []).append(r['model'])
    if not reasons:
        return ''
    return '<p class="small">' + ' '.join(f'Not shown: {join_and(e(n) for n in names)} ({reason}).' for reason, names in reasons.items()) + '</p>'


def dropped_html(dropped, builds):
    """The "Also tried, not shown" line; only for exactly two builds, the only count its wording is approved for."""
    if not dropped or len(builds) != 2:
        return ''
    return (f'<p class="small">Also tried, not shown: {join_list(e(n) for n in dropped)}. '
            'They gave a finished answer on only one of the two builds.</p>')


def batch_state(runs):
    """'all', 'some' or None: how many runs have price_basis "batch"."""
    batch = sum(1 for r in runs if r.get('price_basis') == 'batch')
    return None if not batch else 'all' if batch == len(runs) else 'some'


def body_html(builds, runs, sample, up, dropped=(), matches=(), data=None):
    """The body of the main page. `matches` are the shown matches, newest first; `data` is the result of build_off_site.load_matches,
    whose `next` is announced while fewer than two matches are shown."""
    from scripts import build_off_site
    rows_all = standings(builds, runs)
    n_models, n_builds = len(rows_all), len(builds)
    single_names = single_models(builds, runs)
    per_pair = {}
    for run in runs:
        key = (run['model_name'], run['build_id'])
        per_pair[key] = per_pair.get(key, 0) + 1
    pair_counts = [per_pair.get((r['model'], b['build_id']), 0) for r in rows_all for b in builds]
    min_runs, max_runs = min(pair_counts), max(pair_counts)
    n_runs = str(min_runs) if min_runs == max_runs else f'{min_runs} to {max_runs}'
    run_date = dates_text(run['run_date'] for run in runs)
    first = builds[0]

    all_table, ranked, all_single = table(builds, runs, None, up, score_first=True)
    shown = ranked + all_single
    views = f'<section class="bt-view" id="all" aria-label="All builds">{all_table}</section>'
    for build in builds:
        build_table, build_ranked, build_single = table(builds, runs, build['build_id'], up, score_first=True)
        shown += build_ranked + build_single
        views += f'<section class="bt-view" id="{e(build["build_id"])}" aria-label="{e(build["name"])}">{build_table}</section>'
    tabs = '<a href="#all">All builds</a>' + ''.join(f'<a href="#{e(b["build_id"])}">{e(b["name"])}</a>' for b in builds)
    rnd = random_line(builds)
    tie_note = ''
    first_tie = next((r for r in shown if r['tied']), None)
    if first_tie:
        tie_note = (f'<p class="small"><span class="mono">{e(first_tie["label"])}</span> '
                    f'Tied: the best runs are the same. The next rank is {first_tie["next_rank"]}.</p>')
    overall = rank(ranked + all_single)     # the headline compares every shown model, both groups together
    top, bottom = overall[0], overall[-1]
    best_note = ' '.join(f'Best runs of {e(row["model"])}: {e(best_runs_text(row, builds))}.' for row in overall if row['rank'] == 1)
    via_names = [e(name) for name in via_models(in_rank_order(runs, overall))]
    via_note = via_fair = no_price = ''
    if via_names:
        no_price = (f'{join_list(via_names)} ran through a Claude subscription, so {"its" if len(via_names) == 1 else "their"} runs have no price. ')
        via_note = f'<p class="small">{via_sentence(via_names)}</p>'
        via_fair = (f'<li>{via_sentence(via_names)} {"It" if len(via_names) == 1 else "They"} got the same pieces, pictures and rules, and no tools. '
                    'Claude Code adds a short text of its own to each run, and ' + via_limit_text(runs) + '</li>')

    single_note = f'<p class="small">{SINGLE_NOTE}</p>' if single_names else ''
    rows_html = picture_rows(builds, runs, overall) + ('<p class="small">The best run of each AI model. The number is the count of pieces '
                                                       'that are fully right.</p>')
    if has_model_3d(builds, runs):
        rows_html += "<p class=\"small\">Every run is on the AI model's page, in 3D where it placed bricks.</p>"
    best_shown = [r for b in builds for row in overall if (r := best_run(runs, row['model'], b['build_id'])) is not None]
    dialog = dialog_3d_html(has_marks_3d(best_shown)) + open_3d('') if has_model_3d(builds, best_shown) else ''
    same = f'{NUMBER_WORDS[n_builds] if n_builds < 10 else n_builds} LEGO models' if n_builds > 1 else 'LEGO model'
    scored_caption = ''
    has_scored_picture = bool((first.get('pictures') or {}).get('scored'))
    scored_run = next((r for r in runs if has_scored_picture and first.get('scored_run_id') and r.get('run_id') == first['scored_run_id']
                       and r['build_id'] == first['build_id']), None)
    if scored_run is not None:
        number = runs_of(runs, scored_run['model_name'], scored_run['build_id']).index(scored_run) + 1
        scored_caption = (f'<p class="small bt-scored">{e(scored_run["model_name"])}, run {number}: {run_count(scored_run)} of '
                          f'{e(first["pieces"])} fully right.</p>')
    badge = '<p><span class="pill plain">Sample data</span></p>' if sample else ''
    parts = []
    for p in first.get('parts') or []:
        part_alt = p['name'] + ', ' + p['colour'] + ': the part'
        parts.append(f'<figure class="bt-part">{img(p["picture"], part_alt)}'
                     f'<figcaption class="small">{e(p["count"])} × {e(p["name"])}, {e(p["colour"])}</figcaption></figure>')
    parts_grid = f'<div class="bt-parts">{"".join(parts[:FIRST_PARTS])}</div>'
    if len(parts) > FIRST_PARTS:
        parts_grid += build_off_site.disclosure('a-res a-all', f'Show all {len(parts)} kinds of piece', 'Show fewer',
                                                f'<div class="bt-parts">{"".join(parts[FIRST_PARTS:])}</div>')
    first_pictures = first.get('pictures') or {}
    model_img = img(first_pictures['model'], first['name'] + ': the finished model') if first_pictures.get('model') else ''
    scored_img = img(first_pictures['scored'], first['name'] + ': what gets scored') if first_pictures.get('scored') else ''
    chart = cost_chart(rows_all)
    chart_note = '<p class="small">One dot per AI model. The higher, the better it builds. The further left, the cheaper it is.</p>' if chart else ''
    not_shown_text = not_shown_html(rows_all) + dropped_html(dropped, builds)
    one_date = all(len({r['run_date'] for r in runs if r['model_name'] == row['model']}) == 1 for row in rows_all)
    tested = 'Each AI model was tested on one date' if one_date else f'The runs are from {e(run_date)}'
    batch = batch_state(runs)
    batch_note = ''
    batch_fair = ''
    if batch:
        priced = [r for r in rows_all if not isinstance(r['cost'], str)]
        if priced and all(r['cost_list'] for r in priced):
            batch_note = ('<p class="small">Cost per run at each AI model\'s normal price. Some runs went through batch processing, '
                          'which costs about half; that changes the cost, not the score.</p>')
        else:
            batch_note = (f'<p class="small">Cost per run at batch prices: {batch} runs went through Anthropic\'s batch processing, '
                                                'which charges half the list price. A live call costs about twice as much.</p>')
        batch_fair = (f'<li>{batch.capitalize()} runs used batch processing. It lowers the cost, not the score: '
                      'same model, same request, same effort.</li>')
    sizes = join_and(str(n) for n in sorted(b['pieces'] for b in builds))

    results = f'''<div class="a-sec lit" id="results"><div>
<div><h2 class="a-h">Can AI build sets?</h2>
<p class="a-sub">The league table of our test: {n_models} AI models got the building instructions of the same {same}. The best one gets {pct(top["best"])} of the pieces right{" on average" if n_builds > 1 else ""}, the last one {pct(bottom["best"])}.</p>
<p class="a-credit">{best_note} {SEEN_NOTE}</p>
<p class="a-credit">{no_price}This is our own unscientific test, not an official eval.</p></div>
<div class="bt-wrap"><nav class="bt-tabs" aria-label="Builds">{tabs}</nav><div class="bt-views">{views}</div></div>
<div class="bt-notes">
<p class="small">Random guessing: {rnd * 100:.1f}% of the pieces fully right when each step's pieces are put at random places. It has no rank.</p>
{tie_note}
{single_note}
<p class="small">The best run of each AI model counts, build by build, every build counting the same. AI models had {n_runs} runs of each build; more runs give more chances. Each AI model's page shows all its runs. Within one stud: the place may be off by up to one stud; it does not count for the rank.</p>
{via_note}
</div>
</div></div>
'''
    every_build = build_off_site.section(
        '', 'Every build', "The model from the instructions first, then each AI model's best run.",
        f'''{rows_html}
<div class="btns"><a class="btn primary" href="all/">All builds</a><a class="btn" href="#how">How it works</a><a class="btn" href="{REPO_URL}">Code on GitHub</a></div>
{build_off_site.credit(*builds, voice=False)}''')
    earlier = build_off_site.earlier(matches)
    if len(matches) < 3:
        following = build_off_site.next_block(data, '') if data and len(matches) < 2 else ''
        middle = results + every_build + earlier + following
    else:
        middle = earlier + results + every_build

    return f'''<div class="site">
{build_off_site.hero_main(matches, extra=badge)}
{build_off_site.demo_strip(up)}
{middle}
{build_off_site.how_block()}
<div class="a-sec a-more"><div><h2 class="a-h">The full test</h2></div></div>

<div class="sec alt" id="how"><div class="inner">
<div class="head"><span class="label">How the test works</span><h2>One box, the whole booklet, one answer</h2>
<p class="lede">Every AI model gets the same pieces, the same pictures and the same rules.</p>
<p>Each AI model got a box of bricks, a picture of the finished model and the instructions. Each answered once per run, with every piece. We counted how many pieces ended up in exactly the right place.</p>
<p class="small bt-counts"><span class="mono">{n_models}</span> AI models · <span class="mono">{n_builds}</span> builds · <span class="mono">{n_runs}</span> runs of each build · Run on {e(run_date)}</p></div>
<div class="grid g2 bt-steps">
<div class="card"><span class="n mono">1</span><h3>It gets the box</h3><p class="small">The AI model sees exactly the pieces the build needs: how many, which colour, which size.</p>{parts_grid}</div>
<div class="card"><span class="n mono">2</span><h3>It sees the whole build</h3><p class="small">A picture of the finished model and every step of the instructions, all at once.</p>{model_img}</div>
<div class="card"><span class="n mono">3</span><h3>It answers once</h3><p class="small">The AI model names every piece, its place and its turn, step by step, in one answer. The test program builds it.</p>
<dl class="bt-example"><div><dt>Piece</dt><dd>Brick 2 × 4, white</dd></div><div><dt>Place</dt><dd>On the red layer, 1 stud across, 2 studs back</dd></div><div><dt>Turn</dt><dd>A quarter turn</dd></div></dl></div>
<div class="card"><span class="n mono">4</span><h3>No feedback</h3><p class="small">It gets no tools and no picture of its own build. What it says is what gets scored.</p>{scored_img}{scored_caption}</div>
</div></div></div>

<div class="sec"><div class="inner">
<div class="head"><span class="label">How we score it</span><h2>A piece counts only if shape, colour, place and turn all match</h2></div>
<div class="grid g3">
<div class="card"><h3>Pieces fully right</h3><p class="small">This score ranks the list. The place may be off by a fifth of a stud (4 LDraw units). Two looser counts are shown beside it and never ranked: close (8 units) and within one stud (20 units).</p></div>
<div class="card"><h3>Right place, any colour</h3><p class="small">As above, but the colour may be wrong. Colours are hard to tell apart in print.</p></div>
<div class="card"><h3>Steps before the first mistake</h3><p class="small">The steps from the start in which every piece is fully right.</p></div>
</div>
<p class="small">Before counting, the whole build is moved and turned in quarter turns to its best fit. A build in the wrong corner of the table loses nothing.</p>
</div></div>

<div class="sec alt"><div class="inner">
<div class="grid g2">
<div class="card"><h2>What the test does not show</h2><ul class="bt-list">
<li>Whether an AI model can design something new. It only follows instructions.</li>
<li>How it does on large builds. Ours have {e(sizes)} pieces.</li>
<li>A lasting ranking. {tested}, and AI models change.</li></ul></div>
<div class="card"><h2>How we keep it fair</h2><ul class="bt-list">
<li>The best of {n_runs} runs of each build counts. Each AI model's page shows every run.</li>
<li>The same pieces, pictures and rules for every AI model.</li>
{batch_fair}{via_fair}</ul></div>
</div></div></div>

<div class="sec"><div class="inner">
<div class="head"><span class="label">Cost</span><h2>Cost per run and score</h2></div>
{chart}
{chart_note}
{batch_note}
{not_shown_text}
</div></div>

{job_behind(builds, up, runs, owned="The AI models' names and logos")}
<div class="sec"><div class="inner">
{own_set(up)}
</div></div>
{dialog}
</div>'''


def own_set(up):
    """The block at the end of the main page that leads to the app: what the same kind of 3D view does for a visitor's own sets."""
    from scripts import build_site
    castle = f'{up}demo/collection/item/5/'      # Black Monarch's Castle, 6085-1 (tests/test_demo_real.py keeps the number)
    shot = build_site.picture('build-test-castle-missing', "Black Monarch's Castle in Brick Work: the castle is pale, its missing pieces are in colour.", up,
                              dark=True)
    return f'''<div class="band bt-own" id="your-set">
<div class="band-left"><span class="label">Brick Work</span><h2>What is your own set missing?</h2>
<p>Brick Work is a free, self-hosted app for your brick collection. It shows which pieces your sets are missing. When LDraw.org has a 3D model of a set, the app shows your copy in 3D: the missing pieces in colour, the rest pale.</p>
<div class="btns"><a class="btn primary" href="{castle}">See what this castle is missing</a><a class="link" href="{up}install/">Install it</a></div>
<p class="small">Opens the demo: nothing to install, no account. Switch on Missing 4.</p></div>
<div class="band-pic"><a class="shot" href="{castle}">{shot}</a><p class="small muted"><a class="link" href="{OMR_CASTLE_URL}">Model</a>: Stefan Frenz, <a class="link" href="{CC_BY_URL}">CC BY 2.0</a>. Parts: <a class="link" href="{LDRAW_URL}">LDraw.org</a></p></div>
</div>'''


def job_behind(builds, up, runs=None, owned='The names and logos'):
    """The foot block of every build test page: the job behind the test, the demo link and the credits (`owned` is that of credits)."""
    demo = f'{up}demo/collection/sets/'
    return f'''<div class="sec"><div class="inner">
<div class="head"><span class="label">About</span><h2>The job behind the test</h2></div>
<p>Many sets on a collector's shelf have paper instructions but no 3D model. This test asks whether AI could make one from the pictures.</p>
<h3>Brick Work does not build models.</h3>
<p>It is a free, self-hosted workbench for the bricks you already own: check sets, find missing parts, know where they are stored.</p>
<div class="btns"><a class="btn primary" href="{demo}">Open the Brick Work demo</a><a class="link" href="{up}install/">Install it</a></div>
<div class="bt-credits">{credits(builds, runs, owned)}</div>
</div></div>'''


def best_parts(ranked):
    """(label, names, percent text) of the top rank: 'Best', 'A', '80%' or 'Joint best', 'A and B', '80% and 78%'."""
    top = [r for r in ranked if r['rank'] == 1]
    if len(top) == 1:
        return 'Best', top[0]['model'], pct(top[0]['best'])
    return 'Joint best', join_list(r['model'] for r in top), join_list(pct(r['best']) for r in top)


def llms_section(folder):
    """The "Can AI build sets?" section of /llms.txt from the data in folder, or '' when there is no data."""
    folder = Path(folder)
    if not (folder / 'builds.json').is_file():
        return ''
    builds, runs = load(folder)
    main, single = grouped_rank(builds, runs)
    counts = [len(runs_of(runs, r['model'], b['build_id'])) for r in main + single for b in builds]
    overall = rank(main + single)
    label, names, percent = best_parts(overall)
    via = via_sentence(via_models(in_rank_order(runs, overall)))
    return (f'\n## Can AI build sets?\n\n{len(main) + len(single)} AI models built {join_list(b["name"] for b in builds)} from the instructions, '
            f'{range_text(counts)} runs of each build, the best run counting, one answer each, scored by the share of pieces fully right (shape, colour, place and turn). '
            f'{label}: {names} with {percent}{average_text(builds)}. {SEEN_NOTE} {via + " " if via else ""}Random guessing: {random_line(builds) * 100:.1f}%. '
            'Brick Work does not build models; the test shows whether AI could. Page: {site}build-test/\n')


def picture_rows(builds, runs, models):
    """One row per build: the instructions, then the best run's picture of each AI model, and a caption box."""
    out = ''
    for b in builds:
        cells = (f'<figure class="bt-fig bt-ref">{img(b["picture"], b["name"] + ": the instructions")}'
                 f'<figcaption><b>The instructions</b><span class="mono">{e(b["pieces"])} pieces</span>{instructions_button(b, "")}</figcaption></figure>')
        for row in models:
            mine = runs_of(runs, row['model'], b['build_id'])
            first_run = best_run(runs, row['model'], b['build_id'])
            if first_run is None:
                continue
            name = f'<a href="{e(row["slug"])}/">{logo(row["provider"], "")}{e(row["model"])}</a>'
            count = f'<span class="mono">{run_count(first_run)} of {e(b["pieces"])}</span>'
            number = mine.index(first_run) + 1
            button = run_button(b, first_run, row['model'], number, '')
            if first_run.get('picture'):
                alt = f'{row["model"]}, {b["name"]}, run {number}: what it built'
                cells += (f'<figure class="bt-fig bt-ai">{img(first_run["picture"], alt)}'
                          f'<figcaption>{name}{count}{button}</figcaption></figure>')
            else:
                cells += f'<div class="card bt-plain bt-ai">{name}{count}{button}</div>'
        out += (f'<div class="bt-build"><div class="bt-row" tabindex="0" role="group" aria-label="{e(b["name"])}">{cells}</div>'
                f'<div class="note-box bt-capt">{e(b["name"])}, files by {e(b["designer"])}. {e(b["pieces"])} pieces in {e(b["steps"])} steps.</div></div>')
    return f'<div class="bt-rows">{out}</div>'


# ---------------------------------------------------------------- 3D (the "Turn in 3D" dialog of the main page and the AI model pages)

CUBE_ICON = ('<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" '
             'aria-hidden="true"><path d="M12 3 20 7.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/></svg>')
NOT_AFFILIATED = 'Brick Work is an independent project and is not affiliated with the LEGO Group. LEGO® is a trademark of the LEGO Group.'
# Placed once on the main page and per AI model page (open_3d sets the path); the viewer script is not on the page: the first click loads it (3d/build-test-3d.js).
OPEN_3D = """<script>
(function () {
  var loaded, mapped;
  function failed(button) {      // the viewer itself did not load: the dialog opens in its error state, and "Try again" asks for it once more
    var dialog = document.getElementById('bt-3d');
    document.getElementById('bt-3d-eyebrow').textContent = button.dataset['3dEyebrow'] || '';
    document.getElementById('bt-3d-title').textContent = button.dataset['3dTitle'] || '';
    document.getElementById('bt-3d-files').textContent = button.dataset['3dFiles'] || '';
    document.getElementById('bt-3d-loading').hidden = true;
    document.getElementById('bt-3d-error').hidden = false;
    var retry = document.getElementById('bt-3d-retry');
    retry.onclick = function () { retry.onclick = null; open(button); };
    if (!dialog.open) dialog.showModal();
  }
  function open(button) {
    if (!loaded) {
      if (!mapped) {
        var map = document.createElement('script');
        map.type = 'importmap';
        map.textContent = JSON.stringify({imports: {'three': '../3d/three/build/three.module.min.js', 'three/addons/': '../3d/three/examples/jsm/'}});
        document.head.appendChild(map);
        mapped = true;
      }
      loaded = import('../3d/build-test-3d.js');
      loaded.catch(function () { loaded = null; });
    }
    loaded.then(function (viewer) { viewer.open(button); }, function () { failed(button); });
  }
  document.addEventListener('click', function (event) {
    var button = event.target.closest && event.target.closest('[data-3d]');
    if (button) open(button);
  });
  var found = /^#3d-(.+)$/.exec(location.hash);
  if (found) {
    var wanted = null;
    try { wanted = document.querySelector('[data-3d-id="' + decodeURIComponent(found[1]).replace(/["\\\\]/g, '') + '"]'); } catch (error) {}
    if (wanted) open(wanted);
  }
})();
</script>"""


def open_3d(prefix):
    """The opener script for a page whose path to build-test/ is `prefix` ('' on the main page); a module specifier needs './', not a bare path."""
    return OPEN_3D.replace('../3d/', (prefix or './') + '3d/')


def model_3d_url(name, prefix):
    return prefix + '3d/' + quote(name)


def instructions_caption(build):
    source = re.sub(r',\s*pages?\b.*$', '', build['source'])
    return f'The instructions model: {build["name"]}, from {source}.'


def turn_button(key, name, eyebrow, title, caption, files, prefix, inst=None, only=False, run=None, label='Turn in 3D', cls='btn', mistakes=True,
                elevation=None):
    """The "Turn in 3D" button of one card. `files` is the designer of the build, for the dialog's credit. `prefix` is the page's path to
    build-test/. `inst` is (file name, title, caption) of the instructions model, to be shown from a run's dialog; `only` marks the instructions
    card itself. `run` is the run's data: its marks, left-out pieces and display fit go to the dialog. `label` is the visible text and `cls` the
    first class of the button. The dialog opens without the mistakes when `mistakes` is false, and at `elevation` degrees above the horizon when given."""
    attrs = (f'data-3d-id="{e(key)}" data-3d="{e(model_3d_url(name, prefix))}" data-3d-eyebrow="{e(eyebrow)}" data-3d-title="{e(title)}" '
             f'data-3d-caption="{e(caption)}" data-3d-files="{e(files)}"')
    if only:
        attrs += ' data-3d-only'
    if not mistakes:
        attrs += ' data-3d-mistakes="off"'
    if elevation is not None:
        attrs += f' data-3d-elevation="{e(elevation)}"'
    if inst is not None:
        attrs += f' data-3d-inst="{e(model_3d_url(inst[0], prefix))}" data-3d-inst-title="{e(inst[1])}" data-3d-inst-caption="{e(inst[2])}"'
    if run is not None:
        if run.get('piece_marks'):
            attrs += f' data-3d-marks="{e(run["piece_marks"])}"'
            if inst is not None and run.get('left_out_pieces'):
                attrs += f' data-3d-left="{e(",".join(str(i) for i in run["left_out_pieces"]))}"'
        if run.get('display_fit') is not None:
            attrs += f' data-3d-fit="{e(json.dumps(run["display_fit"], separators=(",", ":")))}"'
    return f'<button type="button" class="{e(cls)} bt-3d-open js-only" {attrs}>{CUBE_ICON}<span>{e(label)}</span></button>'


def instructions_button(build, prefix):
    """The button of a build's instructions model, or '' without model_3d."""
    if not build.get('model_3d'):
        return ''
    return turn_button(build['build_id'], build['model_3d'], build['name'], 'The instructions', instructions_caption(build), build['designer'], prefix,
                       only=True)


def run_button(build, run, model, number, prefix, label='Turn in 3D', cls='btn', noun=None, elevation=None):
    """The button of run `number` of an AI model on a build, or '' without model_3d. `label`, `cls` and `elevation` are those of turn_button.
    With `noun`, what the build is called in a match, the dialog keeps the result back: no score, no run number (`number` may be None) and no
    mistakes until the visitor asks for them."""
    if not run.get('model_3d'):
        return ''
    inst = (build['model_3d'], 'The instructions', instructions_caption(build)) if build.get('model_3d') else None
    if noun is None:
        title, which = f'Run {number}: {run_count(run)} of {build["pieces"]} fully right', f', run {number}'
    else:
        title, which = f'{model}, the {noun}', ''
    return turn_button(run['run_id'], run['model_3d'], build['name'], title,
                       f'Built by {model} from the instructions{which}. Brick Work does not build models.', build['designer'], prefix, inst, run=run,
                       label=label, cls=cls, mistakes=noun is None, elevation=elevation)


MISTAKES_SWITCH = ('<label class="bt-3d-switch" id="bt-3d-mswitch" hidden><input type="checkbox" role="switch" id="bt-3d-mistakes" checked><i></i>'
                   '<span>Show mistakes</span></label>')
MISTAKES_KEY = ('<ul class="bt-3d-key" id="bt-3d-key" hidden>'
                '<li><i class="x"></i><span>Wrong place, or left out. A left-out piece is see-through where it belongs.</span></li>'
                '<li><i class="c"></i><span>Right place, wrong colour</span></li>'
                '<li><i class="f"></i><span>Fully right</span></li></ul>')


def dialog_3d_html(marks=False):
    """The dialog of the page; its "Show mistakes" switch and key are on the page only when a run on it has piece_marks."""
    return (f'<dialog class="bt-3d" id="bt-3d" aria-labelledby="bt-3d-title">'
            f'<div class="bt-3d-head"><div><span class="bt-3d-eyebrow" id="bt-3d-eyebrow"></span><h2 id="bt-3d-title"></h2></div>'
            f'<button type="button" class="bt-3d-close" data-3d-close aria-label="Close">&times;</button></div>'
            f'<div class="bt-3d-main"><div class="bt-3d-stage" id="bt-3d-stage">'
            f'<div class="bt-3d-state" id="bt-3d-loading" role="status" hidden><span class="bt-3d-bar"><i id="bt-3d-fill"></i></span>'
            f'<span>Loading the 3D model</span></div>'
            f'<div class="bt-3d-state" id="bt-3d-error" role="alert" hidden><b>This 3D model could not be loaded.</b>'
            f'<button type="button" class="btn" id="bt-3d-retry">Try again</button></div>'
            f'<div class="bt-3d-tools"><button type="button" class="btn" id="bt-3d-in" aria-label="Zoom in">+</button>'
            f'<button type="button" class="btn" id="bt-3d-out" aria-label="Zoom out">&minus;</button>'
            f'<button type="button" class="btn" id="bt-3d-reset" aria-label="Reset the view">&#8634;</button>'
            f'<span class="bt-3d-hint">Drag to turn</span></div></div>'
            f'<div class="bt-3d-side">{MISTAKES_SWITCH if marks else ""}'
            f'<label class="bt-3d-switch" id="bt-3d-switch" hidden><input type="checkbox" role="switch" id="bt-3d-inst"><i></i>'
            f'<span>Show the instructions model</span></label>{MISTAKES_KEY if marks else ""}'
            f'<div class="bt-3d-info"><p id="bt-3d-caption"></p>'
            f'<p>{files_credit('<span id="bt-3d-files"></span>')} Part shapes: <a class="link" href="{LDRAW_URL}">LDraw.org</a></p>'
            f'<p class="small muted">{NOT_AFFILIATED}</p></div></div></div></dialog>')


def has_model_3d(builds, runs):
    """Whether any build or shown run has a 3D model, which is when the page gets "Turn in 3D" at all."""
    return any(b.get('model_3d') for b in builds) or any(r.get('model_3d') for r in runs)


def has_marks_3d(runs):
    """Whether any shown run with a 3D model has piece_marks, which is when its dialog gets "Show mistakes" and the key."""
    return any(r.get('model_3d') and r.get('piece_marks') for r in runs)


def _copy_three_files(dest):
    """Copy the three.js files the 3D viewers load (with LICENSE) to `dest`."""
    dest = Path(dest)
    for rel in THREE_FILES:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(THREE_DIR / rel, dest / rel)
    return dest


def copy_three(out):
    """Copy the three.js files the 3D viewers load (with LICENSE) to <out>/build-test/3d/three/."""
    return _copy_three_files(Path(out) / 'build-test' / '3d' / 'three')


def copy_3d(target, folder, builds, runs):
    """Copy the 3D models of the builds and of the shown runs and the viewer files to target/3d/. The viewer reads each model's instance table from the GLB, so the .bw.json sidecar stays out of the published site."""
    names = sorted({x['model_3d'] for x in [*builds, *runs] if x.get('model_3d')})
    if not names:
        return
    out = target / '3d'
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy(Path(folder) / 'models' / name, out / name)
    shutil.copy(VIEWER_JS, out / 'build-test-3d.js')
    shutil.copy(VIEWER_FIT_JS, out / 'build-test-3d-fit.js')
    _copy_three_files(out / 'three')


def tab_style(builds):
    """Marks the open tab: All builds when no build is targeted or #all is, else the targeted build's tab (build ids are checked in load)."""
    rules = ['.bt-wrap:not(:has(.bt-view:target)) .bt-tabs a[href="#all"]',
             '.bt-wrap:has(#all:target) .bt-tabs a[href="#all"]']
    rules += [f'.bt-wrap:has(#{b["build_id"]}:target) .bt-tabs a[href="#{b["build_id"]}"]' for b in builds]
    return '<style>' + ','.join(rules) + '{background:var(--tw-accent-soft);box-shadow:inset 0 0 0 2px var(--tw-text);font-weight:600}</style>'


CELL_KEY = ('<ul class="bt-key"><li><i class="f"></i> Fully right</li><li><i class="c"></i> Right place, wrong colour</li>'
            '<li><i class="x"></i> Wrong place, or left out</li></ul>')


def model_body(builds, runs, sample, up, model):
    """The page of one AI model: its runs build by build, its rank and the numbers behind it."""
    main, single = grouped_rank(builds, runs)
    ranked = main + single
    index = next(i for i, r in enumerate(ranked) if r['model'] == model)
    row = ranked[index]
    group = single if any(r['model'] == model for r in single) else main
    n_total, n = len(ranked), len(group)
    of_n = f'{n}{SINGLE_SUFFIX if group is single else ""}'
    of_n_models = of_n if group is single else f'{n} AI models'
    mine = [r for r in runs if r['model_name'] == model]
    each = range_text(len(runs_of(runs, model, b['build_id'])) for b in builds)
    rank_text = ('joint ' if row['tied'] else '') + ordinal(row['rank'])
    mean_text = f'Best runs of {len(mine)} scored runs: {len(builds)} builds, {each} {"run" if each == "1" else "runs"} each'
    run_shares = [share(r) for r in mine]
    best_runs = row['best_runs']
    badge = '<span class="pill plain">Sample data</span>' if sample else ''
    via_note = f'<p class="small">{via_sentence([e(model)])}</p>' if via_models(mine) else ''
    base = f'{up}build-test/'
    sections = ''
    has_3d = False
    for b in builds:
        mine_b = runs_of(runs, model, b['build_id'])
        if not mine_b:
            continue
        counts = join_list(str(run_count(r)) for r in mine_b)
        inst_button = instructions_button(b, '../')
        has_3d = has_3d or bool(inst_button)
        cards = (f'<div class="card bt-run">{img(b["picture"], b["name"] + ": the instructions", "../img/")}'
                 f'<b>The instructions</b><span class="small mono">{e(b["pieces"])} pieces, {e(b["steps"])} steps</span>{inst_button}</div>')
        for number, r in enumerate(mine_b, 1):
            picture = img(r['picture'], f'{model}, {b["name"]}, run {number}: what it built', '../img/') if r.get('picture') else ''
            if r['steps_before_first_mistake'] < b['steps']:
                mistake = f'First mistake in step {r["steps_before_first_mistake"] + 1}'
            else:
                mistake = 'No mistake'
            strip = cell_strip(r['cells']) if r.get('cells') else ''
            button = run_button(b, r, model, number, '../')
            has_3d = has_3d or bool(button)
            cards +=(f'<div class="card bt-run">{picture}<b>Run {number}: <span class="mono">{run_count(r)} of {e(b["pieces"])}</span></b>'
                      f'<span class="small">{mistake}</span>{strip}{button}</div>')
        sections += (f'<div class="sec{" alt" if sections == "" else ""}" id="{e(b["build_id"])}"><div class="inner">'
                     f'<div class="head"><h2>{e(b["name"])}: {counts} of {e(b["pieces"])} pieces fully right</h2>'
                     f'<p class="small">{e(b["source"])}, kindly provided by {BOTBB}. Files by {e(b["designer"])}. '
                     f'<a class="link" href="{e(b["moc_url"])}">See {e(b["name"])} on their page.</a></p></div>'
                     f'<div class="bt-cards">{cards}</div>'
                     f'<p class="small">One cell per piece, in building order.</p>{CELL_KEY}</div></div>')
    steps_list = join_list(str(b['steps']) for b in builds)
    stats = (
        f'<div class="card"><h3>Pieces fully right</h3><span class="bt-big mono">{pct(row["best"])}</span>'
        f'<p class="small">Rank {e(row["label"])} of {of_n}</p>'
        f'<p class="small">Lowest run {pct(min(run_shares))}, highest run {pct(max(run_shares))}</p>'
        f'<p class="small">Looser, not ranked: {pct(row["close"])} close, {pct(row["within_one_stud"])} within one stud</p></div>'
        f'<div class="card"><h3>Right place, any colour</h3><span class="bt-big mono">{pct(row["any_colour"])}</span>'
        f'<p class="small">Rank {e(metric_rank(group, "any_colour", row))} of {of_n}</p>'
        f'<p class="small">Counts a piece even if its colour is wrong</p>'
        f'<p class="small">Looser, not ranked: {pct(row["any_close"])} close, {pct(row["any_stud"])} within one stud</p></div>'
        f'<div class="card"><h3>Steps before the first mistake</h3><span class="bt-big mono">{row["steps_before"]:.1f}</span>'
        f'<p class="small">Rank {e(metric_rank(group, "steps_before", row))} of {of_n}</p>'
        f'<p class="small">The builds have {e(steps_list)} steps</p></div>')
    g_index = group.index(row)
    near = {r['model'] for r in group[max(0, g_index - 2):g_index + 3]}
    excerpt, _, _ = table(builds, runs, None, up, only=near, mark=model, label='Neighbouring ranks')
    loose = ''.join(f'<tr><th scope="row">{units} LDraw units</th>'
                    f'<td class="mono">{pct(mean(share(r, "fully_right", str(units)) for r in best_runs.values()))}</td>'
                    f'<td class="mono">{pct(mean(share(r, "place_any_colour", str(units)) for r in best_runs.values()))}</td></tr>'
                    for units in (4, 8, 20))
    per_build = ''.join(f'<tr><th scope="row">{e(b["name"])}</th><td class="mono">{e(b["pieces"])}</td>'
                        f'<td class="mono">{pct(share(best_runs[b["build_id"]]))}</td>'
                        f'<td class="mono">{pct(share(best_runs[b["build_id"]], "place_any_colour"))}</td></tr>'
                        for b in builds if b['build_id'] in best_runs)
    both = 'Both builds' if len(builds) == 2 else 'All builds'
    previous = (f'<a class="link" rel="prev" href="../{e(ranked[index - 1]["slug"])}/">Previous: {e(ranked[index - 1]["model"])}</a>'
                if index > 0 else '')
    following = (f'<a class="link" rel="next" href="../{e(ranked[index + 1]["slug"])}/">Next: {e(ranked[index + 1]["model"])}</a>'
                 if index < n_total - 1 else '')
    return f'''<div class="site">
<div class="sec"><div class="inner">
<div class="pagehead"><span class="label"><a href="{up}">Home</a> / <a href="{base}">AI Build-Off</a> / {e(model)}</span>
<h1 class="display page">{logo(row["provider"], "../", big=True)}{e(model)} put {pct(row["best"])} of the pieces fully right{average_text(builds)}</h1>
<p class="lede">{rank_text[0].upper() + rank_text[1:]} of {of_n_models}. {mean_text}. Run on {e(dates_text(r["run_date"] for r in mine))}.</p>
<p class="small">{SEEN_NOTE}</p>
{via_note}
{f'<p>{badge}</p>' if badge else ''}</div>
</div></div>
{sections}
<div class="sec"><div class="inner">
<div class="head"><h2>It ranks {rank_text} of {of_n_models}</h2><p class="small">{mean_text}, every build counting the same.</p></div>
<div class="grid g3">{stats}</div>
{excerpt}
<div class="grid g2">
<div class="bt-mini-box"><h3>With a looser place</h3><table class="bt-mini"><thead><tr><th scope="col">Place may be off by</th><th scope="col">Fully right</th><th scope="col">Any colour</th></tr></thead><tbody>{loose}</tbody></table>
<p class="small">Only the first line counts for the rank. Each figure is from the best run of each build.</p></div>
<div class="bt-mini-box"><h3>{both}</h3><table class="bt-mini"><thead><tr><th scope="col">Build</th><th scope="col">Pieces</th><th scope="col">Fully right</th><th scope="col">Any colour</th></tr></thead><tbody>{per_build}</tbody></table>
<p class="small">Each figure is from the best run of each build.</p></div>
</div>
<nav class="bt-pn" aria-label="Neighbouring ranks">{previous}{following}<a class="link" href="../#results">All {n_total} results</a></nav>
</div></div>
{job_behind(builds, up, runs)}
{dialog_3d_html(has_marks_3d(mine)) + open_3d('../') if has_3d else ''}
</div>'''


def gallery_body(builds, runs, sample, up):
    """The gallery: one row per AI model, one view per run number, shown by :target (Run 1 by default)."""
    main, single = grouped_rank(builds, runs)
    ranked = main + single
    n = len(ranked)
    n_runs = max(len(runs_of(runs, r['model'], b['build_id'])) for r in ranked for b in builds)
    badge = '<span class="pill plain">Sample data</span>' if sample else ''
    if n_runs == 1:
        tap = 'Tap a picture for the AI model\'s page.'
    else:
        tap = f'Tap a picture for all {NUMBER_WORDS.get(n_runs, n_runs)} runs.'
    top = ''.join(f'<div class="bt-gcell"><img src="../img/{e(b["picture"])}" alt="{e(b["name"])}: the instructions" loading="lazy" decoding="async">'
                  f'<b>{e(b["name"])}</b><span class="small mono">{e(b["pieces"])} pieces</span>'
                  f'<span class="small">files by {e(b["designer"])}</span></div>' for b in builds)
    views = ''
    for k in range(1, n_runs + 1):
        body = f'<div class="bt-grow bt-grow-top" style="--b:{len(builds)}"><div class="bt-gleft"><b>The instructions</b></div>{top}</div>'
        for row in ranked:
            cells = ''
            for b in builds:
                mine = runs_of(runs, row['model'], b['build_id'])
                if len(mine) < k:
                    cells += '<div class="bt-gcell"><span class="small">No run</span></div>'
                    continue
                r = mine[k - 1]
                link = f'../{e(row["slug"])}/#{e(b["build_id"])}'
                picture = (img(r['picture'], f'{row["model"]}, {b["name"]}, run {k}: what it built', '../img/') if r.get('picture')
                           else '<span class="bt-nopic small">No picture</span>')
                strip = cell_strip(r['cells']) if r.get('cells') else ''
                cells += (f'<div class="bt-gcell"><a href="{link}">{picture}</a>'
                          f'<span class="small mono">{run_count(r)} of {e(b["pieces"])}</span>{strip}</div>')
            body += (f'<div class="bt-grow bt-mrow" style="--b:{len(builds)}"><div class="bt-gleft"><a href="../{e(row["slug"])}/"><b>{logo(row["provider"], "../")}{e(row["model"])}</b></a>'
                     f'<span class="bt-big mono">{pct(row["best"])}</span>'
                     f'<span class="small">Rank {e(row["label"])}{SINGLE_SUFFIX if row in single else ""}, fully right, best of {row["runs"]} runs</span></div>{cells}</div>')
        views += f'<section class="bt-gview" id="run-{k}" aria-label="Run {k}">{body}</section>'
    tabs = ''.join(f'<a href="#run-{k}">Run {k}</a>' for k in range(1, n_runs + 1))
    return f'''<div class="site">
<div class="sec"><div class="inner">
<div class="pagehead"><span class="label"><a href="{up}">Home</a> / <a href="{up}build-test/">AI Build-Off</a> / All builds</span>
<h1 class="display page">Every build by every AI model</h1>
<p class="lede">One row per AI model, best first. Compare each picture with the instructions in the top row. {tap}</p></div>
<div class="bt-gwrap"><div class="bt-gbar"><nav class="bt-tabs" aria-label="Runs">{tabs}</nav>
<p class="small bt-counts"><span class="mono">{n}</span> AI models {badge}</p></div>
<div class="bt-gviews">{views}</div></div>
</div></div>
{job_behind(builds, up, runs)}
</div>'''


def gallery_tab_style(n_runs):
    """Marks the open run tab: Run 1 when no view is targeted, else the targeted one."""
    rules = ['.bt-gwrap:not(:has(.bt-gview:target)) .bt-tabs a[href="#run-1"]']
    rules += [f'.bt-gwrap:has(#run-{k}:target) .bt-tabs a[href="#run-{k}"]' for k in range(1, n_runs + 1)]
    return '<style>' + ','.join(rules) + '{background:var(--tw-accent-soft);box-shadow:inset 0 0 0 2px var(--tw-text);font-weight:600}</style>'


def write_match_page(target, match, data, builds, runs):
    """Write target/<slug>/index.html, the page of one shown match."""
    from scripts import build_off_site, build_site
    sides, path = match['sides'], f'build-test/{match["slug"]}/'
    dialog = dialog_3d_html(has_marks_3d(sides)) + open_3d('../') if has_model_3d([], sides) else ''
    text = build_site.page(build_off_site.match_title(match), build_off_site.match_body(match, data, builds, runs, dialog), 2,
                           current='AI Build-Off', main='marketing a-page', path=path, description=build_off_site.match_description(match),
                           head=f'<link rel="stylesheet" href="../build-off/{build_off_site.STYLESHEET}">',
                           image=f'{build_site.origin()}{build_site.site_base()}{path}{quote(match["share"])}', dark=True)
    (target / match['slug'] / 'index.html').write_text(text)


def build_test(out, folder, matches=None, preview=False):
    """Write out/build-test/ from the data in `folder` and the matches in the folder `matches` (None: no matches; a folder that does not
    exist is an error). Only matches with a video address are shown, or all of them in a `preview`."""
    from scripts import build_off_site, build_site
    if matches is not None and not Path(matches).is_dir():
        raise ValueError(f'{matches}: the match folder does not exist')
    folder, out = Path(folder), Path(out)
    builds, runs, dropped = load_full(folder)
    data = build_off_site.load_matches(matches, builds, runs)
    shown = build_off_site.published(data, preview)
    sample = bool(json.loads((folder / 'builds.json').read_text()).get('sample'))
    target = out / 'build-test'
    if target.exists():
        # Keep 3d/three/ intact when the home page build placed the shared three.js copy there first.
        for entry in target.iterdir():
            if entry.name == '3d':
                for sub in entry.iterdir():
                    if sub.name != 'three':
                        shutil.rmtree(sub) if sub.is_dir() else sub.unlink()
            else:
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    (target / 'img').mkdir(parents=True, exist_ok=True)
    build_off_site.copy_assets(target, BUILD_OFF_DIR if matches is None else matches, shown, data)
    names = {name for build in builds for name in build_pictures(build)}
    names |= {run['picture'] for run in runs if run.get('picture') is not None}
    ranked = rank(standings(builds, runs))
    main_share = f'{build_site.origin()}{build_site.site_base()}build-test/build-off/{build_off_site.SHARE}'   # of the main page and the gallery
    expected = [f'share-{row["slug"]}.png' for row in ranked]
    shares = {name: f'{build_site.origin()}{build_site.site_base()}build-test/img/{name}'
              for name in sorted(current_share_pictures(folder, expected))}
    names |= set(shares)
    for name in sorted(names):
        shutil.copy(folder / 'img' / name, target / 'img' / name)
    copy_3d(target, folder, builds, runs)
    stems = sorted({provider_logo(run.get('provider')) for run in runs} - {None})
    if stems:
        (target / 'logos').mkdir()
        for stem in stems:
            shutil.copy(LOGO_DIR / f'{stem}.svg', target / 'logos' / f'{stem}.svg')
    n_models = len({run['model_name'] for run in runs})
    description = build_off_site.main_description(n_models) if shown else DESCRIPTION.format(n=n_models, b=len(builds))
    text = build_site.page('AI Build-Off: can AI build LEGO sets from the instructions?', body_html(builds, runs, sample, '../', dropped, shown, data), 1,
                           current='AI Build-Off', main='marketing a-page', path='build-test/', description=description,
                           head=f'<link rel="stylesheet" href="build-off/{build_off_site.STYLESHEET}">' + tab_style(builds),
                           image=main_share, dark=True, suffix=False)
    (target / 'index.html').write_text(text)
    for match in shown:
        write_match_page(target, match, data, builds, runs)
    for row in ranked:
        (target / row['slug']).mkdir()
        text = build_site.page(f'{row["model"]} in the build test', model_body(builds, runs, sample, '../../', row['model']), 2,
                               current='AI Build-Off', main='marketing', path=f'build-test/{row["slug"]}/',
                               description=f'{row["model"]} put {pct(row["best"])} of the pieces fully right{average_text(builds)} in the build test. See every run, build by build.',
                               image=shares.get(f'share-{row["slug"]}.png'))
        (target / row['slug'] / 'index.html').write_text(text)
    n_runs = max(len(runs_of(runs, r['model'], b['build_id'])) for r in ranked for b in builds)
    (target / 'all').mkdir()
    text = build_site.page('Every build by every AI model', gallery_body(builds, runs, sample, '../../'), 2, current='AI Build-Off', main='marketing',
                           path='build-test/all/', description=f'Every build by {n_models} AI models next to the instructions, run by run.',
                           head=gallery_tab_style(n_runs), image=main_share)
    (target / 'all' / 'index.html').write_text(text)
    return target / 'index.html'
