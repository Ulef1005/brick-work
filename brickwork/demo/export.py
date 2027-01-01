"""Render the demo routes to a static site with the real templates, CSS and JavaScript.

The app runs in-process on a synthetic store (dataset.py) under the site's base path, so every
`url_for` link already carries it. Pages are crawled from fixed seeds and only along the routes the
demo includes; links to anything else become "not part of the demo". The JSON the pages read (the
Prices records and their details) is saved beside them, and so are the 3D view's piece panels. A small
script (shim.js), loaded first on every page, answers those reads from the saved files and every write
with "not saved".
"""
from contextlib import closing
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import checks, clock, dataset, real, showcase
from .privacy import pattern

ROOT = Path(__file__).resolve().parents[2]
NOTE = 'Demo with sample data: changes are not saved'
SYNC_NOTE = 'Demo with an invented Rebrickable account: nothing is sent or saved.'   # the banner of the sync pages, word for word as the owner approved it (#1963)
FILE_PAGES = ('/workbench/sync/import', '/workbench/sync/export')      # Import & export, rendered with the sync pages
SEEDS = ['/collection/sets', '/collection/M', '/collection/P', '/collection/G', '/collection/B', '/collection/C', '/collection/purchase-places',
         '/workbench/check-parts', '/workbench/part-picker', '/workbench/part-to-inventory', '/workbench/match', '/workbench/orders', '/workbench/orders/import',
         '/workbench/what-is-this', '/workbench/storage', '/workbench/lot-sorter', '/workbench/build-scout', '/planning/order-missing-parts',
         '/planning/wishlist', '/planning/prices', '/planning/complete-sets',
         '/manage/add', '/manage/tools', '/manage/statistics', '/workbench/sync', '/manage/catalogues', '/manage/tokens', '/manage/jobs',
         '/manage/refresh', '/manage/appearance', '/manage/history', '/manage/values']
# Routes the crawl may follow from a seed (the agreed demo routes and their own sub-pages).
FOLLOW = [re.compile(p) for p in (
    r'^/collection/(sets|M|P|G|B|C|purchase-places)$',
    r'^/collection/item/[1-9][0-9]*(\?colour=[0-9]+)?$',
    r'^/collection/item/[1-9][0-9]*/3d\?(copy=[0-9a-f-]{36}&)?model=[1-9][0-9]*(&tab=(model|missing))?$',   # the full 3D view: Model and Missing tabs of one model (#1261)
    r'^/collection/wishes/wish-[A-Za-z0-9._%-]+$',
    r'^/workbench/check-parts(/[0-9a-f-]{36}(\?run=1)?)?$',
    r'^/workbench/(part-picker|part-to-inventory|match|what-is-this)$',
    r'^/workbench/orders(/([1-9][0-9]*|import))?$',
    r'^/planning/(wishlist|prices|complete-sets)$',
    r'^/workbench/storage(/[^/?]+)?$',
    r'^/workbench/lot-sorter$',
    r'^/collection/lots/[0-9a-f-]{36}(\?detect=1)?$',
    r'^/collection/lots/[0-9a-f-]{36}/pull/[1-9][0-9]*$',
    r'^/workbench/build-scout(/[1-9][0-9]*)?(\?scan=1)?$',   # opening starts nothing; the Scan button's page is ?scan=1 (#668)
    r'^/planning/order-missing-parts(\?sel=all(&step=review)?)?$',
    r'^/workbench/sync$',
    r'^/manage/(add|tools|statistics|catalogues|tokens|jobs|refresh|appearance|history|values)$',
)]
LIMIT = 3000   # a safety stop, never a silent cut: reaching it raises (the whole demo is about 1,300 pages)
HOST_PATH = re.compile(r'/var/folders|/private/var|/private/tmp|/tmp/|/home/[a-z]|/Users/[A-Za-z]|\btmp[a-z0-9_]{8}\b')
NEUTRAL_ROOT = '/srv/brick-work'   # what the pages that print the store and media paths show instead of the build's scratch folder
ATTRIBUTE = re.compile(r'(\s(?:href|src|action|poster|content|data-[\w-]+)=")([^"]*)(")')
# Links a visitor may follow (the app's catalogue links); nothing outside is ever loaded (src).
LINKS_OK = re.compile(r'^https://(github\.com/Ulef1005/brick-work|ulef1005\.github\.io/brick-work/\Z|(www\.)?bricklink\.com/|brickset\.com/|rebrickable\.com/|creativecommons\.org/licenses/by/2\.0/\Z|library\.ldraw\.org/omr/|library\.ldraw\.org/media/omr_models/|www\.ldraw\.org/\Z|www\.lego\.com/en-us/builder-app\Z|www\.backoftheboxbuilds\.com/\Z)')


