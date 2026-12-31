"""The screenshot gate (D3, #160; ADR 0022): renders the built app per screen state and compares it with the approved baseline captures.

    python3 scripts/screen_gate.py capture [SCREEN ...]   (Linux only) write CANDIDATE baselines for the built states into
                                                          design/screens/approval/baselines/<NN-Screen>/ (all of them, or the named screens)
    python3 scripts/screen_gate.py agree                  render every approved state on one Chrome process and on four, compare the two renders (#267)
    python3 scripts/screen_gate.py compare                render every built state with `approved: true`, compare it with its baseline, write
                                                          the diff images; print the gate summary. It fails (exit 1) only when a screen changes
                                                          visibly: its size changed, or more than 1 % of its pixels differ (or its baseline is
                                                          missing). Smaller changes are listed and do not fail
    python3 scripts/screen_gate.py summary                the summary only (no rendering)

The states are listed in design/screens/states.json (hand-kept; the maintainer sets `approved`, nobody else). A state is one of the screen names in
SCREEN_NAMES (scripts/design_screens.py), or a design/screens-b frame for a `b`-screen (scripts/design_screens.py), reached in the built app by a path in an invented fixture world, at 1440 / 1024 / 390, light and dark. The
baselines are captures of the BUILT APP, never the design frames, which stay the design record. The app runs on invented data only
(brickwork/demo/dataset.py on design/sources/test-data/; never anything under data/), with the clock fixed, animations off and the bundled
fonts, rendered by the pinned Chrome for Testing (scripts/chrome.py). Run it from the app's venv (it imports the app)."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import datetime as dt
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from brickwork.demo.clock import FIXED_NOW, FrozenDatetime, freeze_clock, thaw_clock  # noqa: E402,F401  (the demo dataset's own "now")
STATES = ROOT / 'design' / 'screens' / 'states.json'
BASELINES = ROOT / 'design' / 'screens' / 'approval' / 'baselines'
DIFFS = ROOT / 'build' / 'screen-diffs'
WIDTHS = (1440, 1024, 390)
THEMES = ('light', 'dark')
MAX_HEIGHT = 1600   # CSS px: a longer page is clipped to its first 1600 px (keeps the baselines small; a state may set its own `max`)
TOLERANCE = {'channel': 3, 'pixels': 0.0005}   # a pixel differs when a channel is off by more than 3/255; 0.05 % of the pixels is the strict limit for two renders of the same state (the gate uses VISIBLE)
VISIBLE = 0.01   # a share of the pixels: the screen gate's compare fails a page when more than this share differs or its size changes


def load() -> dict:
    return json.loads(STATES.read_text(encoding='utf-8'))


def filename(screen: str, state: str, width: int, theme: str) -> str:
    return f'{screen}{"-" + state if state else ""}-{width}-{theme}.png'


def widths(entry: dict) -> list[int]:
    """The widths a state is captured at: all of WIDTHS, or the ones its optional `sizes` names (a state that exists at some widths only, e.g. a
    menu the phone does not have); design_screens.py check validates the key."""
    return [w for w in WIDTHS if w in entry.get('sizes', WIDTHS)]


def variants(entry: dict):
    """(width, theme, baseline path) of every capture of a state."""
    for width in widths(entry):
        for theme in THEMES:
            yield width, theme, BASELINES / entry['screen'] / filename(entry['screen'], entry['state'], width, theme)


def label(entry: dict) -> str:
    return entry['screen'] + (f' [{entry["state"]}]' if entry['state'] else '')


# ---------- the app on the invented world ----------

@contextmanager
def world_folder():
    """The world's data folder, always at the same path: pages show it (Catalogues & keys prints the database and media paths), so a random
    temporary name made that state differ on every render. One run at a time holds it, through a lock beside it; without fcntl (Windows) a
    temporary folder stands in, whose pages are then not comparable."""
    try:
        import fcntl
    except ImportError:
        with tempfile.TemporaryDirectory(prefix='bw-gate-') as scratch:
            yield scratch
        return
    base = Path(tempfile.gettempdir())
    folder = base / 'bw-gate-world'
    with open(base / 'bw-gate-world.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            yield str(folder)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            fcntl.flock(lock, fcntl.LOCK_UN)


# The version the footer shows in the gate's world. The baselines were rendered when the footer said 1.0.0; the constant keeps that text for good.
GATE_VERSION = '1.0.0'
WORLDS = ('demo', 'showcase', 'extras', 'edge', 'edge-read-only', 'edge-empty', 'edge-value', 'edge-order', 'edge-instructions', 'real', 'frames', 'frames-no-storage', 'frames-pulled', 'frames-matcher', 'frames-instructions', 'frames-empty', 'frames-scout', 'frames-storage', 'frames-lot', 'frames-order', 'frames-orders', 'frames-setdetail', 'frames-source', 'frames-brickowl', 'frames-rebrickable')

WORLDS = WORLDS + ('frames-import',)   # the Import page's six frames (74, 75, 82-85): brickwork/demo/frames_import.py
WORLDS = WORLDS + ('frames-brickset',)   # screen b25 (/workbench/sync/brickset): brickwork/demo/frames_brickset.py
WORLDS = WORLDS + ('showcase-labels',)   # screen 34's address-warning state: the showcase with a fixed loopback labels_address (build_store), so the QR and the address are not the random gate port
WORLDS = WORLDS + ('demo-wish-parts',)   # screen 46 [wish-detail-parts] (#1317): the demo world plus a wish for an owned set and grouped part lists
WORLDS = WORLDS + ('real-demo',)   # the 'real' world built as the exported demo builds it (brickwork/demo/export.py): 6085-1 is a copy with four missing pieces and a ready 3D model; the 3D tutorial pictures of scripts/site_shots.py
WORLDS = WORLDS + ('frames-set-not-owned',)   # frame 162 (#1586): the exported demo without a copy or wish of 6085-1, with its picture, ready 3D model and loose parts covering 517 of 631 pieces
WORLDS = WORLDS + ('edge-folder',)   # the edge world with a scanned instruction folder (#1995): brickwork/demo/gate_edge.py stage_folder
WORLDS = WORLDS + ('showcase-views',)   # frames 262 and 264 (#545): the showcase with two saved views, so a picture never makes one itself: brickwork/demo/gate_edge.py stage_views


def build_store(name: str, store: Path) -> None:
    """Build the invented collection of world `name` at `store` (and its catalogue beside it), with its staged checks. The one place a gate world's data
    is made, so a test can build exactly what the gate renders (tests/test_gate_edge_world.py proves the three older worlds did not change)."""
    from brickwork.demo import checks, dataset, frames, frames_brickowl, frames_brickset, frames_lot, frames_orders, frames_rebrickable, frames_scout, frames_setdetail, frames_storage, gate_edge, gate_extras, real, showcase
    layers = {'real': real.layer, 'demo': None, 'showcase': showcase.layer, 'showcase-labels': showcase.layer, 'extras': gate_extras.layer, 'edge': gate_edge.layer, 'edge-read-only': gate_edge.layer, 'edge-empty': gate_edge.empty_layer, 'edge-value': gate_edge.value_layer, 'edge-order': gate_edge.order_layer, 'edge-instructions': gate_edge.instruction_layer, 'frames': frames.layer, 'frames-no-storage': frames.unstored_layer, 'frames-pulled': frames.pulled_layer, 'frames-matcher': frames.matcher_layer, 'frames-instructions': frames.instructions_layer, 'frames-empty': frames.empty_layer, 'frames-scout': frames_scout.scout_layer, 'frames-storage': frames_storage.storage_layer, 'frames-lot': frames_lot.lot_layer, 'frames-order': frames.layer, 'frames-orders': frames_orders.orders_layer, 'frames-setdetail': frames_setdetail.setdetail_layer, 'frames-source': frames_setdetail.source_layer, 'frames-brickowl': frames.layer, 'frames-rebrickable': frames_rebrickable.layer, 'frames-brickset': frames_brickset.layer}
    layers['frames-brickowl'] = frames_brickowl.layer   # frame 72's catalogue holds 31109-1 Pirate Ship
    layers['frames-import'] = frames.layer
    layers['demo-wish-parts'] = None
    layers['edge-folder'] = gate_edge.layer
    layers['showcase-views'] = showcase.layer
    layers['real-demo'] = lambda: real.layer(demo=True)
    layers['frames-set-not-owned'] = frames.not_owned_layer
    dataset.build(store, layer=layers[name]() if layers[name] else None)
    checks.stage(store, real.CHECKS if name in ('real', 'real-demo', 'frames-set-not-owned') else showcase.CHECKS if name not in ('demo', 'demo-wish-parts', 'frames', 'frames-no-storage', 'frames-pulled', 'frames-matcher', 'frames-instructions', 'frames-empty', 'frames-storage', 'frames-lot', 'frames-order', 'frames-orders', 'frames-setdetail', 'frames-source', 'frames-brickowl', 'frames-rebrickable', 'frames-import', 'frames-brickset') else None)
    if name == 'showcase-labels':   # the labels_address row is written the way brickwork/demo/gate_edge.py does (its edge(): INSERT OR REPLACE INTO setting)
        import sqlite3
        from contextlib import closing
        from brickwork.core.transaction import transaction
        with closing(sqlite3.connect(str(store))) as db, transaction(db):
            db.execute("INSERT OR REPLACE INTO setting(key,value) VALUES('labels_address','http://127.0.0.1:5000')")
    if name in ('frames', 'frames-no-storage', 'frames-matcher', 'frames-order'):
        frames.stage_inspector(store)   # frame 06's running check, answered through the checker like the staged ones
    if name == 'frames-order':
        from brickwork.demo import frames_order
        frames_order.stage_order(store)   # frame 15: three copies with gaps, the running check on 10210-1
    if name == 'frames-matcher':
        from brickwork.demo import frames_matcher
        frames_matcher.stage_matcher(store)   # frame 09's loose stock, on the gap lines the checks and the inspector have just made
    if name == 'frames-instructions':
        from brickwork.demo import frames_instructions
        frames_instructions.stage_instructions(store)   # frame 03: three sets have a booklet, four do not
    if name == 'frames-brickowl':
        frames_brickowl.stage(store)   # frames 31, 32 and 71: the linked wishlist and the run of the pick step
    if name == 'frames-rebrickable':
        frames_rebrickable.stage(store)   # frames 20 to 24 and 47: the linked Rebrickable and the staged runs
    if name == 'frames-brickset':
        frames_brickset.stage(store)   # screen b25: the connected Brickset and its staged run
    if name == 'frames-import':
        from brickwork.demo import frames_import
        frames_import.stage(store)   # frames 74, 75, 82-85: the Import page's staged files and its finished import
    if name == 'edge-folder':
        gate_edge.stage_folder(store)   # the Instruction folder section and the booklets from it (#1995)
    if name == 'showcase-views':
        gate_edge.stage_views(store)   # a view with sets and one without (#545)
    if name == 'demo-wish-parts':
        gate_edge.stage_wish_parts(store)   # screen 46 [wish-detail-parts] (#1317): wish for an owned set and grouped part lists


@contextmanager
def edge_seams(name: str):
    """What the edge worlds and frames-setdetail switch on (brickwork/demo/gate_edge.py): BrickLink looks configured, so Update price is offered, and the photo
    recognition is answered by a staged reply instead of the network. `frames-brickowl` gets its invented key and Brick Owl (brickwork/demo/frames_brickowl.py).
    Nothing is changed for any other world, and both are put back when the world is gone."""
    if name == 'frames-brickowl':
        from brickwork.demo import frames_brickowl
        with frames_brickowl.seams():
            yield
        return
    if name == 'frames-rebrickable':
        from brickwork.demo import frames_rebrickable
        with frames_rebrickable.seams():
            yield
        return
    if name == 'frames-brickset':
        from brickwork.demo import frames_brickset
        with frames_brickset.seams():
            yield
        return
    if not (name.startswith('edge') or name in ('frames-setdetail', 'frames-source')):
        yield
        return
    from brickwork.core.sources import base
    from brickwork.demo import gate_edge
    saved_keys = {k: os.environ.get(k) for k in gate_edge.KEYS}
    saved_transport = base.transport
    os.environ.update(gate_edge.KEYS)
    base.transport = gate_edge.transport
    try:
        yield
    finally:
        base.transport = saved_transport
        for key, value in saved_keys.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextmanager
def world(name: str, warm_up: list[str] = ()):
    """Serve the invented world `name` on 127.0.0.1 ('demo', the gate's; 'showcase', the richer layer of the exported demo and the site's pictures; 'extras',
    the showcase plus what the other worlds lack, brickwork/demo/gate_extras.py, #268; 'edge', 'edge-read-only' and 'edge-empty', the extras plus the data and seams of
    brickwork/demo/gate_edge.py, #268; 'real', the real-sets demo world of brickwork/demo/real.py, #332; 'real-demo', the same world as the exported demo builds it, with the copy of 6085-1 and its 3D model); yields its base URL. The `warm_up` paths are requested once before the clock is frozen,
    so that every module a page imports lazily has been imported by then."""
    from brickwork.core import secrets
    saved = {k: os.environ.get(k) for k in ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD', 'BW_INSTRUCTION_FOLDER', *secrets.CREDENTIAL_NAMES)}
    for key in ('BW_INSTRUCTION_FOLDER', *secrets.CREDENTIAL_NAMES):
        os.environ.pop(key, None)
    try:
        with world_folder() as scratch, edge_seams(name):
            if name not in WORLDS:
                raise ValueError(f'unknown world {name}')
            store = Path(scratch) / 'brickwork.db'
            build_store(name, store)
            if name == 'edge-folder':
                from brickwork.demo import gate_edge
                os.environ['BW_INSTRUCTION_FOLDER'] = str(gate_edge.folder_of(store))
            from brickwork.core import thumbnails
            thumbnails.pregenerate(store)   # every thumbnail exists before the first capture: the first request for a picture is answered with the original file while the thumbnail is built, so the first capture to show a picture would differ from the rest (#268)
            from brickwork.demo.export import make_app
            app = make_app(store)
            if name.startswith('edge'):
                app.config['BW_READ_ONLY'] = name == 'edge-read-only'
            app.config['GATE_SHOWN_VERSION'] = GATE_VERSION   # the footer shows a constant, so a release never changes a baseline (#257)
            app.config['SYSTEM_VARIANT_FROM_QUERY'] = True   # a state names its 404 version with ?variant= (the app picks one at random otherwise)
            client = app.test_client()
            for path in warm_up:
                client.get(path)
            patched = freeze_clock()
            logging.getLogger('werkzeug').setLevel(logging.ERROR)
            from werkzeug.serving import make_server
            server = make_server('127.0.0.1', 0, app, threaded=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield f'http://127.0.0.1:{server.server_port}'
            finally:
                thaw_clock(patched)
                server.shutdown()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def workers() -> int:
    """How many Chrome processes render at once: BW_GATE_WORKERS, else up to four (one per core). A capture does not depend on the session it is rendered in
    (#267, ADR 0024): the browser starts every capture empty, loads every font face and lays the page out again once the fonts are in, so one process and
    four give the same pixels (`screen_gate.py agree` proves it on Linux). BW_GATE_WORKERS=1 renders everything in one Chrome session."""
    try:
        wanted = int(os.environ.get('BW_GATE_WORKERS', ''))
    except ValueError:
        wanted = 0
    return max(1, wanted or min(4, os.cpu_count() or 1))


def run_jobs(jobs: list[dict], scratch: str, chrome: str) -> None:
    """Run the capture jobs on `workers()` Chrome processes at once. Each job is independent (its own viewport, theme and navigation; the clock, fonts and
    animation settings are set per process by capture_screens.cjs), so the captures do not depend on which process takes them. The jobs go out in
    batches of consecutive jobs (a state's variants stay together) that idle processes pick up, so one slow batch does not hold the others back."""
    batch = 12 if workers() > 1 else max(1, len(jobs))   # one worker: every job in one Chrome session
    chunks = [jobs[i:i + batch] for i in range(0, len(jobs), batch)]
    clock = FIXED_NOW.isoformat().replace('+00:00', 'Z')

    def run(item):
        number, chunk = item
        spec = Path(scratch) / f'jobs-{number}.json'
        spec.write_text(json.dumps({'deterministic': True, 'now': clock, 'jobs': chunk}))
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(spec)], cwd=ROOT,
                                capture_output=True, text=True, timeout=1800)
        if result.returncode:
            raise RuntimeError('capture_screens.cjs failed:\n' + result.stdout[-2000:] + result.stderr[-2000:])

    with ThreadPoolExecutor(max_workers=min(workers(), len(chunks) or 1)) as pool:
        list(pool.map(run, enumerate(chunks)))   # map re-raises the first failure; the rest of the pool finishes its batches first


def render(entries: list[dict], out_for, chrome: str) -> list[Path]:
    """Render every variant of the given states with scripts/capture_screens.cjs; `out_for(entry, width, theme)` is the target path."""
    written = []
    by_world: dict[str, list[dict]] = {}
    for entry in entries:
        by_world.setdefault(entry['world'], []).append(entry)
    for name, group in by_world.items():
        with world(name, sorted({e['path'] for e in group})) as base, tempfile.TemporaryDirectory(prefix='bw-jobs-') as scratch:
            jobs = []
            for entry in group:
                for width in widths(entry):
                    for theme in THEMES:
                        target = out_for(entry, width, theme)
                        written.append(target)
                        jobs.append({'url': base + entry['path'], 'state': entry['screen'], 'out': str(target), 'width': width, 'theme': theme,
                                     'max': MAX_HEIGHT, **{k: entry[k] for k in ('wait', 'script', 'max', 'sheet_below', 'javascript', 'no_tiles') if k in entry}})
            run_jobs(jobs, scratch, chrome)
    return written


# ---------- comparing ----------

def compare_images(expected: Path, actual: Path, diff: Path | None = None) -> dict:
    """{'size_differs', 'differing', 'total', 'share'} of two PNGs; writes `diff` (the actual, differing pixels in red) when they differ."""
    from PIL import Image, ImageChops
    with Image.open(expected) as a, Image.open(actual) as b:
        a, b = a.convert('RGB'), b.convert('RGB')
        if a.size != b.size:
            return {'size_differs': True, 'differing': None, 'total': None, 'share': 1.0, 'sizes': (a.size, b.size)}
        r, g, bl = ImageChops.difference(a, b).split()
        delta = ImageChops.lighter(ImageChops.lighter(r, g), bl)          # the largest channel difference per pixel, not a weighted grey
        mask = delta.point(lambda v: 255 if v > TOLERANCE['channel'] else 0)
        differing = mask.histogram()[255]
        total = a.size[0] * a.size[1]
        share = differing / total
        if share > TOLERANCE['pixels'] and diff is not None:
            diff.parent.mkdir(parents=True, exist_ok=True)
            red = Image.new('RGB', a.size, (220, 30, 30))
            Image.composite(red, Image.blend(b, Image.new('RGB', b.size, (255, 255, 255)), 0.6), mask).save(diff)
        return {'size_differs': False, 'differing': differing, 'total': total, 'share': share}


def counts(states: dict) -> dict:
    entries = states['states']
    built = [e for e in entries if e['built']]
    return {'states': len(entries), 'built': len(built), 'approved': [e for e in built if e['approved']],
            'pending': [e for e in built if not e['approved']], 'not_built': [e for e in entries if not e['built']]}


def summary_lines(states: dict, checked: int, differ: list[str], listed: list[str] = ()) -> list[str]:
    c = counts(states)
    lines = [f'Screenshot gate: {checked} approved states checked, {len(differ)} differ, {len(listed)} listed as small changes, '
             f'{len(c["pending"])} candidates pending approval, {len(c["not_built"])} states not built']
    lines += [f'  differs: {item}' for item in differ]
    lines += [f'  small change: {item}' for item in listed]
    if listed:
        lines.append('  small changes do not fail the gate; their baselines are renewed at the next release')
    if not c['approved']:
        lines.append(f'  0 approved states, {len(c["pending"])} candidates pending approval (approval is the maintainer\'s, through a review artifact)')
    return lines


def run_compare(chrome: str) -> tuple[list[str], int, list[str], list[str]]:
    """(summary lines, states checked, differing variants, listed variants). Renders the approved states into a scratch folder and compares them.
    A variant differs, and fails the gate, when its baseline is missing, its size changed or more than VISIBLE of its pixels differ; a smaller change
    above TOLERANCE['pixels'] is only listed. Both kinds of pixel change get a diff image."""
    states = load()
    approved = counts(states)['approved']
    differ, listed = [], []
    if approved:
        shutil.rmtree(DIFFS, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix='bw-gate-shots-') as scratch:
            def out_for(entry, width, theme):
                return Path(scratch) / entry['screen'] / filename(entry['screen'], entry['state'], width, theme)
            render(approved, out_for, chrome)
            for entry in approved:
                for width, theme, baseline in variants(entry):
                    actual = out_for(entry, width, theme)
                    if not baseline.is_file():
                        differ.append(f'{label(entry)} {width} {theme}: baseline {baseline.relative_to(ROOT)} is missing')
                        continue
                    diff = DIFFS / entry['screen'] / ('diff-' + baseline.name)
                    if os.environ.get('BW_GATE_KEEP'):   # keep the captures for inspection (a folder; nothing else reads them)
                        keep = Path(os.environ['BW_GATE_KEEP']) / entry['screen'] / actual.name
                        keep.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(actual, keep)
                    result = compare_images(baseline, actual, diff)
                    if result['size_differs']:
                        differ.append(f'{label(entry)} {width} {theme}: size {result["sizes"][1]} instead of {result["sizes"][0]}')
                    elif result['share'] > TOLERANCE['pixels']:
                        found = differ if result['share'] > VISIBLE else listed
                        found.append(f'{label(entry)} {width} {theme}: {result["differing"]} of {result["total"]} pixels differ '
                                     f'({result["share"]:.2%}); diff image {diff.relative_to(ROOT)}')
    return summary_lines(states, len(approved), differ, listed), len(approved), differ, listed


def run_agree(chrome: str, parallel: int = 4) -> tuple[list[str], int]:
    """(summary lines, captures compared): renders every approved state twice, on one Chrome process and on `parallel` of them, and lists each capture
    whose two renders differ by more than the gate's tolerance. The proof that a capture does not depend on the session (#267); CI runs it by hand
    (the `gate-agree` workflow), and BW_GATE_KEEP keeps both renders."""
    approved = counts(load())['approved']
    differ, total = [], 0
    saved = os.environ.get('BW_GATE_WORKERS')
    with tempfile.TemporaryDirectory(prefix='bw-agree-') as scratch:
        renders = {}
        try:
            for mode, count in (('serial', 1), ('parallel', parallel)):
                os.environ['BW_GATE_WORKERS'] = str(count)
                renders[mode] = render(approved, lambda e, w, t, m=mode: Path(scratch) / m / e['screen'] / filename(e['screen'], e['state'], w, t), chrome)
        finally:
            if saved is None:
                os.environ.pop('BW_GATE_WORKERS', None)
            else:
                os.environ['BW_GATE_WORKERS'] = saved
        for one, two in zip(renders.get('serial', []), renders.get('parallel', [])):
            total += 1
            result = compare_images(one, two)
            if os.environ.get('BW_GATE_KEEP'):
                for tag, path in (('serial', one), ('parallel', two)):
                    keep = Path(os.environ['BW_GATE_KEEP']) / tag / path.parent.name / path.name
                    keep.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, keep)
            if result['size_differs'] or result['share'] > TOLERANCE['pixels']:
                differ.append(f'{one.name}: ' + ('size differs' if result['size_differs'] else f'{result["differing"]} of {result["total"]} pixels ({result["share"]:.2%})'))
    return [f'Serial against {parallel}-process render: {total} captures compared, {len(differ)} differ'] + [f'  differs: {d}' for d in differ], total


