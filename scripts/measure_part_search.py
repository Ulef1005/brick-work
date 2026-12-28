"""Measure the part search index and compare it with today's catalogue search.

Everything temporary goes into a `TemporaryDirectory()`, so a catalogue on a read-only mount is never written beside.

`tests/fixtures/part_queries_blind.csv` holds 15 descriptions that were a blind test once; near matches were built from its result, so it is
used up and no blind list any more. No synonym is tuned on it."""
import argparse
from contextlib import closing
import csv
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brickwork.core import add, part_search  # noqa: E402
from brickwork.core.connect import connect  # noqa: E402
from brickwork.store4.activate import activate  # noqa: E402
from brickwork.store4.errors import Store4Error  # noqa: E402

DEFAULT_QUERIES = ROOT / 'tests' / 'fixtures' / 'part_queries.csv'
_RELEASE = re.compile(r'^\d{4}-\d{2}$')
_MOULD = re.compile(r'^(\d+)[a-z]\d?$')
_PAGE = 500
_FIRST_PAGE = 50
_TOP = 20


def resolve_library(library_dir):
    """Return `{'release': ..., 'dir': Path}` for an LDraw release folder or its parent, or None when unset."""
    if library_dir is None:
        return None
    path = Path(library_dir).resolve()
    if (path / 'ldraw' / 'parts').is_dir():
        return {'release': path.name, 'dir': path}
    if not path.is_dir():
        raise FileNotFoundError(f'LDraw library folder does not exist: {path}')
    releases = sorted(
        (p for p in path.iterdir() if p.is_dir() and _RELEASE.fullmatch(p.name) and (p / 'ldraw' / 'parts').is_dir()),
        key=lambda p: p.name,
        reverse=True,
    )
    if not releases:
        raise FileNotFoundError(f'No YYYY-MM release with ldraw/parts found in {path}')
    return {'release': releases[0].name, 'dir': releases[0]}


def load_queries(path):
    """Read the stored descriptions CSV (`text,parts,note`)."""
    with open(path, encoding='utf-8', newline='') as f:
        return [
            dict(text=row['text'], parts=row['parts'].split(), note=row['note'])
            for row in csv.DictReader(f)
        ]


def normalise_number(number):
    """Drop a trailing mould letter (and optional single digit) while keeping composite numbers such as 3829c01 whole."""
    low = (number or '').strip().lower()
    match = _MOULD.fullmatch(low)
    return match.group(1) if match else low


def part_matches(hit_number, expected_number):
    """True when a returned part number matches an expected one, allowing mould letters or variants of a composite number."""
    hit = (hit_number or '').strip().lower()
    exp = (expected_number or '').strip().lower()
    if _MOULD.fullmatch(exp) or exp.isdigit():
        return normalise_number(hit) == normalise_number(exp)
    return hit == exp or (hit.startswith(exp) and not hit[len(exp)].isdigit())


def percentiles(values):
    """Median, 95th percentile and slowest value from a list of timings in milliseconds."""
    if not values:
        return dict(median_ms=0.0, p95_ms=0.0, max_ms=0.0)
    ordered = sorted(values)
    count = len(ordered)
    mid = count // 2
    median = ordered[mid] if count % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0
    p95_index = min(count - 1, max(0, math.ceil(0.95 * count) - 1))
    return dict(median_ms=median, p95_ms=ordered[p95_index], max_ms=ordered[-1])


