"""Measure conversion of single part shapes in a private temporary folder (#1969, #1985).

Everything temporary goes into a `TemporaryDirectory()`, `BW_MEDIA_PATH` is pointed at it and
`BW_READ_ONLY` is cleared for the run, so a live server's catalogue and media folder are never written to."""
import argparse
import json
import os
from pathlib import Path
import random
import resource
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brickwork.core import part_shape, part_tree  # noqa: E402
from brickwork.core.media import media_root  # noqa: E402
from brickwork.ldraw3d import CONVERTER_VERSION  # noqa: E402
from scripts import measure_part_search  # noqa: E402

DEFAULT_COUNT = 200
DEFAULT_SEED = 1969
PROGRESS_EVERY = 20
SLOWEST_LIMIT = 5
THRESHOLD_SECONDS = 3.0


def _load_candidates(db):
    """Load eligible non-retired parts (prints included) with inventory usage and tree group."""
    uses_by_item = dict(
        db.execute('SELECT item_id, COUNT(DISTINCT inventory_id) FROM catalogue.inventory_part GROUP BY item_id')
    )
    rows = db.execute(
        'SELECT i.id, i.born_key, i.name, c.name '
        'FROM catalogue.item i '
        'LEFT JOIN catalogue.part_category c ON c.id = i.category_id '
        "WHERE i.born_namespace='parts' AND i.retired_at IS NULL "
        'ORDER BY i.born_key, i.id'
    )
    candidates = []
    for item_id, number, name, category in rows:
        candidates.append({
            'item_id': item_id,
            'number': number or '',
            'name': name or '',
            'uses': uses_by_item.get(item_id, 0),
            'group': part_tree.group_of(category or ''),
        })
    return candidates


def select_parts(db, *, count=DEFAULT_COUNT, seed=DEFAULT_SEED):
    """Select up to `count` parts: half most used, half spread round-robin over `part_tree.GROUPS`."""
    if count <= 0:
        return []
    candidates = _load_candidates(db)
    most_used_target = (count + 1) // 2
    spread_target = count - most_used_target

    by_usage = sorted(candidates, key=lambda row: (-row['uses'], row['number'], row['item_id']))
    selected = [{**row, 'half': 'most_used'} for row in by_usage[:most_used_target]]
    taken = {row['item_id'] for row in selected}

    pools = {group: [] for group in part_tree.GROUPS}
    for row in candidates:
        if row['item_id'] not in taken:
            pools[row['group']].append(row)

    rng = random.Random(seed)
    group_names = tuple(part_tree.GROUPS)
    for group in group_names:
        pool = pools[group]
        pool.sort(key=lambda row: (row['number'], row['item_id']))
        rng.shuffle(pool)

    spread = []
    while len(spread) < spread_target:
        picked = False
        for group in group_names:
            if len(spread) >= spread_target:
                break
            if pools[group]:
                spread.append({**pools[group].pop(), 'half': 'spread'})
                picked = True
        if not picked:
            break

    return selected + spread


def _peak_memory_mb():
    """Peak resident memory of converter child processes in MB."""
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    divisor = 1024 * 1024 if sys.platform == 'darwin' else 1024
    return rss / divisor


def _stats(values):
    raw = measure_part_search.percentiles(values)
    return {'median': raw['median_ms'], 'p95': raw['p95_ms'], 'max': raw['max_ms']}


def _summarise(rows):
    total = len(rows)
    own = sum(1 for row in rows if row['outcome'] == 'own')
    plain = sum(1 for row in rows if row['outcome'] == 'plain')
    with_shape = own + plain
    none = sum(1 for row in rows if row['outcome'] == 'none')
    failed = sum(1 for row in rows if row['outcome'] == 'failed')

    def share(part):
        return (part * 100.0 / total) if total else 0.0

    return {
        'total': total,
        'with_shape': with_shape,
        'with_shape_pct': share(with_shape),
        'own': own,
        'own_pct': share(own),
        'plain': plain,
        'plain_pct': share(plain),
        'none': none,
        'none_pct': share(none),
        'failed': failed,
        'failed_pct': share(failed),
    }


