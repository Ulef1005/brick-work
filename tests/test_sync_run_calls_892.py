"""#892 R4-5: the calls of a run stay what they were when it was applied."""
from brickwork.core.sync import run as sync_run


def test_a_run_keeps_its_stored_counts(monkeypatch):
    monkeypatch.setattr(sync_run, 'call_counts', lambda *a: (9, 4))
    assert sync_run.run_calls(None, dict(applied=dict(calls=[3, 1]), created_at='x')) == (3, 1)


def test_a_run_without_stored_counts_is_counted_from_its_start(monkeypatch):
    seen = []
    monkeypatch.setattr(sync_run, 'call_counts', lambda db, source, since: seen.append((source, since)) or (9, 4))
    assert sync_run.run_calls(None, dict(applied=dict(at='y'), read_from='r', created_at='c', source='brickowl')) == (9, 4)
    assert sync_run.run_calls(None, dict(created_at='c', source='brickset')) == (9, 4)
    assert seen == [('brickowl', 'r'), ('brickset', 'c')]


def test_a_send_again_adds_its_calls_to_the_stored_counts_only(monkeypatch):
    monkeypatch.setattr(sync_run, 'call_counts', lambda *a: (2, 1))
    run = dict(applied=dict(calls=[3, 1]))
    assert sync_run._add_calls(None, run, (3, 1), 'since') and run['applied']['calls'] == [5, 2]
    old = dict(applied=dict(at='y'))
    assert not sync_run._add_calls(None, old, (3, 1), 'since') and 'calls' not in old['applied']
