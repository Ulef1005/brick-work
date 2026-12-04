"""#1211: the shared helpers have one place each; no inline copy of them may come back."""
from pathlib import Path

import pytest

from brickwork.core import orders

ROOT = Path(__file__).resolve().parents[1] / 'brickwork'


def test_the_event_id_after_an_audit_is_read_only_in_audit_returning_id():
    found = [str(p.relative_to(ROOT)) for p in ROOT.rglob('*.py') if 'last_insert_rowid' in p.read_text() and p.name != 'admin.py']
    assert found == []


def test_the_xml_declaration_guard_and_the_run_site_check_have_one_place_each():
    for path in ROOT.rglob('*.py'):
        if path.name != 'add.py':
            assert "'<!DOCTYPE' in" not in path.read_text(), path
    for name in ('sync_site.py', 'sync_bricklink.py'):
        text = (ROOT / 'web' / name).read_text()
        assert "run.get('source'" not in text, name


def test_an_order_xml_with_a_declaration_is_still_refused():
    with pytest.raises(ValueError, match='document declarations'):
        orders.parse_xml('<!DOCTYPE x [<!ENTITY a "b">]><ORDER/>')