def _read_meta(index_file):
    with closing(sqlite3.connect(Path(index_file).resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        return dict(db.execute('SELECT key, value FROM meta'))


def _find_rank_new(index_file, text, expected):
    """Return `(new_rank, seen_rank, first page result)` in the new search with prints left out: the 1-based place among the hits, and
    the place as a person sees it, the hits and then the near matches; each None when the part is not there."""
    first = part_search.search_index(index_file, text, prints=False, limit=_PAGE, offset=0)
    total = first['total']

    def place(rows, start):
        return next((idx for idx, row in enumerate(rows, start) if any(part_matches(row['number'], exp) for exp in expected)), None)

    rank = place(first['hits'], 1)
    offset = len(first['hits'])
    while rank is None and offset < total:
        page = part_search.search_index(index_file, text, prints=False, limit=_PAGE, offset=offset)
        if not page['hits']:
            break
        rank = place(page['hits'], offset + 1)
        offset += len(page['hits'])
    return rank, rank if rank is not None else place(first['near'], total + 1), first


def _find_rank_today(db, text, expected):
    """Return `(1-based rank or None, count)` in today's catalogue search (at most 100 rows)."""
    result = add.search(db, 'part', text, sort='number')
    for idx, item in enumerate(result['items'], 1):
        if any(part_matches(item.get('number'), exp) for exp in expected):
            return idx, result['count']
    return None, result['count']


def _open_today(tmp_dir, catalogue):
    """Open a temporary collection symlinked to `catalogue`, or return `(None, error text)` when activation fails."""
    db = None
    try:
        os.symlink(Path(catalogue).resolve(), tmp_dir / 'catalogue.db')
        db = connect(tmp_dir / 'brickwork.db')
        activate(db)
        return db, None
    except (sqlite3.Error, OSError, Store4Error) as exc:
        if db is not None:
            db.close()
        return None, str(exc)


def measure(catalogue, *, library=None, queries_path=DEFAULT_QUERIES, say=None):
    """Build the index in a temporary folder and return the full measurement dictionary."""
    catalogue = Path(catalogue).resolve()
    queries_path = Path(queries_path).resolve()
    ldraw = resolve_library(library)
    queries = load_queries(queries_path)

    with tempfile.TemporaryDirectory(prefix='bw-measure-part-search-') as tmp:
        tmp_dir = Path(tmp)
        index_file = tmp_dir / part_search.INDEX_NAME

        started = time.perf_counter()
        part_search.build(catalogue, index_file, ldraw=ldraw, say=say)
        build_seconds = time.perf_counter() - started

        meta = _read_meta(index_file)
        build_info = dict(
            seconds=build_seconds,
            index_size_bytes=index_file.stat().st_size,
            parts=int(meta['parts']),
            keywords=meta['keywords'] == '1',
            library_release=ldraw['release'] if ldraw else None,
            left_out_colours=json.loads(meta['left_out_colours']),
        )

        today_db, today_error = _open_today(tmp_dir, catalogue)
        today_available = today_db is not None
        try:
            if queries:
                part_search.search_index(index_file, queries[0]['text'], prints=False, limit=_FIRST_PAGE)

            results = []
            misses = []
            rises = []
            query_ms_list = []
            prefix_ms_list = []
            new_top20 = 0
            seen_top20 = 0
            today_top20 = 0

            for entry in queries:
                text = entry['text']
                expected = entry['parts']

                new_rank, seen_rank, first = _find_rank_new(index_file, text, expected)
                if new_rank is not None and new_rank <= _TOP:
                    new_top20 += 1
                if seen_rank is not None and seen_rank <= _TOP:
                    seen_top20 += 1

                today_rank, today_count = (None, None)
                if today_available:
                    today_rank, today_count = _find_rank_today(today_db, text, expected)
                    if today_rank is not None and today_rank <= _TOP:
                        today_top20 += 1

                if seen_rank is None or seen_rank > _TOP:
                    misses.append(dict(text=text, expected=expected, new_rank=new_rank, seen_rank=seen_rank, missing=first['missing']))

                t0 = time.perf_counter()
                part_search.search_index(index_file, text, prints=False, limit=_FIRST_PAGE)
                query_ms = (time.perf_counter() - t0) * 1000.0
                query_ms_list.append(query_ms)

                prefixes = []
                prev = None
                for end in range(1, len(text) + 1):
                    prefix = text[:end]
                    pt0 = time.perf_counter()
                    found = part_search.search_index(index_file, prefix, prints=False, limit=_FIRST_PAGE)
                    p_ms = (time.perf_counter() - pt0) * 1000.0
                    prefix_ms_list.append(p_ms)
                    step = dict(prefix=prefix, count=found['total'], missing=found['missing'], corrected=found['corrected'], ms=p_ms)
                    prefixes.append(step)
                    if (prev is not None and not step['missing'] and not prev['missing']
                            and step['corrected'] == prev['corrected'] and step['count'] > prev['count']):
                        rises.append(dict(
                            text=text,
                            before=prev['prefix'],
                            before_count=prev['count'],
                            after=step['prefix'],
                            after_count=step['count'],
                        ))
                    prev = step

                tokens = text.split()
                word_steps = []
                for idx in range(1, len(tokens) + 1):
                    word_query = ' '.join(tokens[:idx]) + ' '
                    found = part_search.search_index(index_file, word_query, prints=False, limit=0)
                    word_steps.append(dict(word=tokens[idx - 1], query=word_query, count=found['total'], missing=found['missing']))

                results.append(dict(
                    text=text,
                    expected=expected,
                    note=entry['note'],
                    new_rank=new_rank,
                    seen_rank=seen_rank,
                    new_total=first['total'],
                    today_rank=today_rank,
                    today_count=today_count,
                    missing=first['missing'],
                    corrected=first['corrected'],
                    query_ms=query_ms,
                    words=word_steps,
                    prefixes=prefixes,
                ))
        finally:
            if today_db is not None:
                today_db.close()

    return dict(
        catalogue=str(catalogue),
        queries_file=str(queries_path),
        query_count=len(queries),
        build=build_info,
        today_available=today_available,
        today_error=today_error,
        top20=dict(new=new_top20, seen=seen_top20, today=today_top20 if today_available else None, total=len(queries)),
        missed=misses,
        timings=dict(queries=percentiles(query_ms_list), prefixes=percentiles(prefix_ms_list)),
        narrowing=dict(rise_count=len(rises), rises=rises),
        results=results,
    )


def format_report(report):
    """Format the measurement dictionary as human-readable lines."""
    build = report['build']
    left_out = ', '.join(build['left_out_colours']) if build['left_out_colours'] else 'none'
    lines = [
        f"build time: {build['seconds']:.2f} s",
        f"index size: {build['index_size_bytes']} bytes",
        f"parts: {build['parts']}",
        f"keywords: {'yes' if build['keywords'] else 'no'}",
        f"colour names left out: {left_out}",
    ]
    if not report['today_available']:
        lines.append(f"Today's search could not be measured: {report['today_error']}")

    total = report['top20']['total']
    new_hits = report['top20']['new']
    today = f"{report['top20']['today']} of {total} today" if report['today_available'] else 'today unavailable'
    lines.append(f"found among the first 20: {today}, {new_hits} of {total} new, {report['top20']['seen']} of {total} with near matches")

    if report['missed']:
        lines.append('missed by new search:')
        for row in report['missed']:
            where = f"place {row['seen_rank']}" if row['seen_rank'] is not None else 'not found'
            if row['missing']:
                where += f" (missing: {', '.join(row['missing'])})"
            lines.append(f"  {row['text']}: {where}")

    q_time = report['timings']['queries']
    p_time = report['timings']['prefixes']
    lines.append(
        f"search time ({total} descriptions, first page {_FIRST_PAGE}): "
        f"median {q_time['median_ms']:.2f} ms, 95% {q_time['p95_ms']:.2f} ms, slowest {q_time['max_ms']:.2f} ms"
    )
    lines.append(
        f"prefix time (all prefixes): "
        f"median {p_time['median_ms']:.2f} ms, 95% {p_time['p95_ms']:.2f} ms, slowest {p_time['max_ms']:.2f} ms"
    )

    lines.append('counts after each finished word:')
    for row in report['results']:
        chain = ' > '.join(f"{step['word']} {step['count']}" for step in row['words'])
        lines.append(f"  {row['text']}: {chain}")

    corrected_rows = [row for row in report['results'] if row.get('corrected')]
    if corrected_rows:
        lines.append('corrected:')
        for row in corrected_rows:
            pairs = ', '.join(f"{c['typed']} -> {c['word']}" for c in row['corrected'])
            lines.append(f"  {row['text']}: {pairs}")

    rise_count = report['narrowing']['rise_count']
    lines.append(f"narrowing: {rise_count} {'rise' if rise_count == 1 else 'rises'}")
    for rise in report['narrowing']['rises']:
        lines.append(
            f"  {rise['text']}: {rise['before']!r} ({rise['before_count']}) -> {rise['after']!r} ({rise['after_count']})"
        )
    return '\n'.join(lines)


def _parse_args(argv):
    parser = argparse.ArgumentParser(description='Measure the part search index against stored descriptions.')
    parser.add_argument('catalogue', help='Path to catalogue.db (may be read-only).')
    parser.add_argument('--library', default=None, help='Unpacked LDraw release directory or folder of YYYY-MM releases.')
    parser.add_argument('--queries', default=str(DEFAULT_QUERIES),
                        help='CSV of descriptions (default: tests/fixtures/part_queries.csv). tests/fixtures/part_queries_blind.csv holds '
                             '15 descriptions that were a blind test once; near matches were built from its result, so it is used up and '
                             'no blind list any more. No synonym is tuned on it.')
    parser.add_argument('--json', action='store_true', help='Print one JSON object instead of text lines.')
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_args(argv)
    report = measure(
        args.catalogue,
        library=args.library,
        queries_path=args.queries,
        say=None if args.json else print,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
