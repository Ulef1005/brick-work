"""LCP and INP of the main screens on the demo world (#1776): a report, and with --gate a check against LCP_LIMIT and INP_LIMIT (#1626).

    python3 scripts/speed_measure.py --out DIR [--runs 5] [--no-throttle] [--gate]

Each run is a cold load in the pinned Chrome (scripts/capture_screens.cjs), slowed down by THROTTLE, then one tap on a control of the screen. LCP is the
value at the moment of the tap, INP the longest event of that tap. All runs go one after another through one Chrome, so they do not slow each other
down. DIR gets runs.json (every run) and table.md (median, smallest and largest per screen and width).
With --gate the exit code is 1 when a median is over its limit or a screen gave no value; the report is written first."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import screen_gate  # noqa: E402
from scripts.axe_states import pinned_chrome  # noqa: E402

THROTTLE = {'cpu': 4, 'latency': 150, 'download': 200000, 'upload': 93750}   # Lighthouse's mobile figures: 1.6 Mbit/s down, 750 kbit/s up; the same at both widths
FULL_SPEED = {'cpu': 1, 'latency': 0, 'download': -1, 'upload': -1}   # --no-throttle: still a throttle field, so that the load stays a cold one
LCP_LIMIT = 2500   # ms, for the median of the runs (--gate)
INP_LIMIT = 200   # ms, likewise
WIDTHS = (1440, 390)
WAIT = 60000   # ms, for the load and for the visible pictures
JOB_LIMIT = 60   # seconds per load on average (about 8 are usual); a browser that hangs ends the script instead of blocking it
COPY = '56325b99-16bc-549b-bb98-f7be2ab38829'   # the demo world's copy of 7286-1
SCREENS = (   # name, path, what is tapped
    ('Collection', '/collection/sets', '[data-bc-status="incomplete"]'),
    ('Set detail', f'/collection/item/set/7286-1?copy={COPY}', '[aria-controls="bw-box-info"]'),
    ('Workbench (Sync)', '/workbench/sync', '.jump-trigger'),
    ('Planning (Wishlist)', '/planning/wishlist', '[data-bp-pick="condition"][data-value="used"]'),
    ('Complete sets', '/planning/complete-sets', '.jump-trigger'),
    ('Add', '/manage/add', 'input[name="mode"][value="paste"]'),
    ('Set Inspector', f'/workbench/check-parts/{COPY}', 'input[name="order"][value="colour"]'),
)


def measure(runs: int, throttle: dict | None, chrome: str) -> list[dict]:
    """One record per run, screen and width; the rounds are interleaved, so a slow moment of the machine does not hit all runs of one screen."""
    with screen_gate.world('demo', [path for _, path, _ in SCREENS]) as base, tempfile.TemporaryDirectory(prefix='bw-speed-') as scratch:
        jobs, records = [], []
        for run in range(1, runs + 1):
            for name, path, tap in SCREENS:
                for width in WIDTHS:
                    target = Path(scratch) / f'report-{len(jobs)}.json'
                    records.append({'screen': name, 'path': path, 'width': width, 'run': run})
                    jobs.append({'url': base + path, 'out': str(target.with_suffix('.png')), 'width': width, 'theme': 'light', 'screenshot': False,
                                 'throttle': throttle or FULL_SPEED, 'load_wait': WAIT, 'picture_wait': WAIT, 'tap': tap,
                                 'report': 'return window.__bwVitals;', 'report_out': str(target)})
        spec = Path(scratch) / 'jobs.json'
        spec.write_text(json.dumps({'deterministic': False, 'jobs': jobs}), encoding='utf-8')
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(spec)], cwd=ROOT, capture_output=True, text=True,
                                timeout=JOB_LIMIT * len(jobs))
        if result.returncode:
            sys.exit('capture_screens.cjs failed:\n' + result.stdout[-2000:] + result.stderr[-2000:])
        for record, job in zip(records, jobs):
            vitals = json.loads(Path(job['report_out']).read_text(encoding='utf-8')) or {}
            record.update(lcp=vitals.get('lcpBeforeTap'), inp=vitals.get('inp'), interactions=vitals.get('interactions'))
    return records


def spread(values: list) -> tuple | None:
    """(median, min, max) of the values that exist, None when there is none."""
    known = [v for v in values if v is not None]
    return (statistics.median(known), min(known), max(known)) if known else None


def cells(values: list) -> str:
    """The two table cells of a measure: median and min-max in whole ms; the median says so when some runs gave no value."""
    result = spread(values)
    if result is None:
        return 'n/a | n/a'
    known = sum(v is not None for v in values)
    return f'{round(result[0])}{"" if known == len(values) else f" ({known} of {len(values)} runs)"} | {round(result[1])}-{round(result[2])}'


def table(records: list[dict], runs: int, throttle: dict | None, seconds: int) -> str:
    speed = (f'CPU {throttle["cpu"]}x slower, latency {throttle["latency"]} ms, {throttle["download"]} bytes/s down, {throttle["upload"]} bytes/s up'
             if throttle else 'none')
    lines = [f'# LCP and INP, {runs} runs each (throttle: {speed}; total run time {seconds} s)', '',
             '| Screen | Width | LCP median (ms) | LCP min-max | INP median (ms) | INP min-max |', '|---|---:|---:|---:|---:|---:|']
    for name, _, _ in SCREENS:
        for width in WIDTHS:
            own = [r for r in records if r['screen'] == name and r['width'] == width]
            lines.append(f'| {name} | {width} | {cells([r["lcp"] for r in own])} | {cells([r["inp"] for r in own])} |')
    return '\n'.join(lines) + '\n'


def over(records: list[dict], runs: int, lcp: float = LCP_LIMIT, inp: float = INP_LIMIT) -> list[str]:
    """One line for each screen and width whose median LCP or INP is over its limit, or that has a value for one of them in half of the runs or fewer."""
    lines = []
    for name, _, _ in SCREENS:
        for width in WIDTHS:
            own = [r for r in records if r['screen'] == name and r['width'] == width]
            faults = []
            for measure_name, key, limit in (('LCP', 'lcp', lcp), ('INP', 'inp', inp)):
                values = [r[key] for r in own if r[key] is not None]
                result = spread(values)
                if result is None or len(values) * 2 <= runs:
                    faults.append(f'{measure_name} has a value in {len(values)} of {runs} runs')
                elif result[0] > limit:
                    faults.append(f'{measure_name} median {result[0]:.1f} ms is over {limit} ms')
            if faults:
                lines.append(f'{name} {width}: ' + ', '.join(faults))
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description='LCP and INP of the main screens on the demo world (a report; with --gate a check)')
    parser.add_argument('--out', required=True, type=Path, help='folder for runs.json and table.md')
    parser.add_argument('--runs', type=int, default=5, help='runs per screen and width (default 5)')
    parser.add_argument('--no-throttle', action='store_true', help='full CPU and network speed (still a cold load)')
    parser.add_argument('--gate', action='store_true', help=f'exit code 1 when a median is over {LCP_LIMIT} ms LCP or {INP_LIMIT} ms INP, or a value is missing')
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error('--runs must be at least 1')
    throttle = None if args.no_throttle else THROTTLE
    chrome = pinned_chrome()
    started = time.monotonic()
    records = measure(args.runs, throttle, chrome)
    seconds = round(time.monotonic() - started)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'runs.json').write_text(json.dumps({'chrome': chrome, 'throttle': throttle, 'seconds': seconds, 'runs': records}, indent=1) + '\n', encoding='utf-8')
    text = table(records, args.runs, throttle, seconds)
    (args.out / 'table.md').write_text(text, encoding='utf-8')
    print(text, end='')
    if args.gate:
        failed = over(records, args.runs)
        for line in failed:
            print(line)
        if failed:
            return 1
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import venv_python
    venv_python.ensure()   # the app's venv, as check.sh picks it
    sys.exit(main(sys.argv[1:]))
