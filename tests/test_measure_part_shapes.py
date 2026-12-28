"""Tests for the part shape measuring script (#1969, #1985). No network."""
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3

import pytest

from brickwork.core import part_shape
from brickwork.ldraw3d import CONVERTER_VERSION
from tests.store4_mint_fixtures import build_catalogue

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_LDRAW = ROOT / 'tests' / 'fixtures' / 'model3d' / 'ldraw'

AUTHOR = '0 Author: Jane Doe [jdoe]\n'
LICENCE = '0 !LICENSE Licensed under CC BY 4.0 : see CAreadme.txt\n'
PART = '0 !LDRAW_ORG Part\n'
BOX = '4 16 0 0 0 20 0 0 20 0 20 0 0 20\n2 24 0 0 0 20 0 0\n'
EDGE_ONLY = '2 24 0 0 0 20 0 0\n'

spec = importlib.util.spec_from_file_location('measure_part_shapes', ROOT / 'scripts' / 'measure_part_shapes.py')
mps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mps)


def _snapshot(folder):
    entries = sorted(p.name for p in folder.iterdir())
    files = {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file()}
    return entries, files


def _write_part(release_dir, number, body=BOX):
    parts_dir = release_dir / 'ldraw' / 'parts'
    parts_dir.mkdir(parents=True, exist_ok=True)
    (parts_dir / f'{number}.dat').write_text(f'0 Syn {number}\n{PART}{AUTHOR}{LICENCE}{body}', encoding='utf-8')


def _make_library(base_dir, release='2025-01'):
    release_dir = base_dir / release
    shutil.copytree(FIXTURE_LDRAW, release_dir / 'ldraw')
    (release_dir / 'ldraw' / 'parts').mkdir(exist_ok=True)
    return release_dir


def _item_ids(catalogue):
    with closing(sqlite3.connect(catalogue)) as db:
        return {
            row[1]: row[0]
            for row in db.execute("SELECT id, born_key FROM item WHERE born_namespace='parts'")
        }


def _ensure_inventories(db, count):
    inv_ids = [
        row[0]
        for row in db.execute(
            'SELECT DISTINCT inventory_id FROM inventory_part ORDER BY inventory_id LIMIT ?',
            (count,),
        )
    ]
    if len(inv_ids) >= count:
        return inv_ids
    sample = db.execute(
        'SELECT item_id, ordinal, rb_inventory_id, build_id, digest, bl_digest, '
        'part_lines, figure_lines, set_lines, retired_at FROM inventory LIMIT 1'
    ).fetchone()
    if sample is None:
        return inv_ids
    (item_id, ordinal, rb_inventory_id, build_id, digest, bl_digest,
     part_lines, figure_lines, set_lines, retired_at) = sample
    next_id = db.execute('SELECT COALESCE(MAX(id), 0) + 1 FROM inventory').fetchone()[0]
    next_version = db.execute('SELECT COALESCE(MAX(version), 0) + 1 FROM inventory').fetchone()[0]
    while len(inv_ids) < count:
        db.execute(
            'INSERT INTO inventory ('
            'id, item_id, version, ordinal, is_latest, rb_inventory_id, build_id, '
            'digest, bl_digest, part_lines, figure_lines, set_lines, retired_at'
            ') VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                next_id, item_id, next_version, ordinal, rb_inventory_id, build_id,
                digest, bl_digest, part_lines, figure_lines, set_lines, retired_at,
            ),
        )
        inv_ids.append(next_id)
        next_id += 1
        next_version += 1
    return inv_ids


def _add_usage(catalogue, item_id, count):
    with closing(sqlite3.connect(catalogue)) as db:
        sample = db.execute('SELECT color_id, is_spare, quantity FROM inventory_part LIMIT 1').fetchone()
        inv_ids = _ensure_inventories(db, count)
        assert sample is not None and len(inv_ids) == count
        color_id, is_spare, quantity = sample
        db.executemany(
            'INSERT INTO inventory_part (inventory_id, item_id, color_id, is_spare, quantity) '
            'VALUES (?, ?, ?, ?, ?)',
            [(inv_id, item_id, color_id, is_spare, quantity) for inv_id in inv_ids],
        )
        db.commit()