def key_of(url, base):
    """The app route (path plus sorted query) of a URL under `base`, or None."""
    parts = urlsplit(html.unescape(url))
    if parts.scheme or parts.netloc or not parts.path.startswith(base):
        return None
    path = '/' + parts.path[len(base):].lstrip('/')
    query = urlencode(sorted(parse_qsl(parts.query)))
    return path.rstrip('/') or '/' if not query else (path.rstrip('/') or '/') + '?' + query


def file_of(key):
    path, _, query = key.partition('?')
    folder = path.strip('/')
    if query:
        name = re.sub(r'[^A-Za-z0-9._-]', '-', query.replace('=', '-').replace('&', '_'))
        if len(name) > 100:   # a long query (the Part Runner with every incomplete copy ticked) would not fit a file name
            name = name[:40] + '-' + hashlib.sha1(query.encode()).hexdigest()[:16]
        folder += '/_' + name
    return (folder + '/' if folder else '') + 'index.html'


def make_app(store):
    os.environ.update(BW_DB_PATH=str(store), BW_EMBEDDED_WORKER='0', BW_ALLOW_NO_LOGIN='1', BW_AUTHENTICATION_PASSWORD='',
                      BW_AUTO_BACKUP='0')               # the demo writes nothing
    from flask import Flask
    from ..app import setup_app
    app = Flask('brick-work-demo', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(app)
    app.config.update(SECRET_KEY='demo-only', TESTING=True)
    from .instruction_states import install
    install(app)
    return app


def crawl(client, base, seeds):
    pages, queue, skipped = {}, list(seeds), {}
    while queue and len(pages) < LIMIT:
        key = queue.pop(0)
        if key in pages or key in skipped:
            continue
        response = client.get(key, base_url='http://demo.invalid' + base.rstrip('/'))
        if response.status_code != 200 or not response.mimetype == 'text/html':
            skipped[key] = response.status_code
            continue
        text = response.get_data(as_text=True)
        pages[key] = text
        for _, value, _ in ATTRIBUTE.findall(text):
            found = key_of(value, base)
            if found and found not in pages and any(p.match(found) for p in FOLLOW):
                queue.append(found)
    left = sorted({k for k in queue if k not in pages and k not in skipped})
    if left:
        raise RuntimeError(f'demo crawl reached its limit of {LIMIT} pages with {len(left)} still to visit, for example {left[0]}: raise LIMIT or narrow FOLLOW')
    return pages, skipped


def follow_ups(pages):
    """Pages reached by a form rather than a link: each copy's running check (Start) and the Part
    Picker's picking view for its default choice of sets (Continue)."""
    keys = [k + '?run=1' for k in pages if re.fullmatch(r'/workbench/check-parts/[0-9a-f-]{36}', k)]
    picker = pages.get('/workbench/part-picker', '')
    # With nothing ticked the page's script ticks every copy ("All incomplete sets").
    chosen = sorted(re.findall(r'<input type="checkbox" name="copy" value="([^"]+)"', picker))
    if chosen:
        keys.append('/workbench/part-picker?' + urlencode([('copy', c) for c in chosen]))
    return [k for k in keys if k not in pages]


def reads(client, base, pages=None):
    """The JSON the pages fetch: Prices records, one details reply per record, and any 3D model copy state."""
    out = {}
    get = lambda key: client.get(key, base_url='http://demo.invalid' + base.rstrip('/'), headers={'Accept': 'application/json'})
    records = get('/planning/prices/records')
    if records.status_code == 200:
        out['/planning/prices/records'] = records.get_data(as_text=True)
        data = records.get_json()
        rows = data.get('rows', data) if isinstance(data, dict) else data
        fields = data.get('fields') if isinstance(data, dict) else None
        for row in rows if isinstance(rows, list) else []:
            record = dict(zip(fields, row)) if fields and isinstance(row, list) else row
            if not isinstance(record, dict) or not record.get('item_id'):
                continue
            query = [('item_id', str(record['item_id']))]
            if record.get('color_id') is not None:
                query.append(('colour', str(record['color_id'])))
            key = '/planning/prices/details?' + urlencode(sorted(query))
            reply = get('/planning/prices/details?' + urlencode(query))
            if reply.status_code == 200:
                out[key] = reply.get_data(as_text=True)
    for page in sorted(pages or ()):
        for url in re.findall(r'\sdata-state-url="([^"]+)"', pages[page]):
            key = key_of(url, base)
            if key and key not in out:
                reply = get(key)
                if reply.status_code == 200:
                    out[key] = reply.get_data(as_text=True)
    return out


def parts_of(client, base, pages):
    """The piece panels of the 3D view: {part key without inst: {'at': [index into html, one per position], 'html': [distinct fragments]}}.
    One answer names all positions of its line, so those are not asked again; the first 404 ends the model."""
    out = {}
    for url in sorted({u for text in pages.values() for u in re.findall(r'\sdata-bm-part-url="([^"]+)"', text)}):
        key = key_of(url, base)
        if not key or key in out:
            continue
        at, fragments, position = {}, [], 0
        while True:
            if position not in at:
                asked = key + ('&' if '?' in key else '?') + 'inst=%d' % position
                reply = client.get(asked, base_url='http://demo.invalid' + base.rstrip('/'))
                if reply.status_code == 404:
                    break
                if reply.status_code != 200:
                    raise RuntimeError(f'demo piece {asked} answered {reply.status_code}')
                text = reply.get_data(as_text=True)
                if text not in fragments:
                    fragments.append(text)
                line = re.search(r'\sdata-instances="([^"]*)"', text)
                for covered in [position, *(json.loads(html.unescape(line[1])) if line else [])]:
                    at[covered] = fragments.index(text)
            position += 1
        out[key] = {'at': [at[i] for i in range(position)], 'html': fragments}
    return out


def item_pages(store):
    """The item pages the lists link to from rows their script builds: every owned set, one item of each other kind that is held loose
    (a few figures, gear, books, catalogs), and some parts in one colour each."""
    from ..core.connect import connect
    with closing(connect(store, read_only=True)) as db:
        sets = ['/collection/item/%d' % r[0] for r in db.execute('SELECT DISTINCT item_id FROM copy WHERE archived_at IS NULL ORDER BY item_id')]
        other = ['/collection/item/%d' % r[0] for kind, limit in (('minifigure', 6), ('gear', 5), ('book', 4), ('catalog', 3))
                 for r in db.execute('SELECT DISTINCT item_id FROM stock WHERE kind=? AND archived_at IS NULL ORDER BY item_id LIMIT ?', (kind, limit))]
        parts = db.execute("SELECT item_id, color_id FROM stock WHERE kind='part' AND archived_at IS NULL ORDER BY item_id, color_id LIMIT 4").fetchall()
        lots = ['/collection/lots/%s?detect=1' % r[0] for r in db.execute('SELECT id FROM lot WHERE archived_at IS NULL AND id IN (SELECT lot_id FROM stock WHERE archived_at IS NULL) ORDER BY id')]   # the lot page with its set detection shown
    return sets + other + ['/collection/item/%d?colour=%d' % tuple(part) for part in parts] + lots


def render(client, base, data, store):
    with client:
        pages, skipped = crawl(client, base, SEEDS + item_pages(store))
        more, extra_skipped = crawl(client, base, follow_ups(pages))
        pages.update(more)
        skipped.update(extra_skipped)
        saved = reads(client, base, pages)
    return pages, skipped, saved


def sync_pages(client, base, store):
    """The real world's second pass: an invented Rebrickable account is staged in the store, then the sync hub, one preview and one result are
    rendered, with Import & export beside them. Call it only after everything else is read from the store. Returns {key: page text}."""
    from . import frames_rebrickable as rebrickable
    hub, out = '/workbench/sync', {}
    with rebrickable.seams(rebrickable.DemoRemote()):
        rebrickable.stage_demo(store)
        for key in (hub, *rebrickable.DEMO_PATHS.values(), *FILE_PAGES):
            response = client.get(key, base_url='http://demo.invalid' + base.rstrip('/'))
            if response.status_code != 200 or response.mimetype != 'text/html':
                raise RuntimeError(f'demo sync page {key} answered {response.status_code} {response.mimetype}')
            out[key] = response.get_data(as_text=True)
    # the hub has no link to a run of its own: the demo adds both beside the Rebrickable card's Open
    opened = f'<a class="bk-btn bk-primary" href="{base}workbench/sync/rebrickable">Open</a>'
    if out[hub].count(opened) != 1:
        raise RuntimeError(f"demo sync hub holds the Rebrickable card's Open link {out[hub].count(opened)} times, not once")
    links = ''.join(f'<a class="bk-btn bk-outline" href="{base}{rebrickable.DEMO_PATHS[name][1:]}">{label}</a>'
                    for name, label in (('preview', 'Preview'), ('result', 'Result')))
    out[hub] = out[hub].replace(opened, opened + links)
    # BrickLink has no sync screen in the demo: its card leads to the files instead
    card, found, rest = out[hub].partition('data-sync-site="bricklink"')
    actions = '<div class="bk-actions">'
    if not found or actions not in rest:
        raise RuntimeError('demo sync hub holds no BrickLink card')
    out[hub] = card + found + rest.replace(actions, f'{actions}<a class="bk-btn bk-outline" href="{base}{FILE_PAGES[0][1:]}">Import &amp; export</a>', 1)
    return out


def pictures_of(store):
    """{picture id: bytes} of the demo world's pictures (the showcase's own PNG illustrations, design/demo-art/, or the real sets' JPEGs): the pages ask for
    /manage/images/<id>?w=..., and a static site answers every query with the one file, `<id>.png` or `<id>.jpg` (shim.js maps the URLs the pages' scripts build)."""
    from ..core.connect import connect
    root = Path(store).resolve().parent
    with closing(connect(store, read_only=True)) as db:
        return {r[0]: (root / r[1]).read_bytes() for r in db.execute('SELECT id, local_path FROM picture ORDER BY id') if (root / r[1]).is_file()}


def models_of(store):
    """{model id: bytes} of each ready repository set model's `.glb` file in the media root. Own models and their files are left out."""
    from ..core.connect import connect
    from ..core.media import media_root
    with closing(connect(store, read_only=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='set_model'").fetchone():
            return {}
        root = Path(media_root(db)).resolve()
        out = {}
        for model_id, glb_path in db.execute("SELECT id, glb_path FROM set_model WHERE state = 'ready' AND origin = 'omr' AND glb_path IS NOT NULL ORDER BY id"):
            target = (root / glb_path).resolve()
            if target.is_relative_to(root) and target.is_file():
                out[model_id] = target.read_bytes()
        return out


def extension(content):
    """The file extension a picture's bytes call for: `png` for a PNG (the showcase's illustrations), `jpg` for a JPEG (the real sets' pictures)."""
    return 'png' if content[:8] == b'\x89PNG\r\n\x1a\n' else 'jpg'


def rewrite(text, base, pages, types=None):
    """`types` names the extension of each picture that is not a PNG ({picture id: 'jpg'}); the rest are `<id>.png`."""
    types = types or {}

    def attribute(match):
        start, value, end = match.groups()
        if value.startswith(real.DEMO_BUILD_PREFIX) and start.lstrip().startswith(('href=', 'data-')):
            return start + real.SITE_URL + end
        if value.startswith('/static/'):
            return start + base + value[1:] + end
        if start.strip().startswith('data-model-url='):
            parts = urlsplit(html.unescape(value))
            if not parts.scheme and not parts.netloc:
                path = '/' + parts.path[len(base):].lstrip('/') if parts.path.startswith(base) else parts.path
                model = re.match(r'^/models/([0-9]+)\.glb$', path)
                if model:
                    return start + base + 'models/' + model[1] + '.glb' + end
        key = key_of(value, base)
        if key is None or key.startswith('/static/') or '/static/' in value:
            return match.group(0)
        picture = re.match(r'^/manage/images/([0-9]+)', key)
        if picture:                                     # one file per picture, whatever width the page asks for; the pages' own image base ends in 0
            return match.group(0) if picture[1] == '0' else start + base + 'manage/images/' + picture[1] + '.' + types.get(picture[1], 'png') + end
        if key in pages:
            return start + base + file_of(key).removesuffix('index.html') + end
        model = re.fullmatch(r'(/collection/item/[0-9]+)\?model=[0-9]+', key)   # Back from the 3D view: a demo set has one model, so the set's page is the same
        if model and start.lstrip().startswith('href=') and model[1] in pages:
            return start + base + file_of(model[1]).removesuffix('index.html') + end
        if start.strip().startswith('data-'):
            return match.group(0)  # endpoint templates; the shim answers them at run time
        return start + '#demo-not-included' + end
    text = ATTRIBUTE.sub(attribute, text)
    # srcset lists one URL per width; the demo has the one file
    text = re.sub(r'(\ssrcset=")([^"]*)(")', lambda m: m.group(1) + re.sub(r'(/manage/images/([1-9][0-9]*))\?w=[0-9]+', lambda w: w[1] + '.' + types.get(w[2], 'png'), m.group(2)) + m.group(3), text)
    text = re.sub(r'<link rel="manifest"[^>]*>', '', text)  # the demo is not an installable app
    shim = f'<script src="{base}demo-shim.js"></script>'
    return re.sub(r'<head([^>]*)>', lambda m: m.group(0) + shim, text, count=1)


def neutral(text, hidden, version):
    """A page or reply with the build's scratch folder shown as NEUTRAL_ROOT and the asset cache-buster made content-derived (the same in every build)."""
    for folder in hidden:
        text = text.replace(folder, NEUTRAL_ROOT)
    return re.sub(r'(\.(?:css|js|png|svg|ico|woff2?))\?v=[0-9]+', lambda m: m.group(1) + '?v=' + version, text)


def static_version(folder):
    digest = hashlib.sha1()
    for path in sorted(p for p in Path(folder).rglob('*') if p.is_file() and not any(part.startswith('.') or part == '__pycache__' for part in p.relative_to(folder).parts)):
        digest.update(str(path.relative_to(folder)).encode() + b'\0' + path.read_bytes())
    return digest.hexdigest()[:12]


TEXT = ('.html', '.json', '.js', '.css', '.svg', '.webmanifest', '.txt')


def check(out):
    """Private patterns, host paths and outside URLs; returns the findings. Every text file of the export is scanned for private and host-path patterns
    (pages, saved replies, the shim, the app's scripts and styles); src/href attributes are checked in the pages, the shim and the saved piece
    fragments (the HTML strings of data/parts-*.json)."""
    findings, private = [], pattern()
    for path in sorted(p for p in out.rglob('*') if p.is_file() and p.suffix in TEXT):
        text = path.read_text(encoding='utf-8', errors='replace')
        for number, line in enumerate(text.splitlines(), 1):
            if private.search(line):
                findings.append(f'{path.relative_to(out)}:{number}: private pattern')
            if HOST_PATH.search(line):
                findings.append(f'{path.relative_to(out)}:{number}: host path')

    def outside(path, text):
        for url in re.findall(r'\ssrc="(https?://[^"]+)"', text):
            findings.append(f'{path.relative_to(out)}: loads from outside {url}')
        for url in re.findall(r'\shref="(https?://[^"]+)"', text):
            if not LINKS_OK.match(html.unescape(url)):
                findings.append(f'{path.relative_to(out)}: outside link {url}')

    for path in sorted(out.rglob('*.html')) + [out / 'demo-shim.js']:
        outside(path, path.read_text(encoding='utf-8'))
    for path in sorted(out.glob('data/parts-*.json')):
        for fragment in json.loads(path.read_text(encoding='utf-8'))['html']:
            outside(path, fragment)
    return findings


class _RefuseSiteBuildTransport:
    """Site-build transport that raises on any call during demo export."""

    def fetch(self, *args, **kwargs):
        raise AssertionError('demo export must not fetch a site build file')

    def fetch_list(self, *args, **kwargs):
        raise AssertionError('demo export must not fetch the site builds list')


def export(out, base='/brick-work/demo/', data=dataset.DATA, rich=True, world='showcase'):
    """Build the demo into `out` (which must not exist). Returns the manifest; raises on findings. `rich` adds the showcase layer
    (showcase.py) to the design test data's world; the screen gate renders the world without it. `world='real'` builds the real-sets world instead (real.py, #332)."""
    layer, plan = (real.layer(demo=True), real.CHECKS) if world == 'real' else (showcase.layer(data), showcase.CHECKS)
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
    if not base.startswith('/') or not base.endswith('/'):
        raise ValueError('base must start and end with /')
    with tempfile.TemporaryDirectory() as scratch:
        store = Path(scratch) / 'brickwork.db'
        hidden = sorted({str(scratch), str(Path(scratch).resolve()), os.path.realpath(scratch)}, key=len, reverse=True)
        counts = dataset.build(store, data, layer if rich else None)
        saved_env = {k: os.environ.get(k) for k in ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD',
                                                    'BW_AUTO_BACKUP')}
        patched = []
        saved_site_builds = None
        try:
            if world == 'real':
                from ..core import site_builds
                saved_site_builds = (site_builds, site_builds.loading_allowed, site_builds.ADAPTER, site_builds.SITE_ADAPTER)
                refuse = _RefuseSiteBuildTransport()
                site_builds.loading_allowed = lambda: True
                site_builds.ADAPTER = refuse
                site_builds.SITE_ADAPTER = refuse
            client = make_app(store).test_client()
            for key in SEEDS + item_pages(store)[:6]:   # every module a page imports lazily is imported before the clock stops
                client.get(key, base_url='http://demo.invalid' + base.rstrip('/'))
            if world == 'real':                         # the same for the second pass (sync_pages)
                from ..core.sync import adapters, run   # noqa: F401
                from . import frames_rebrickable
                other = client.application.test_client()   # its own session: a message flashed for a run not yet there must not reach an exported page
                for key in (*frames_rebrickable.DEMO_PATHS.values(), *FILE_PAGES):
                    other.get(key, base_url='http://demo.invalid' + base.rstrip('/'))
            patched = clock.freeze_clock()              # prices go stale after a week and pages show relative dates: the demo's "now" is fixed
            counts['checks'] = checks.stage(store, plan if rich else None)
            pages, skipped, saved = render(client, base, data, store)
            parts = parts_of(client, base, pages)       # before sync_pages changes the store, while the clock is frozen
            images = pictures_of(store)
            counts['pictures'] = len(images)
            models = models_of(store)
            counts['models'] = len(models)
            again = sync_pages(client, base, store) if world == 'real' else {}   # last: it changes the store
        finally:
            if saved_site_builds is not None:
                mod, loading_allowed, list_adapter, file_adapter = saved_site_builds
                mod.loading_allowed, mod.ADAPTER, mod.SITE_ADAPTER = loading_allowed, list_adapter, file_adapter
            clock.thaw_clock(patched)
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    out.mkdir(parents=True)
    shutil.copytree(ROOT / 'static', out / 'static')
    version = static_version(out / 'static')
    (out / 'manage' / 'images').mkdir(parents=True)
    types = {str(identifier): extension(content) for identifier, content in images.items() if extension(content) != 'png'}
    for identifier, content in images.items():
        (out / 'manage' / 'images' / f'{identifier}.{extension(content)}').write_bytes(content)
    if models:
        (out / 'models').mkdir(parents=True)
        for identifier, content in models.items():
            (out / 'models' / f'{identifier}.glb').write_bytes(content)
    every = {**pages, **again}
    for key, text in every.items():
        target = out / file_of(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        # a first-pass page knows only the first pass's pages, so it is the same with and without the second
        target.write_text(neutral(rewrite(text, base, every if key in again else pages, types), hidden, version), encoding='utf-8')
    gets = {}
    for index, (key, text) in enumerate(sorted(saved.items())):
        name = f'data/{index:04d}.json'
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(neutral(text, hidden, version), encoding='utf-8')
        gets[key] = name
    part_files = {}
    for index, (key, part) in enumerate(sorted(parts.items())):
        name = f'data/parts-{index:04d}.json'
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        fragments = [neutral(rewrite(text, base, pages, types), hidden, version) for text in part['html']]
        (out / name).write_text(json.dumps({'at': part['at'], 'html': fragments}, ensure_ascii=False), encoding='utf-8')
        part_files[key] = name
    counts['crawl_limit'] = LIMIT
    manifest = dict(base=base, note=NOTE, pages={k: file_of(k).removesuffix('index.html') for k in sorted(every)},
                    gets=gets, skipped=skipped, counts=counts, **({'pictures': types} if types else {}), **({'sync_note': SYNC_NOTE} if again else {}),
                    **({'parts': part_files} if part_files else {}))
    shim = (Path(__file__).with_name('shim.js').read_text(encoding='utf-8')
            .replace('/*MANIFEST*/null', json.dumps({k: manifest[k] for k in ('base', 'note', 'sync_note', 'pages', 'gets', 'pictures', 'parts') if k in manifest})))
    (out / 'demo-shim.js').write_text(shim, encoding='utf-8')
    start = base + manifest['pages']['/collection/sets']
    (out / 'index.html').write_text(f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Brick Work demo: try it in your browser</title>'
                                    f'<meta name="viewport" content="width=device-width, initial-scale=1">'
                                    f'<meta http-equiv="refresh" content="0; url={start}"><h1>Brick Work demo</h1><p><a href="{start}">Open the demo</a></p>\n',
                                    encoding='utf-8')
    (out / 'demo-manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    findings = check(out)
    if findings:
        raise RuntimeError('demo export not clean:\n' + '\n'.join(findings[:50]))
    return manifest
