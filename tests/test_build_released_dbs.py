"""The released-database generator (#917) reruns with the same work folder and publishes only when every tag is built (#1311).

The tag extraction and the child builds are replaced by stand-ins; what is under test is the parent's folder and manifest handling."""
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3

import pytest

from scripts import build_released_dbs as generator


class FakeProcess:
    stdout = None

    def wait(self):
        return 0


@pytest.fixture
def fake_build(monkeypatch):
    """Two store4 tags build into a tiny database; `fail` names the tag whose build stops."""
    state = SimpleNamespace(fail=None, stamp=0, leave_wal=False, nested_journal=False)

    def run(command, **kwargs):
        return SimpleNamespace(stdout='abc123\n', returncode=0)

    def run_child(mode, tag, tree, catalogue, mappings, outdir):
        if tag == state.fail:
            raise SystemExit(f'{tag}: the build failed')
        database = Path(outdir) / 'o' / 'brickwork.db'
        database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database) as db:
            db.execute('CREATE TABLE meta (key TEXT, value TEXT)')
            db.execute("INSERT INTO meta VALUES ('schema_version', '4.1')")
            db.execute(f'PRAGMA user_version={state.stamp}')
        sqlite3.connect(database).close()
        if state.nested_journal:
            Path(f'{database}-journal').write_bytes(b'a hot journal')
        if state.leave_wal:
            Path(f'{database}-wal').write_bytes(b'pages not in the main file')
        return {'database': str(database), 'built_with': 'stand-in'}

    monkeypatch.setattr(generator, 'subprocess', SimpleNamespace(run=run, Popen=lambda *a, **k: FakeProcess(), PIPE=-1))
    monkeypatch.setattr(generator, 'run_child', run_child)
    return state


def args_for(tmp_path, tags):
    return SimpleNamespace(work=str(tmp_path / 'work'), out=str(tmp_path / 'out'), tags=tags)


def test_a_rerun_with_the_same_work_folder_builds_again(tmp_path, fake_build):
    args = args_for(tmp_path, ['v0.6.0', 'v0.7.0'])
    generator.parent(args)
    first = json.loads((tmp_path / 'out' / 'manifest.json').read_text())
    generator.parent(args)                                                # the work folder, with its src/ and out/ folders, is reused
    assert [e['tag'] for e in json.loads((tmp_path / 'out' / 'manifest.json').read_text())['releases']] == [e['tag'] for e in first['releases']] == ['v0.6.0', 'v0.7.0']


def test_a_failure_at_a_later_tag_leaves_the_output_and_manifest_as_they_were(tmp_path, fake_build):
    args = args_for(tmp_path, ['v0.6.0', 'v0.7.0'])
    generator.parent(args)
    out = tmp_path / 'out'
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    fake_build.stamp = 7                                                  # a rebuild would write different bytes
    fake_build.fail = 'v0.7.0'
    with pytest.raises(SystemExit):
        generator.parent(args)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before      # neither v0.6.0.db nor the manifest moved on without v0.7.0


def test_a_child_that_leaves_a_log_beside_its_database_fails_the_build(tmp_path, fake_build):
    """#1311 round 1: the copy of the main file alone would lose what the -wal holds, so the build refuses it and publishes nothing."""
    fake_build.leave_wal = True
    with pytest.raises(SystemExit, match='-wal'):
        generator.parent(args_for(tmp_path, ['v0.6.0']))
    assert not (tmp_path / 'out' / 'v0.6.0.db').exists()


def test_a_journal_beside_a_nested_database_fails_the_build(tmp_path, fake_build):
    """#1311 round 2: store4 builds in outdir/o/brickwork.db, so the check looks in the whole outdir, not its top level."""
    fake_build.nested_journal = True
    with pytest.raises(SystemExit, match='-journal'):
        generator.parent(args_for(tmp_path, ['v0.6.0']))