def _keep_only_parts(catalogue, keep_keys):
    """Remove other part rows from the test fixture catalogue so only `keep_keys` are sampled."""
    with closing(sqlite3.connect(catalogue)) as db:
        marks = ','.join('?' for _ in keep_keys)
        params = tuple(keep_keys)
        unwanted_sql = f"SELECT id FROM item WHERE born_namespace='parts' AND born_key NOT IN ({marks})"
        for table, col in (
            ('inventory_part', 'item_id'),
            ('inventory_figure', 'item_id'),
            ('inventory_set', 'item_id'),
            ('element', 'item_id'),
            ('part_relationship', 'child_item_id'),
            ('part_relationship', 'parent_item_id'),
            ('picture_url', 'item_id'),
            ('item_link', 'item_id'),
            ('ldraw_part', 'item_id'),
            ('inventory', 'item_id'),
        ):
            db.execute(f'DELETE FROM {table} WHERE {col} IN ({unwanted_sql})', params)
        db.execute(f"DELETE FROM item WHERE born_namespace='parts' AND born_key NOT IN ({marks})", params)
        db.commit()


def _build_four_part_setup(tmp_path):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(
        cat_dir,
        extra_dump={
            'part_categories': [
                [9901, 'Bricks'],
                [9902, 'Plates'],
                [9903, 'Tiles'],
                [9904, 'Technic Beams'],
                [9905, 'Unlisted Category'],
            ],
            'parts': [
                ['syn-own', 'Syn Own Shape', 9901, 'Plastic'],
                ['syn-plain', 'Syn Plain Print', 9902, 'Plastic'],
                ['syn-none', 'Syn No Shape', 9903, 'Plastic'],
                ['syn-broken', 'Syn Broken Shape', 9904, 'Plastic'],
                # Kept in Other so count=4 picks syn-none (Tiles) and syn-broken (Technic) while syn-plain keeps its base.
                ['syn-base', 'Syn Plain Base', 9905, 'Plastic'],
            ],
            'part_relationships': [
                ['P', 'syn-plain', 'syn-base'],
            ],
        },
    )
    ids = _item_ids(catalogue)
    _add_usage(catalogue, ids['syn-own'], 2)
    _add_usage(catalogue, ids['syn-plain'], 1)
    _keep_only_parts(catalogue, ('syn-own', 'syn-plain', 'syn-none', 'syn-broken', 'syn-base'))

    lib_root = tmp_path / 'ldraw-root'
    release_dir = _make_library(lib_root, '2025-01')
    _write_part(release_dir, 'syn-own', BOX)
    _write_part(release_dir, 'syn-base', BOX)
    _write_part(release_dir, 'syn-broken', EDGE_ONLY)
    return cat_dir, catalogue, lib_root, release_dir


def test_counts_shares_output_json_and_isolation(tmp_path, monkeypatch, capsys):
    cat_dir, catalogue, lib_root, release_dir = _build_four_part_setup(tmp_path)
    media_dir = tmp_path / 'live-media'
    media_dir.mkdir()
    (media_dir / 'keep.txt').write_text('keep', encoding='utf-8')
    media_before = _snapshot(media_dir)
    cat_before = _snapshot(cat_dir)

    monkeypatch.setenv('BW_MEDIA_PATH', str(media_dir))
    monkeypatch.setenv('BW_READ_ONLY', '1')
    json_path = tmp_path / 'out' / 'shapes.json'

    assert mps.main([
        str(catalogue),
        '--library', str(lib_root),
        '--count', '4',
        '--seed', '1969',
        '--json', str(json_path),
    ]) == 0
    captured = capsys.readouterr()
    out = captured.out

    assert os.environ['BW_MEDIA_PATH'] == str(media_dir)
    assert os.environ['BW_READ_ONLY'] == '1'
    assert _snapshot(media_dir) == media_before
    assert _snapshot(cat_dir) == cat_before

    assert f'library release: {release_dir.name}' in out
    assert f'converter version: {CONVERTER_VERSION}' in out
    assert 'all parts (4): shape 2 (50.0%; own 1, 25.0%; plain 1, 25.0%), none 1 (25.0%), failed 1 (25.0%)' in out
    assert 'most used (2): shape 2 (100.0%; own 1, 50.0%; plain 1, 50.0%), none 0 (0.0%), failed 0 (0.0%)' in out
    assert 'other groups (2): shape 0 (0.0%; own 0, 0.0%; plain 0, 0.0%), none 1 (50.0%), failed 1 (50.0%)' in out
    assert 'syn-none Syn No Shape' in out
    assert f'syn-broken Syn Broken Shape: {part_shape.NO_SURFACE_MESSAGE}' in out
    assert 'converted 4 of 4' in captured.err
    last_line = out.strip().splitlines()[-1]

    data = json.loads(json_path.read_text(encoding='utf-8'))
    assert data['library_release'] == '2025-01'
    assert data['converter_version'] == CONVERTER_VERSION
    assert data['parts_measured'] == 4
    assert data['counts']['all'] == {
        'total': 4,
        'with_shape': 2,
        'with_shape_pct': 50.0,
        'own': 1,
        'own_pct': 25.0,
        'plain': 1,
        'plain_pct': 25.0,
        'none': 1,
        'none_pct': 25.0,
        'failed': 1,
        'failed_pct': 25.0,
    }
    assert data['counts']['most_used']['total'] == 2
    assert data['counts']['spread']['total'] == 2
    assert [row['number'] for row in data['without_shape']] == ['syn-none']
    assert [row['name'] for row in data['failed']] == ['Syn Broken Shape']
    assert data['failed'][0]['number'] == 'syn-broken'
    assert data['failed'][0]['message'] == part_shape.NO_SURFACE_MESSAGE
    assert data['over_3s'] is (data['timings_s']['p95'] > 3.0)
    assert last_line == (
        f"19 of 20 parts are ready within {data['timings_s']['p95']:.2f} s; "
        f"more than 3 s: {'yes' if data['over_3s'] else 'no'}"
    )


