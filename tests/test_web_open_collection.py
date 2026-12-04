"""How a web page opens the collection when there is none, no catalogue, or the instance is read-only (the openers' behaviour, pinned)."""
import pytest

from brickwork.web import admin_ops
from tests.web_fixtures import apps, logged_in  # noqa: F401

PAGES = {
    'views': '/manage/tokens',
    'add': '/manage/add',
    'list print': '/lists/wishlist/print',
    'list csv': '/lists/wishlist.csv',
    'insurance': '/manage/insurance-report',
    'insurance csv': '/manage/insurance-report.csv',
    'tools': '/manage/tools',
    'sync': '/workbench/sync/rebrickable',
    'import': '/manage/import-legacy/plan/none',
    'export file': '/workbench/sync/export/database/file',
}

MISSING = {
    'views': (200, True), 'add': (200, True), 'list print': (200, True), 'list csv': (400, True),
    'insurance': (200, True), 'insurance csv': (400, True), 'tools': (200, True),
    'sync': (503, True), 'import': 'NoCatalogue', 'export file': (400, False),
}
NO_CATALOGUE = {
    'views': (200, False), 'add': (200, False), 'list print': (200, False), 'list csv': (400, False),
    'insurance': (200, False), 'insurance csv': (400, False), 'tools': (200, False),
    'sync': (503, True), 'import': 'NoCatalogue', 'export file': (200, False),
}


def observe(client):
    seen = {}
    for name, url in PAGES.items():
        try:
            response = client.get(url)
        except Exception as exc:    # a page with no notice of its own lets the opener's error out
            seen[name] = type(exc).__name__
            continue
        seen[name] = (response.status_code, b'database is not available' in response.get_data())
    return seen


@pytest.mark.parametrize('read_only', [False, True])
def test_a_missing_collection_answers_each_opener_as_before_and_is_not_created(apps, tmp_path, monkeypatch, read_only):
    app = apps()
    if read_only:
        monkeypatch.setenv('BW_READ_ONLY', '1')
    assert observe(logged_in(app)) == MISSING
    assert not (tmp_path / 'brickwork.db').exists()


@pytest.mark.parametrize('read_only', [False, True])
def test_a_collection_without_a_catalogue_answers_each_opener_as_before(apps, tmp_path, monkeypatch, read_only):
    app = apps()
    admin_ops.setup()
    if read_only:
        monkeypatch.setenv('BW_READ_ONLY', '1')
    assert observe(logged_in(app)) == NO_CATALOGUE
    assert (tmp_path / 'brickwork.db').exists() and not (tmp_path / 'catalogue.db').exists()
