"""Rules for screens-b states in design/screens/states.json (scripts/design_screens.py)."""
import json
from pathlib import Path


def _check_screens_b(tmp_path, monkeypatch, folder='17-sync-hub', approved=False, files=(), create=True, listed=('09-Collection',)):
    """design_screens.state_problems() for a screens-b state and one SCREEN_NAMES state, with the frame folder and baselines under tmp_path."""
    from scripts import design_screens as ds
    tmp_path.mkdir(parents=True, exist_ok=True)
    screen = 'b' + folder
    states = {'sizes': [1440, 1024, 390], 'themes': ['light', 'dark'], 'states': [
        {'screen': screen, 'state': '', 'built': True, 'approved': approved, 'world': 'showcase', 'path': '/workbench/sync'},
        {'screen': '09-Collection', 'section': 'x', 'state': '', 'built': True, 'approved': False, 'world': 'demo', 'path': '/collection'}]}
    (tmp_path / 'states.json').write_text(json.dumps(states), encoding='utf-8')
    frames = tmp_path / 'screens-b'
    frames.mkdir(exist_ok=True)
    if create:
        (frames / folder).mkdir(parents=True, exist_ok=True)
    baselines = tmp_path / 'baselines' / screen
    baselines.mkdir(parents=True, exist_ok=True)
    for name in files:
        (baselines / name).write_bytes(b'')
    monkeypatch.setattr(ds, 'STATES', tmp_path / 'states.json')
    monkeypatch.setattr(ds, 'BASELINES', tmp_path / 'baselines')
    monkeypatch.setattr(ds, 'SCREENS_B', frames)
    return ds.state_problems(set(listed))


def test_a_state_of_an_existing_screens_b_frame_is_accepted(tmp_path, monkeypatch):
    assert _check_screens_b(tmp_path, monkeypatch) == []


def test_a_state_of_a_missing_screens_b_frame_is_rejected(tmp_path, monkeypatch):
    found = _check_screens_b(tmp_path / 'missing', monkeypatch, create=False)
    assert len(found) == 1 and 'SCREEN_NAMES' in found[0] and 'screens-b' in found[0] and 'b17-sync-hub' in found[0]


def test_a_state_of_a_screens_b_component_sheet_is_rejected(tmp_path, monkeypatch):
    found = _check_screens_b(tmp_path / 'sheet', monkeypatch, folder='00-components')
    assert len(found) == 1 and 'SCREEN_NAMES' in found[0] and 'screens-b' in found[0] and 'b00-components' in found[0]


def test_an_approved_screens_b_state_needs_its_baselines(tmp_path, monkeypatch):
    found = _check_screens_b(tmp_path / 'none', monkeypatch, approved=True)
    assert len(found) == 6
    assert all('is approved but has no baseline approval/baselines/b17-sync-hub/' in f for f in found)
    six = [f'b17-sync-hub-{w}-{t}.png' for w in (1440, 1024, 390) for t in ('light', 'dark')]
    assert _check_screens_b(tmp_path / 'full', monkeypatch, approved=True, files=six) == []


def test_an_unlisted_screens_b_frame_needs_no_state(tmp_path, monkeypatch):
    (tmp_path / 'screens-b' / '18-rebrickable').mkdir(parents=True)
    assert _check_screens_b(tmp_path, monkeypatch) == []


def test_a_non_string_screen_is_not_a_screens_b_frame():
    from scripts import design_screens as ds
    assert ds.screens_b_frame(None) is False
    assert ds.screens_b_frame(17) is False
    assert ds.screens_b_frame(['b17-sync-hub']) is False


def test_a_screen_with_a_path_separator_is_not_a_screens_b_frame(tmp_path, monkeypatch):
    from scripts import design_screens as ds
    frames = tmp_path / 'screens-b'
    (frames / '17-sync-hub').mkdir(parents=True)
    (frames / 'x').mkdir()
    monkeypatch.setattr(ds, 'SCREENS_B', frames)
    assert ds.screens_b_frame('b17-sync-hub/../x') is False


def test_a_screen_name_with_capitals_is_not_a_screens_b_frame(tmp_path, monkeypatch):
    from scripts import design_screens as ds
    frames = tmp_path / 'screens-b'
    (frames / '17-Sync-Hub').mkdir(parents=True)
    (frames / '17-sync-hub').mkdir(exist_ok=True)
    monkeypatch.setattr(ds, 'SCREENS_B', frames)
    assert (frames / '17-Sync-Hub').is_dir()
    assert ds.screens_b_frame('b17-Sync-Hub') is False
    assert ds.screens_b_frame('b17-sync-hub') is True


def test_the_b74_state_path_is_the_import_frame_world_id():
    """states.json copies frames_import.IDS['74'] as a literal; this pins the copy to the constant frame_check uses."""
    from pathlib import Path
    from brickwork.demo import frames_import
    states = json.loads((Path(__file__).resolve().parent.parent / 'design' / 'screens' / 'states.json').read_text(encoding='utf-8'))
    b74 = [s for s in states['states'] if s['screen'] == 'b74-import-choose-file']
    assert [(s['world'], s['path']) for s in b74] == [('frames-import', '/workbench/sync/import/' + frames_import.IDS['74'])]


def test_the_real_repo_passes_check():
    from scripts import design_screens as ds
    assert ds.check() == 0


def test_the_check_script_names_no_old_kit():
    from scripts import design_screens as ds
    text = Path(ds.__file__).read_text(encoding='utf-8')
    for old in ('frames.json', 'manifest.json', '_retired'):
        assert old not in text


def test_a_listed_name_without_any_state_is_reported(tmp_path, monkeypatch):
    found = _check_screens_b(tmp_path, monkeypatch, listed=('09-Collection', '01-Principles'))
    assert found == ['states.json lists no state of 01-Principles']
