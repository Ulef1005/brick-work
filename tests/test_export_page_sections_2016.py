"""#2016: Complete export bad link with failing choices falls back to all COMPLETE_SECTIONS."""
from contextlib import closing

from flask import Flask

from brickwork.core import export_page as service
from brickwork.core.connect import connect
from brickwork.web import export_page as export_page_web
from tests.app4 import pair  # noqa: F401 (fixture)


def test_bad_complete_link_with_choices_failure_shows_all_sections(pair, monkeypatch):
    app = Flask(__name__)
    expected = [ident for ident, _label in service.COMPLETE_SECTIONS]
    captured = {}

    def fail_choices(db, kind):
        raise ValueError('Synthetic choices failure')

    def fake_render(screen, step, **context):
        captured['screen'] = screen
        captured['context'] = context
        return 'rendered'

    monkeypatch.setattr(export_page_web, '_db', lambda kind=None: closing(connect(pair, read_only=True)))
    monkeypatch.setattr(service, 'choices', fail_choices)
    monkeypatch.setattr(export_page_web, '_render', fake_render)

    with app.test_request_context('/workbench/sync/export/complete'):
        assert export_page_web._shown_sections([]) == expected

    with app.test_request_context('/workbench/sync/export/complete'):
        body, status = export_page_web._bad(ValueError('Synthetic bad link'), 'fallback', 'complete')

    assert status == 400
    assert body == 'rendered'
    assert captured['screen'] == 'choose'
    assert captured['context']['choices'] == []
    assert captured['context']['sections'] == expected
