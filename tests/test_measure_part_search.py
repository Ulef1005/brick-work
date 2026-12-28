"""Tests for the stored part search descriptions and the measuring script (#1969)."""
from contextlib import closing
import csv
import importlib.util
import json
from pathlib import Path
import re
import sqlite3

from brickwork.core import part_search as ps
from tests.store4_mint_fixtures import build_catalogue
from tests.test_part_search import check_narrowing

ROOT = Path(__file__).resolve().parents[1]
QUERIES = ROOT / 'tests' / 'fixtures' / 'part_queries.csv'
USED_UP = ROOT / 'tests' / 'fixtures' / 'part_queries_blind.csv'

spec = importlib.util.spec_from_file_location('measure_part_search', ROOT / 'scripts' / 'measure_part_search.py')
mps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mps)


def _snapshot(folder):
    entries = sorted(p.name for p in folder.iterdir())
    files = {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file()}
    return entries, files


def _check_rows(path, count):
    with open(path, encoding='utf-8', newline='') as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert header == ['text', 'parts', 'note']
    assert len(rows) == count
    seen_texts, seen_rows = set(), set()
    for row in rows:
        assert len(row) == 3
        text, parts, note = row
        assert text and text == text.strip()
        assert parts and parts == parts.strip()
        assert note and note == note.strip()
        assert re.fullmatch(r'\S+( \S+)*', parts), parts
        low_text = text.lower()
        assert low_text not in seen_texts, text
        seen_texts.add(low_text)
        low_row = tuple(cell.lower() for cell in row)
        assert low_row not in seen_rows, row
        seen_rows.add(low_row)
        for part in parts.split():
            norm = mps.normalise_number(part)
            assert norm and any(ch.isdigit() for ch in norm), part
            assert part.lower() not in low_text, (text, part)
            assert norm not in low_text, (text, part)
    assert mps.load_queries(path) == [dict(text=t, parts=p.split(), note=n) for t, p, n in rows]


def test_the_fixture_has_40_well_formed_rows():
    _check_rows(QUERIES, 40)


def test_the_used_up_list_no_blind_list_any_more_has_15_well_formed_rows():
    assert USED_UP.parent == QUERIES.parent
    _check_rows(USED_UP, 15)


def test_the_rank_with_near_matches_is_counted_after_the_hits(tmp_path, capsys):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(
        cat_dir,
        extra_dump={
            'part_categories': [[9901, 'Syn Widgets']],
            'parts': [['99901', 'Qzor Blimf Vudge', 9901, 'Plastic'], ['99902', 'Qzor Vudge', 9901, 'Plastic']],
        },
    )
    queries_file = tmp_path / 'queries.csv'
    queries_file.write_text('text,parts,note\nqzor blimf vudge,99902,near test\n', encoding='utf-8')

    assert mps.main([str(catalogue), '--queries', str(queries_file), '--json']) == 0
    data = json.loads(capsys.readouterr().out)
    row = data['results'][0]
    assert row['new_rank'] is None and row['seen_rank'] == 2 and row['new_total'] == 1
    assert data['top20']['new'] == 0 and data['top20']['seen'] == 1 and data['missed'] == []

    assert mps.main([str(catalogue), '--queries', str(queries_file)]) == 0
    assert '0 of 1 new, 1 of 1 with near matches' in capsys.readouterr().out


def test_number_matching_handles_mould_letters_and_composite_numbers():
    assert mps.normalise_number('3794b') == '3794'
    assert mps.normalise_number('3794a1') == '3794'
    assert mps.normalise_number('3829c01') == '3829c01'
    assert mps.part_matches('3794b', '3794')
    assert mps.part_matches('3794', '3794')
    assert mps.part_matches('3829c01', '3829c01')
    assert mps.part_matches('3829c01a', '3829c01')
    assert not mps.part_matches('3829', '3829c01')
    assert not mps.part_matches('3829c02', '3829c01')
    assert not mps.part_matches('3829c010', '3829c01')