def test_same_seed_repeats_selection_and_most_used_come_first(tmp_path):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(
        cat_dir,
        extra_dump={
            'part_categories': [
                [9901, 'Bricks'],
                [9902, 'Plates'],
                [9903, 'Tiles'],
                [9904, 'Unlisted Category'],
            ],
            'parts': [
                ['syn-top-1', 'Syn Top One', 9901, 'Plastic'],
                ['syn-top-2', 'Syn Top Two', 9901, 'Plastic'],
                ['syn-g-a', 'Syn Group A', 9901, 'Plastic'],
                ['syn-g-b', 'Syn Group B', 9902, 'Plastic'],
                ['syn-g-c', 'Syn Group C', 9903, 'Plastic'],
                ['syn-g-d', 'Syn Group D', 9904, 'Plastic'],
            ],
        },
    )
    ids = _item_ids(catalogue)
    _add_usage(catalogue, ids['syn-top-1'], 2)
    _add_usage(catalogue, ids['syn-top-2'], 1)
    _keep_only_parts(catalogue, ('syn-top-1', 'syn-top-2', 'syn-g-a', 'syn-g-b', 'syn-g-c', 'syn-g-d'))

    release_dir = _make_library(tmp_path / 'ldraw-root', '2025-01')
    first = mps.measure(catalogue, release_dir, count=4, seed=42)
    second = mps.measure(catalogue, release_dir, count=4, seed=42)
    first_numbers = [row['number'] for row in first['results']]
    second_numbers = [row['number'] for row in second['results']]

    assert first_numbers == second_numbers
    assert first_numbers[:2] == ['syn-top-1', 'syn-top-2']
    assert [row['half'] for row in first['results']] == ['most_used', 'most_used', 'spread', 'spread']

    # A catalogue smaller than --count returns fewer parts without an error.
    smaller = mps.measure(catalogue, release_dir, count=50, seed=42)
    assert smaller['parts_measured'] == 6


def test_env_is_restored_and_conversion_stops_if_media_root_escapes(tmp_path, monkeypatch):
    cat_dir, catalogue, _, release_dir = _build_four_part_setup(tmp_path)
    media_dir = tmp_path / 'live-media'
    media_dir.mkdir()
    media_before = _snapshot(media_dir)
    cat_before = _snapshot(cat_dir)

    monkeypatch.setenv('BW_MEDIA_PATH', str(media_dir))
    monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setattr(mps, 'media_root', lambda _db: media_dir)

    with pytest.raises(RuntimeError, match='outside temporary folder'):
        mps.measure(catalogue, release_dir, count=4, seed=1969)

    assert os.environ['BW_MEDIA_PATH'] == str(media_dir)
    assert os.environ['BW_READ_ONLY'] == '1'
    assert _snapshot(media_dir) == media_before
    assert _snapshot(cat_dir) == cat_before


def test_retired_part_is_never_chosen(tmp_path):
    cat_dir = tmp_path / 'cat'
    cat_dir.mkdir()
    catalogue = build_catalogue(
        cat_dir,
        extra_dump={
            'part_categories': [[9901, 'Bricks']],
            'parts': [
                ['syn-active', 'Syn Active Part', 9901, 'Plastic'],
                ['syn-retired', 'Syn Retired Part', 9901, 'Plastic'],
            ],
        },
    )
    ids = _item_ids(catalogue)
    _add_usage(catalogue, ids['syn-retired'], 2)
    _keep_only_parts(catalogue, ('syn-active', 'syn-retired'))
    with closing(sqlite3.connect(catalogue)) as db:
        db.execute(
            "UPDATE item SET retired_at='2026-01-01T00:00:00.000Z' WHERE id=?",
            (ids['syn-retired'],),
        )
        db.commit()

    release_dir = _make_library(tmp_path / 'ldraw-root', '2025-01')
    report = mps.measure(catalogue, release_dir, count=10, seed=1969)
    assert report['parts_measured'] == 1
    assert [row['number'] for row in report['results']] == ['syn-active']
