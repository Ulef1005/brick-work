import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'extract_ldraw_mappings.py'
PART_LINE = json.dumps({'kind': 'part', 'id': '3001', 'external_ids': {'LDraw': ['3001']}})
COLOR_LINE = json.dumps({'kind': 'color', 'id': 4, 'external_ids': {'LDraw': {'ext_ids': [4], 'ext_descrs': [['Red']]}}})
ORIG_PARTS = b'part_num,ext_system,ext_id,is_export_id,is_import_id\nkeep,LD,keep,True,True\n'
ORIG_COLORS = b'id,ext_system,ext_id,ext_descr,is_export_id,is_import_id\n99,LD,99,Keep,True,True\n'


def _load_module():
    spec = importlib.util.spec_from_file_location('extract_ldraw_mappings', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('lines, expected_words', [
    ([], ('part', 'colour')),
    ([PART_LINE], ('colour',)),
    ([COLOR_LINE], ('part',)),
], ids=['empty', 'parts_only', 'colours_only'])
def test_main_refuses_empty_output(tmp_path, lines, expected_words):
    mod = _load_module()
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'sets.json').write_text(json.dumps({'sets': [{'parts_list': [{'part': '3001', 'color': {'id': 4}}]}]}), encoding='utf-8')
    part_csv = out / 'part_mappings.csv'
    color_csv = out / 'color_mappings.csv'
    part_csv.write_bytes(ORIG_PARTS)
    color_csv.write_bytes(ORIG_COLORS)
    models = tmp_path / 'models'
    models.mkdir()
    (models / 'demo.bw.json').write_text(json.dumps({'parts': ['3001.dat'], 'inst': [[0, 4]]}), encoding='utf-8')
    jsonl = tmp_path / 'external_ids.jsonl'
    jsonl.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')

    with pytest.raises(SystemExit) as exc:
        mod.main(jsonl, out=out, models_folder=models)

    assert exc.value.code not in (None, 0)
    msg = str(exc.value.code).lower()
    assert all(word in msg for word in expected_words), msg
    assert part_csv.read_bytes() == ORIG_PARTS
    assert color_csv.read_bytes() == ORIG_COLORS
