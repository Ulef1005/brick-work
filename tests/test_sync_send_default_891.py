"""#891 (#886 R8-4): `send/apply` without `ticked` sends every row that sends, and the contract says so."""
import json
from pathlib import Path

from brickwork.core import sync

ROOT = Path(__file__).resolve().parents[1]


def _send_contract():
    contract = json.loads((ROOT / 'brickwork/api2/write_contract.json').read_text())
    found = []

    def walk(value):
        if isinstance(value, dict):
            if value.get('path') == '/sync/{source}/send/apply':
                found.append(value)
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
    walk(contract)
    assert len(found) == 1
    return found[0]


def test_the_send_contract_documents_the_default_of_ticked():
    ticked = _send_contract()['schema']['properties']['ticked']
    assert ticked['description'].startswith('Row keys to send. Left out: every row that sends')
    assert 'lowers a count' in ticked['description']


def test_the_sync_docs_and_the_openapi_summary_state_the_default():
    assert 'Left out, `ticked` is every row that sends' in (ROOT / 'docs/brickwork/sync.md').read_text()
    yaml_text = (ROOT / 'docs/brickwork/openapi-v2.yaml').read_text()
    assert 'Perform the ticked remote calls (left out, every row that sends)' in yaml_text


def test_left_out_ticked_is_every_row_that_sends_and_nothing_else():
    rows = [dict(key='add', state='add', action='send', tickable=True),
            dict(key='lower', state='change', action='send', tickable=True),       # a change that lowers a count is sent too
            dict(key='remove', state='remove', action=None, tickable=True),
            dict(key='conflict', state='conflict', action=None, tickable=True),
            dict(key='lot', state='change', action=None, tickable=True, deletes_lot=True),
            dict(key='unmatched', state='unmatched', action=None, tickable=False)]
    assert [r['key'] for r in sync._ticked(dict(rows=rows), None)] == ['add', 'lower']