def _convert_one(db, row, ldraw, root):
    started = time.perf_counter()
    result = part_shape.convert(db, row['item_id'], library=ldraw)
    elapsed = time.perf_counter() - started
    state = result['state']
    record = {
        'item_id': row['item_id'],
        'number': row['number'],
        'name': row['name'],
        'uses': row['uses'],
        'group': row['group'],
        'half': row['half'],
        'state': state,
        'shape': result['shape'],
        'ldraw_number': result['number'],
        'seconds': None,
        'glb_bytes': None,
        'glb_gz_bytes': None,
        'message': None,
    }
    if state == 'ready':
        record['outcome'] = 'own' if result['shape'] == 'own' else 'plain'
        record['seconds'] = elapsed
        record['glb_bytes'] = (root / result['file']).stat().st_size
        record['glb_gz_bytes'] = (root / result['gz']).stat().st_size
    elif state == 'none':
        record['outcome'] = 'none'
    else:
        record['outcome'] = 'failed'
        record['message'] = result['message'] or ('busy' if state == 'busy' else state)
    return record


def measure(catalogue, library, *, count=DEFAULT_COUNT, seed=DEFAULT_SEED, say=None):
    """Convert sampled parts in a private temporary folder and return the measurement dictionary."""
    catalogue = Path(catalogue).resolve()
    if not catalogue.is_file():
        raise FileNotFoundError(f'Catalogue file does not exist: {catalogue}')
    resolved = measure_part_search.resolve_library(library)
    ldraw = {'release': resolved['release'], 'dir': resolved['dir'] / 'ldraw'}

    old_media = os.environ.get('BW_MEDIA_PATH')
    old_read_only = os.environ.get('BW_READ_ONLY')
    try:
        with tempfile.TemporaryDirectory(prefix='bw-measure-part-shapes-') as tmp:
            tmp_dir = Path(tmp).resolve()
            os.environ['BW_MEDIA_PATH'] = str(tmp_dir)
            os.environ.pop('BW_READ_ONLY', None)
            db, open_error = measure_part_search._open_today(tmp_dir, catalogue)
            if db is None:
                raise RuntimeError(f'Could not open catalogue: {open_error}')
            try:
                root = Path(media_root(db)).resolve()
                if not root.is_relative_to(tmp_dir):
                    raise RuntimeError(f'Media root {root} is outside temporary folder {tmp_dir}')

                chosen = select_parts(db, count=count, seed=seed)
                total = len(chosen)
                results = []
                for idx, row in enumerate(chosen, 1):
                    results.append(_convert_one(db, row, ldraw, root))
                    if say is not None and (idx % PROGRESS_EVERY == 0 or idx == total):
                        say(f'converted {idx} of {total}')
            finally:
                db.close()
    finally:
        if old_media is None:
            os.environ.pop('BW_MEDIA_PATH', None)
        else:
            os.environ['BW_MEDIA_PATH'] = old_media
        if old_read_only is None:
            os.environ.pop('BW_READ_ONLY', None)
        else:
            os.environ['BW_READ_ONLY'] = old_read_only

    converted = [row for row in results if row['outcome'] in ('own', 'plain')]
    times = _stats([row['seconds'] for row in converted])
    glb_sizes = _stats([row['glb_bytes'] for row in converted])
    gz_sizes = _stats([row['glb_gz_bytes'] for row in converted])
    slowest = sorted(converted, key=lambda row: (-row['seconds'], row['number']))[:SLOWEST_LIMIT]
    without_shape = [
        {'number': row['number'], 'name': row['name'], 'half': row['half']}
        for row in results
        if row['outcome'] == 'none'
    ]
    failed = [
        {'number': row['number'], 'name': row['name'], 'message': row['message'], 'half': row['half']}
        for row in results
        if row['outcome'] == 'failed'
    ]

    return {
        'catalogue': str(catalogue),
        'library_release': ldraw['release'],
        'converter_version': CONVERTER_VERSION,
        'count_requested': count,
        'seed': seed,
        'parts_measured': len(results),
        'counts': {
            'all': _summarise(results),
            'most_used': _summarise([row for row in results if row['half'] == 'most_used']),
            'spread': _summarise([row for row in results if row['half'] == 'spread']),
        },
        'timings_s': times,
        'glb_bytes': glb_sizes,
        'glb_gz_bytes': gz_sizes,
        'peak_memory_mb': _peak_memory_mb(),
        'slowest': [
            {'number': row['number'], 'name': row['name'], 'seconds': row['seconds'], 'half': row['half'], 'shape': row['shape']}
            for row in slowest
        ],
        'without_shape': without_shape,
        'failed': failed,
        'over_3s': times['p95'] > THRESHOLD_SECONDS,
        'results': results,
    }


