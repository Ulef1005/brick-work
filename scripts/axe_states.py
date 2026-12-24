"""axe-core over every built screen state (#1773): a measurement, run by hand; it gates nothing.

    python3 scripts/axe_states.py --out DIR [SCREEN ...]   all built states of design/screens/states.json, or those of the named screens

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


PAIRS = ()                                                             # throwaway (#1776): only these width and theme pairs


def pinned_chrome() -> str:
    """The gate's Chrome (scripts/chrome.py pinned); ends the script with its message when there is none."""
    result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'chrome.py'), 'pinned'], capture_output=True, text=True)
    if result.returncode:
        sys.exit(result.stderr.strip() or 'no pinned Chrome')
    return result.stdout.strip()


def chosen(selected: list[str]) -> list[dict]:
    return [e for e in screen_gate.load()['states'] if e['built'] and e.get('javascript') is not False
            and (not selected or e['screen'] in selected or e['screen'].split('-')[0] in selected)]


def measure(entries: list[dict], chrome: str) -> tuple[list[dict], int]:
    """(findings, captures) of every variant of the given states."""
    findings, captures = [], 0
    by_world: dict[str, list[dict]] = {}
    for entry in entries:
        by_world.setdefault(entry['world'], []).append(entry)
    for name, group in by_world.items():
        with screen_gate.world(name, sorted({e['path'] for e in group})) as base, tempfile.TemporaryDirectory(prefix='bw-axe-') as scratch:
            jobs, places = [], []
            for entry in group:
                for width in screen_gate.widths(entry):
                    for theme in screen_gate.THEMES:
                        if PAIRS and (width, theme) not in PAIRS:
                            continue
                        target = Path(scratch) / f'report-{len(jobs)}.json'
                        places.append((screen_gate.label(entry), width, theme, target))
                        jobs.append({'url': base + entry['path'], 'out': str(target.with_suffix('.png')), 'width': width, 'theme': theme,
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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description='axe-core over every built screen state (a measurement, not a gate)')
    parser.add_argument('--out', required=True, type=Path, help='folder for findings.json and summary.md')
    parser.add_argument('screens', nargs='*', metavar='SCREEN', help='a screen name or its number (default: all)')
    args = parser.parse_args(argv)
    found = hashlib.sha256(AXE.read_bytes()).hexdigest() if AXE.is_file() else 'no file'
    if found != AXE_SHA256:
        print(f'Refused: {AXE.relative_to(ROOT)} is not axe-core {AXE_VERSION} (SHA-256 {found}, expected {AXE_SHA256})')
        return 1
    entries = chosen(args.screens)
    if not entries:
        print('No built state matches ' + ' '.join(args.screens))
        return 1
    chrome = pinned_chrome()
    started = time.monotonic()
    findings, captures = measure(entries, chrome)
    result = {'version': AXE_VERSION, 'seconds': round(time.monotonic() - started), 'states': len(entries), 'captures': captures, 'findings': findings}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'findings.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.out / 'summary.md').write_text(summary(result), encoding='utf-8')
    for impact, n in aggregate(findings)['impacts'].items():
        print(f'{impact}: {n["distinct"]} distinct, {n["raw"]} raw')
    print(f'{len(entries)} states, {captures} captures in {result["seconds"]} s; {args.out / "summary.md"}')
    return 0


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import venv_python
    venv_python.ensure()   # the app's venv, as check.sh picks it
    sys.exit(main(sys.argv[1:]))
