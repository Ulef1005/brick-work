#!/usr/bin/env python3
"""Cut the demo models' LDraw part and colour mappings out of Rebrickable's external-ID JSONL into `not-mit/rebrickable/`.

    python3 -I scripts/extract_ldraw_mappings.py <external_ids.jsonl> [<out folder>]

Run by hand, once; reads nothing from the network. Keeps only the parts and colours in `not-mit/rebrickable/sets.json` whose LDraw ids
appear in `not-mit/models/*.bw.json`. Rebrickable's API listing carries no export/import flags, so both `is_export_id` and `is_import_id`
are written as `True`.
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / 'not-mit' / 'rebrickable'
DEFAULT_MODELS = ROOT / 'not-mit' / 'models'

PART_HEADER = ['part_num', 'ext_system', 'ext_id', 'is_export_id', 'is_import_id']
COLOR_HEADER = ['id', 'ext_system', 'ext_id', 'ext_descr', 'is_export_id', 'is_import_id']


def needed_part_ids(models_folder=DEFAULT_MODELS):
    parts = set()
    for path in sorted(Path(models_folder).glob('*.bw.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        for name in data.get('parts', []):
            parts.add(name.lower().removesuffix('.dat'))
    return parts


def needed_colour_codes(models_folder=DEFAULT_MODELS):
    codes = set()
    for path in sorted(Path(models_folder).glob('*.bw.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        for row in data.get('inst', []):
            if row[1] is not None:
                codes.add(int(row[1]))
        for section in ('batches', 'loose'):
            for item in data.get(section, []):
                if item.get('colour') is not None:
                    codes.add(int(item['colour']))
    return codes


def catalogue_scope(sets_path):
    data = json.loads(Path(sets_path).read_text(encoding='utf-8'))
    parts, colours = set(), set()
    for entry in data['sets']:
        rows = list(entry.get('parts_list', []))
        for fig_rows in entry.get('minifigure_parts', {}).values():
            rows.extend(fig_rows)
        for row in rows:
            parts.add(row['part'])
            colours.add(str(row['color']['id']))
    return parts, colours


def write_csv(path, header, rows):
    with Path(path).open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(header)
        writer.writerows(rows)


def main(jsonl_path, out=DEFAULT_OUT, models_folder=DEFAULT_MODELS):
    out = Path(out)
    sets_path = out / 'sets.json'
    if not sets_path.is_file():
        sets_path = DEFAULT_OUT / 'sets.json'
    cat_parts, cat_colours = catalogue_scope(sets_path)
    needed_parts = needed_part_ids(models_folder)
    needed_colours = needed_colour_codes(models_folder)

    part_pairs = set()
    color_entries = {}
    with Path(jsonl_path).open(encoding='utf-8') as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            obj = json.loads(line)
            kind = obj.get('kind')
            ext = obj.get('external_ids') or {}
            if kind == 'part':
                part_num = obj['id']
                if part_num in cat_parts:
                    for ext_id in ext.get('LDraw') or ():
                        ld_id = str(ext_id).lower()
                        if ld_id in needed_parts:
                            part_pairs.add((part_num, ld_id))
            elif kind == 'color':
                color_id = str(obj['id'])
                if color_id in cat_colours:
                    ldraw = ext.get('LDraw')
                    if isinstance(ldraw, dict):
                        ext_ids = ldraw.get('ext_ids') or []
                        ext_descrs = ldraw.get('ext_descrs') or []
                        for idx, ext_id in enumerate(ext_ids):
                            code = int(ext_id)
                            if code in needed_colours:
                                descrs = ext_descrs[idx] if idx < len(ext_descrs) else []
                                descr = descrs[0] if descrs else ''
                                color_entries.setdefault((int(color_id), code), [color_id, 'LD', str(code), descr, 'True', 'True'])

    part_rows = [[part_num, 'LD', ld_id, 'True', 'True'] for part_num, ld_id in sorted(part_pairs)]
    color_rows = [color_entries[k] for k in sorted(color_entries)]
    empty = [name for name, rows in (('part mappings', part_rows), ('colour mappings', color_rows)) if not rows]
    if empty:
        raise SystemExit(f"no {' or '.join(empty)} found in {jsonl_path}; refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / 'part_mappings.csv', PART_HEADER, part_rows)
    write_csv(out / 'color_mappings.csv', COLOR_HEADER, color_rows)
    print(f'{len(part_rows)} part mappings, {len(color_rows)} colour mappings -> {out}')


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else DEFAULT_OUT)
