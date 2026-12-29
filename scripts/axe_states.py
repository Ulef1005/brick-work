"""axe-core over the built screen states (#1773): a report, and with --gate a check that fails on critical and serious findings (#1626).

    python3 scripts/axe_states.py --out DIR [SCREEN ...]   all built states of design/screens/states.json, or those of the named screens
        --approved       only the approved states
        --pairs pr|all   every state at the three pairs of the pull request run, or at all six pairs of width and theme (default: the state's own widths)
        --part I/N       only the I-th of N parts of the states
        --gate           exit code 1 when there is a critical or serious finding; the report is written first

Every state is rendered as the screenshot gate renders it (scripts/screen_gate.py: the same worlds, widths, themes and jobs), without the picture, and
axe-core's default rules run on the final page. States without JavaScript are left out (axe-core is a script). DIR gets findings.json (one record per
state, width, theme, rule and element) and summary.md. axe-core is the vendored not-mit/axe-core-4.14.1/axe.min.js, checked against its SHA-256."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import screen_gate  # noqa: E402

AXE_VERSION = '4.14.1'
AXE_SHA256 = '29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c'
AXE = ROOT / 'not-mit' / f'axe-core-{AXE_VERSION}' / 'axe.min.js'
REPORT = ("const r=await axe.run(document,{resultTypes:['violations']});return {version:axe.version,violations:r.violations.map(v=>({rule:v.id,impact:v.impact,"
          "help:v.help,nodes:v.nodes.map(n=>({target:n.target.join(' '),html:n.html.slice(0,200)}))}))}")
IMPACTS = ('critical', 'serious', 'moderate', 'minor')
JOB_KEYS = ('wait', 'script', 'max', 'sheet_below', 'javascript', 'no_tiles')   # as screen_gate.render()
ALL_PAIRS = tuple((width, theme) for width in (1440, 1024, 390) for theme in ('light', 'dark'))
PR_PAIRS = ((1440, 'light'), (1024, 'dark'), (390, 'dark'))   # the pull request run: every width once, both themes
PAIRS = {'pr': PR_PAIRS, 'all': ALL_PAIRS}   # the values of --pairs


def pinned_chrome() -> str:
    """The gate's Chrome (scripts/chrome.py pinned); ends the script with its message when there is none."""
    result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'chrome.py'), 'pinned'], capture_output=True, text=True)
    if result.returncode:
        sys.exit(result.stderr.strip() or 'no pinned Chrome')
    return result.stdout.strip()


def chosen(selected: list[str], approved: bool = False) -> list[dict]:
    """The built states with JavaScript, of the selected screens if any are named; `approved`: only the approved ones."""
    return [e for e in screen_gate.load()['states'] if e['built'] and e.get('javascript') is not False
            and (not approved or e.get('approved'))
            and (not selected or e['screen'] in selected or e['screen'].split('-')[0] in selected)]


def part(entries: list[dict], number: int, count: int) -> list[dict]:
    """The `number`-th (from 1) of `count` parts. The states are sorted by world and dealt round, so every part gets a like share of each world."""
    return sorted(entries, key=lambda e: e['world'])[number - 1::count]