def test_script_runs_without_touching_the_catalogue_and_prints_text_and_json(tmp_path, capsys):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(cat_dir)
    before = _snapshot(cat_dir)

    assert mps.main([str(catalogue)]) == 0
    out = capsys.readouterr().out
    for expected in (
        'build time:',
        'index size:',
        'parts:',
        'keywords: no',
        'colour names left out:',
        'found among the first 20:',
        'search time (40 descriptions, first page 50):',
        'prefix time (all prefixes):',
        'counts after each finished word:',
        ' > ',
        'narrowing: 0 rises',
    ):
        assert expected in out
    assert _snapshot(cat_dir) == before

    assert mps.main([str(catalogue), '--json']) == 0
    raw = capsys.readouterr().out
    data = json.loads(raw)
    assert data['query_count'] == 40
    assert data['build']['parts'] > 0
    assert data['build']['keywords'] is False
    assert data['top20']['total'] == 40
    assert data['narrowing']['rise_count'] == 0
    assert len(data['results']) == 40
    corrected_rows = [row for row in data['results'] if row['corrected']]
    assert ('corrected:' in out) == bool(corrected_rows)
    for row in corrected_rows:
        for item in row['corrected']:
            assert f"{item['typed']} -> {item['word']}" in out
    for row in data['results']:
        assert 'corrected' in row
        assert len(row['prefixes']) == len(row['text'])
        for step in row['prefixes']:
            assert {'prefix', 'count', 'missing', 'corrected', 'ms'} <= set(step)
    assert _snapshot(cat_dir) == before


def test_all_40_descriptions_narrow_with_and_without_synonyms(tmp_path, monkeypatch):
    queries = mps.load_queries(QUERIES)
    assert len(queries) == 40
    parts = []
    for idx, row in enumerate(queries):
        parts.append([f'99{idx:03d}', 'Syn ' + row['text'], 9901, 'Plastic'])
        toks = row['text'].split()
        if len(toks) >= 2:
            parts.append([f'99{100 + idx:03d}', 'Syn ' + toks[0] + ' qzprefix', 9901, 'Plastic'])
        if len(toks) >= 3:
            parts.append([f'99{200 + idx:03d}', 'Syn ' + ' '.join(toks[:2]) + ' qzmid', 9901, 'Plastic'])
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(cat_dir, extra_dump={'part_categories': [[9901, 'Syn Widgets']], 'parts': parts})

    plain_index = tmp_path / 'plain.db'
    ps.build(catalogue, plain_index)
    matched = 0
    fell = 0
    for row in queries:
        check_narrowing(plain_index, row['text'])
        final = ps.search_index(plain_index, row['text'], prints=False, limit=0)
        if not final['missing'] and final['total'] > 0:
            matched += 1
        tokens = row['text'].split()
        prev = None
        dropped = False
        for idx in range(1, len(tokens) + 1):
            step = ps.search_index(plain_index, ' '.join(tokens[:idx]) + ' ', prints=False, limit=0)
            if not step['missing']:
                if prev is not None and step['total'] < prev:
                    dropped = True
                prev = step['total']
        if dropped:
            fell += 1
    assert matched >= 30
    assert fell >= 20

    with closing(sqlite3.connect(catalogue)) as db:
        names = [r[0] for r in db.execute("SELECT name FROM item WHERE kind='part' ORDER BY id LIMIT 3")]
    assert names
    aliases = {
        name: phrases
        for name, phrases in zip(names, (('cheese', 'slope'), ('jumper', 'headlight'), ('barrel', 'croissant', 'wheel')))
    }
    monkeypatch.setattr(ps, 'synonym_phrases', lambda name, category, rows: aliases.get(name, ()))
    syn_index = tmp_path / 'synonyms.db'
    ps.build(catalogue, syn_index)
    for row in queries:
        check_narrowing(syn_index, row['text'])


def test_corrected_step_is_not_a_rise_and_is_printed(tmp_path, capsys):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(
        cat_dir,
        extra_dump={
            'part_categories': [[9901, 'Syn Widgets']],
            'parts': [
                ['99901', 'Qwrty Xyloqxbar', 9901, 'Plastic'],
                ['99902', 'Qwrty Xyloqy One', 9901, 'Plastic'],
                ['99903', 'Qwrty Xyloqy Two', 9901, 'Plastic'],
            ],
        },
    )
    queries_file = tmp_path / 'queries.csv'
    queries_file.write_text('text,parts,note\nxyloqx qwrty,99902,correction test\n', encoding='utf-8')

    assert mps.main([str(catalogue), '--queries', str(queries_file)]) == 0
    out = capsys.readouterr().out
    assert 'corrected:' in out
    assert 'xyloqx -> xyloqy' in out
    assert 'narrowing: 0 rises' in out

    assert mps.main([str(catalogue), '--queries', str(queries_file), '--json']) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['narrowing']['rise_count'] == 0
    row = data['results'][0]
    assert row['corrected'] == [{'typed': 'xyloqx', 'word': 'xyloqy'}]
    before_space = next(step for step in row['prefixes'] if step['prefix'] == 'xyloqx')
    after_space = next(step for step in row['prefixes'] if step['prefix'] == 'xyloqx ')
    assert before_space['missing'] == [] and after_space['missing'] == []
    assert before_space['corrected'] == [] and after_space['corrected'] == [{'typed': 'xyloqx', 'word': 'xyloqy'}]
    assert after_space['count'] > before_space['count']
