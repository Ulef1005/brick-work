"""#1767: design/screens/manifest.json has one row for every approved screen of states.json, with its primary action or the reason why it has none."""
import copy
import json
from pathlib import Path

SCREENS = Path(__file__).resolve().parents[1] / 'design' / 'screens'
MANIFEST = json.loads((SCREENS / 'manifest.json').read_text(encoding='utf-8'))
STATES = json.loads((SCREENS / 'states.json').read_text(encoding='utf-8'))


def filled(value):
    return isinstance(value, str) and bool(value.strip())


def action_problems(name, row):
    actions = row.get('primary_actions')
    if not isinstance(actions, list) or not all(filled(a) for a in actions):
        return [f'{name}: primary_actions is not a list of names']
    if not actions and not filled(row.get('no_primary_reason')):
        return [f'{name}: no primary action and no no_primary_reason']
    return []


def problems(manifest, states):
    found, rows = [], {}
    known = {}
    for entry in states['states']:
        known.setdefault(entry['screen'], set()).add(entry['state'])
    for row in manifest['screens']:
        name = row['screen']
        if name in rows:
            found.append(f'{name}: two rows')
        rows[name] = row
        if name not in known:
            found.append(f'{name}: not a screen of states.json')
        if not filled(row.get('purpose')):
            found.append(f'{name}: no purpose')
        if not isinstance(row.get('more'), list):
            found.append(f'{name}: more is not a list')
        found.extend(action_problems(name, row))
        for state, differs in row.get('states', {}).items():
            label = f'{name} [{state}]'
            if state not in known.get(name, set()):
                found.append(f'{label}: not a state of states.json')
            if 'primary_actions' in differs:
                found.extend(action_problems(label, differs))
    approved = {entry['screen'] for entry in states['states'] if entry['approved']}
    return found + [f'{name}: approved, but no row' for name in sorted(approved - set(rows))]


def test_every_approved_screen_has_a_complete_row():
    assert problems(MANIFEST, STATES) == []


def test_the_check_names_what_is_missing():
    approved = next(e['screen'] for e in STATES['states'] if e['approved'])
    at = next(i for i, row in enumerate(MANIFEST['screens']) if row['screen'] == approved)
    gone = copy.deepcopy(MANIFEST)
    del gone['screens'][at]
    assert problems(gone, STATES) == [f'{approved}: approved, but no row']
    for reason in (None, '', '  '):
        empty = copy.deepcopy(MANIFEST)
        empty['screens'][at].update(primary_actions=[], no_primary_reason=reason)
        assert problems(empty, STATES) == [f'{approved}: no primary action and no no_primary_reason']
    twice = copy.deepcopy(MANIFEST)
    twice['screens'].append(copy.deepcopy(twice['screens'][at]))
    assert f'{approved}: two rows' in problems(twice, STATES)