def measure(entries: list[dict], chrome: str, pairs: tuple[tuple[int, str], ...] | None = None) -> tuple[list[dict], int]:
    """(findings, captures) of the given states: at exactly the (width, theme) `pairs`, else at every width of the state in every theme."""
    findings, captures = [], 0
    by_world: dict[str, list[dict]] = {}
    for entry in entries:
        by_world.setdefault(entry['world'], []).append(entry)
    for name, group in by_world.items():
        with screen_gate.world(name, sorted({e['path'] for e in group})) as base, tempfile.TemporaryDirectory(prefix='bw-axe-') as scratch:
            jobs, places = [], []
            for entry in group:
                own = pairs if pairs is not None else [(width, theme) for width in screen_gate.widths(entry) for theme in screen_gate.THEMES]
                for width, theme in own:
                    target = Path(scratch) / f'report-{len(jobs)}.json'
                    places.append((screen_gate.label(entry), width, theme, target))
                    jobs.append({'url': base + entry['path'], 'state': entry['screen'], 'out': str(target.with_suffix('.png')), 'width': width, 'theme': theme,
                                 'max': screen_gate.MAX_HEIGHT, **{k: entry[k] for k in JOB_KEYS if k in entry},
                                 'screenshot': False, 'report_files': [str(AXE)], 'report': REPORT, 'report_out': str(target)})
            screen_gate.run_jobs(jobs, scratch, chrome)
            captures += len(jobs)
            for state, width, theme, target in places:
                report = json.loads(target.read_text(encoding='utf-8'))
                if report['version'] != AXE_VERSION:
                    sys.exit(f'{state} {width} {theme}: axe-core {report["version"]} answered, not {AXE_VERSION}')
                findings += [{'state': state, 'width': width, 'theme': theme, 'rule': v['rule'], 'impact': v['impact'], 'element': n['target'], 'html': n['html']}
                             for v in report['violations'] for n in v['nodes']]
    return findings, captures


def rank(impact: str | None) -> int:
    return IMPACTS.index(impact) if impact in IMPACTS else len(IMPACTS)


def blocking(findings: list[dict]) -> list[dict]:
    """The findings that fail the gate: critical or serious."""
    return [f for f in findings if rank(f['impact']) <= rank('serious')]


def aggregate(findings: list[dict]) -> dict:
    """{'impacts': {impact: {'distinct', 'raw'}}, 'rules': [...], 'distinct': [...]}. Distinct is one (state, rule, element), whatever the widths and themes
    it occurs in; its impact, like a rule's, is the worst one seen. Rules and distinct findings are sorted by impact, rules then by their count."""
    distinct: dict[tuple, dict] = {}
    impacts = {i: {'distinct': 0, 'raw': 0} for i in IMPACTS}
    for f in findings:
        impacts.setdefault(f['impact'] or 'none', {'distinct': 0, 'raw': 0})['raw'] += 1
        d = distinct.setdefault((f['state'], f['rule'], f['element']), {'state': f['state'], 'rule': f['rule'], 'impact': f['impact'], 'element': f['element'], 'where': []})
        d['impact'] = min(d['impact'], f['impact'], key=rank)
        if (f['width'], f['theme']) not in d['where']:
            d['where'].append((f['width'], f['theme']))
    rules: dict[str, dict] = {}
    for d in distinct.values():
        impacts[d['impact'] or 'none']['distinct'] += 1
        r = rules.setdefault(d['rule'], {'rule': d['rule'], 'impact': d['impact'], 'elements': 0, 'states': set(), 'example': d['element']})
        r['impact'] = min(r['impact'], d['impact'], key=rank)
        r['elements'] += 1
        r['states'].add(d['state'])
    return {'impacts': impacts,
            'rules': sorted(({**r, 'states': len(r['states'])} for r in rules.values()), key=lambda r: (rank(r['impact']), -r['elements'], r['rule'])),
            'distinct': sorted(distinct.values(), key=lambda d: (rank(d['impact']), d['rule'], d['state'], d['element']))}


def code(text: str) -> str:
    """A selector as a code span that survives a table cell."""
    return '`' + text.replace('`', "'").replace('|', '\\|').replace('\n', ' ') + '`'


def where(places: list[tuple[int, str]]) -> str:
    """'1440 light/dark, 390 dark'"""
    by_width: dict[int, list[str]] = {}
    for width, theme in places:
        by_width.setdefault(width, []).append(theme)
    return ', '.join(f'{width} {"/".join(themes)}' for width, themes in by_width.items())


def lines(findings: list[dict]) -> list[str]:
    """One text line for each distinct (state, rule, element), with the widths and themes it occurs in."""
    return [f'{d["state"]} ({where(d["where"])}): {d["rule"]}, {d["impact"]}: {d["element"]}' for d in aggregate(findings)['distinct']]


