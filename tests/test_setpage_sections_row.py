import json
import subprocess

from brickwork.web import model_views
from scripts import screen_gate
from tests import rendered
from tests.test_setdetail_frame import _world_with_models


@rendered.group
def test_sections_row_follows_the_model_in_the_picture_picker(monkeypatch):
    node = rendered.need_node()
    chrome = rendered.chrome()
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        monkeypatch.setattr(
            model_views.models3d,
            'sections',
            lambda *_args, **_kwargs: {
                'model_id': 'm1',
                'copy_id': None,
                'sections': [
                    {
                        'id': 's1',
                        'name': 'Section 1',
                        'state': 'complete',
                        'parts': 10,
                        'missing': 0,
                    }
                ],
                'section_of': {},
            },
        )
        run = subprocess.run(
            [node, 'tests/toni_bw_hero_photo.cjs', chrome, base + '/collection/item/set/7213-1', '900'],
            cwd=screen_gate.ROOT,
            capture_output=True,
            text=True,
            timeout=240,
        )
    assert run.returncode == 0, run.stderr or run.stdout
    data = json.loads(run.stdout)
    assert data['sections_after_photo'] is False
    assert data['sections_after_3d'] is True
    if data['sections_after_picture'] is not None:
        assert data['sections_after_picture'] is False