def refused_off_linux() -> bool:
    if sys.platform.startswith('linux'):
        return False
    print(f'Refused: baselines are written on Linux only (ADR 0022), not on {sys.platform}. Run the `baselines` workflow and commit its artifact.')
    return True


def capture(selected: list[str], chrome: str) -> int:
    """Write the candidate baselines. Linux only: the baselines are Linux renders (ADR 0022). A Mac draws text and line art differently, and
    references written there never match the Linux gate (#503: 708 files of 2026-11-23). Run the `baselines` workflow instead."""
    if refused_off_linux():
        return 2
    states = load()
    todo = [e for e in states['states'] if e['built'] and (not selected or e['screen'] in selected or e['screen'].split('-')[0] in selected)]
    for entry in todo:
        if entry['approved']:
            print(f'SKIP {label(entry)}: approved baselines are replaced only by the maintainer (set approved to false first)')
    todo = [e for e in todo if not e['approved']]
    written = render(todo, lambda entry, width, theme: BASELINES / entry['screen'] / filename(entry['screen'], entry['state'], width, theme), chrome)
    print(f'Wrote {len(written)} candidate captures for {len(todo)} states')
    return 0


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else 'summary'
    if mode == 'summary':
        print('\n'.join(summary_lines(load(), 0, [])))
        return 0
    if mode == 'capture' and refused_off_linux():   # before Chrome: a refused run downloads nothing, and says why where no pinned Chrome exists
        return 2
    chrome = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'chrome.py'), 'pinned'], capture_output=True, text=True)
    if chrome.returncode:
        print(chrome.stderr.strip())
        return 1
    chrome = chrome.stdout.strip()
    if mode == 'capture':
        return capture(argv[1:], chrome)
    if mode == 'agree':
        lines, total = run_agree(chrome)
        print('\n'.join(lines))
        return 1 if len(lines) > 1 or not total else 0
    if mode == 'compare':
        lines, _, differ, listed = run_compare(chrome)
        print('\n'.join(lines))
        return 1 if differ else 0   # `listed` is in the summary lines and never fails
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import venv_python
    venv_python.ensure()   # the app's venv, as check.sh picks it
    sys.exit(main(sys.argv[1:]))