def summary(result: dict) -> str:
    total = aggregate(result['findings'])
    lines = [f'# axe-core {result["version"]}: findings per screen state', '',
             f'Run time {result["seconds"]} s, {result["states"]} states, {result["captures"]} captures (state, width, theme).', '',
             '## By impact', '', 'Distinct: one state, rule and element. Raw: counted again in every width and theme.', '',
             '| Impact | Distinct | Raw |', '|---|---:|---:|']
    lines += [f'| {impact} | {n["distinct"]} | {n["raw"]} |' for impact, n in total['impacts'].items()]
    lines += ['', '## By rule', '', '| Rule | Impact | Distinct elements | States | Example |', '|---|---|---:|---:|---|']
    lines += [f'| {r["rule"]} | {r["impact"]} | {r["elements"]} | {r["states"]} | {code(r["example"])} |' for r in total['rules']]
    lines += ['', '## Distinct findings', '', '| State | Rule | Impact | Element | Widths and themes |', '|---|---|---|---|---|']
    lines += [f'| {d["state"]} | {d["rule"]} | {d["impact"]} | {code(d["element"])} | {where(d["where"])} |' for d in total['distinct']]
    return '\n'.join(lines) + '\n'


def part_option(text: str) -> tuple[int, int]:
    """(I, N) of `--part I/N`."""
    try:
        number, count = (int(piece) for piece in text.split('/'))
    except ValueError:
        raise argparse.ArgumentTypeError(f'must look like 2/4, not {text!r}')
    if not 1 <= number <= count:
        raise argparse.ArgumentTypeError(f'{text}: the part number runs from 1 to {count}')
    return number, count


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description='axe-core over the built screen states (a report; with --gate a check)')
    parser.add_argument('--out', required=True, type=Path, help='folder for findings.json and summary.md')
    parser.add_argument('--approved', action='store_true', help='only the approved states')
    parser.add_argument('--pairs', choices=sorted(PAIRS), help="widths and themes: the pull request's three pairs or all six (default: the state's own widths)")
    parser.add_argument('--part', type=part_option, metavar='I/N', help='only the I-th of N parts of the states (I from 1)')
    parser.add_argument('--gate', action='store_true', help='exit code 1 when there is a critical or serious finding')
    parser.add_argument('screens', nargs='*', metavar='SCREEN', help='a screen name or its number (default: all)')
    args = parser.parse_args(argv)
    found = hashlib.sha256(AXE.read_bytes()).hexdigest() if AXE.is_file() else 'no file'
    if found != AXE_SHA256:
        print(f'Refused: {AXE.relative_to(ROOT)} is not axe-core {AXE_VERSION} (SHA-256 {found}, expected {AXE_SHA256})')
        return 1
    entries = chosen(args.screens, args.approved)
    if not entries:
        print(f'No built{" and approved" if args.approved else ""} state matches ' + ' '.join(args.screens))
        return 1
    if args.part:
        entries = part(entries, *args.part)
        if not entries:
            print(f'Part {args.part[0]}/{args.part[1]} holds no state')
            return 1
    chrome = pinned_chrome()
    started = time.monotonic()
    findings, captures = measure(entries, chrome, PAIRS[args.pairs] if args.pairs else None)
    result = {'version': AXE_VERSION, 'seconds': round(time.monotonic() - started), 'states': len(entries), 'captures': captures, 'findings': findings}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'findings.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.out / 'summary.md').write_text(summary(result), encoding='utf-8')
    for impact, n in aggregate(findings)['impacts'].items():
        print(f'{impact}: {n["distinct"]} distinct, {n["raw"]} raw')
    print(f'{len(entries)} states, {captures} captures in {result["seconds"]} s; {args.out / "summary.md"}')
    if args.gate:
        expected = sum(len(PAIRS[args.pairs]) if args.pairs else len(screen_gate.widths(e)) * len(screen_gate.THEMES) for e in entries)
        if captures != expected:
            print(f'Failed: {captures} captures instead of {expected}')
            return 1
        failed = lines(blocking(findings))
        for line in failed:
            print(line)
        if failed:
            print(f'Failed: {len(failed)} critical or serious findings')
            return 1
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import venv_python
    venv_python.ensure()   # the app's venv, as check.sh picks it
    sys.exit(main(sys.argv[1:]))