def _format_count_line(label, summary):
    return (
        f"{label} ({summary['total']}): "
        f"shape {summary['with_shape']} ({summary['with_shape_pct']:.1f}%; "
        f"own {summary['own']}, {summary['own_pct']:.1f}%; "
        f"plain {summary['plain']}, {summary['plain_pct']:.1f}%), "
        f"none {summary['none']} ({summary['none_pct']:.1f}%), "
        f"failed {summary['failed']} ({summary['failed_pct']:.1f}%)"
    )


def format_report(report):
    """Format the measurement dictionary as plain text lines."""
    counts = report['counts']
    converted = counts['all']['with_shape']
    times = report['timings_s']
    glb = report['glb_bytes']
    gz = report['glb_gz_bytes']

    lines = [
        f"library release: {report['library_release']}",
        f"converter version: {report['converter_version']}",
        _format_count_line('all parts', counts['all']),
        _format_count_line('most used', counts['most_used']),
        _format_count_line('other groups', counts['spread']),
        (
            f"conversion time ({converted} converted): "
            f"median {times['median']:.2f} s, 95% {times['p95']:.2f} s, slowest {times['max']:.2f} s"
        ),
        (
            f"GLB size: median {glb['median']:.0f} bytes, 95% {glb['p95']:.0f} bytes, "
            f"largest {glb['max']:.0f} bytes"
        ),
        (
            f"GLB.gz size: median {gz['median']:.0f} bytes, 95% {gz['p95']:.0f} bytes, "
            f"largest {gz['max']:.0f} bytes"
        ),
        f"peak memory: {report['peak_memory_mb']:.1f} MB",
    ]

    if report['slowest']:
        lines.append('slowest parts:')
        for row in report['slowest']:
            lines.append(f"  {row['number']} {row['name']}: {row['seconds']:.2f} s")
    else:
        lines.append('slowest parts: none')

    if report['without_shape']:
        lines.append('parts without a shape:')
        for row in report['without_shape']:
            lines.append(f"  {row['number']} {row['name']}")
    else:
        lines.append('parts without a shape: none')

    if report['failed']:
        lines.append('parts that failed:')
        for row in report['failed']:
            lines.append(f"  {row['number']} {row['name']}: {row['message']}")
    else:
        lines.append('parts that failed: none')

    lines.append(
        f"19 of 20 parts are ready within {times['p95']:.2f} s; "
        f"more than 3 s: {'yes' if report['over_3s'] else 'no'}"
    )
    return '\n'.join(lines)


def _parse_args(argv):
    parser = argparse.ArgumentParser(description='Measure single part shape conversion.')
    parser.add_argument('catalogue', help='Path to catalogue.db (may be read-only).')
    parser.add_argument('--library', required=True, help='Unpacked LDraw release directory or folder of YYYY-MM releases.')
    parser.add_argument('--count', type=int, default=DEFAULT_COUNT, help=f'Number of parts to measure (default: {DEFAULT_COUNT}).')
    parser.add_argument('--seed', type=int, default=DEFAULT_SEED, help=f'Random seed for group sampling (default: {DEFAULT_SEED}).')
    parser.add_argument('--json', dest='json_path', default=None, help='Write the measurement dictionary as JSON to this file.')
    args = parser.parse_args(argv)
    if args.count < 0:
        parser.error('--count must be 0 or more')
    return args


def _progress(message):
    print(message, file=sys.stderr, flush=True)


def main(argv=None):
    args = _parse_args(argv)
    report = measure(
        args.catalogue,
        args.library,
        count=args.count,
        seed=args.seed,
        say=_progress,
    )
    if args.json_path is not None:
        json_path = Path(args.json_path)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(format_report(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
