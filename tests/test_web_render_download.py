"""P132 #998: the headers and the plain-text errors of the CSV downloads, and the no-store of the rendered pages. Invented data."""
from datetime import date
import sqlite3

import pytest

from brickwork.core import errors, list_exports, order_exports, valuation
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)

TODAY = date.today().isoformat()

PAGES = (
    '/', '/workbench/sync', '/workbench/sync/export', '/workbench/sync/rebrickable', '/manage/import-legacy', '/collection/sets',
    '/workbench/orders', '/workbench/orders/import', '/workbench/storage', '/workbench/what-is-this', '/planning/wishlist',
    '/planning/prices', '/planning/complete-sets', '/manage/tools', '/manage/tokens', '/manage/get-started',
    '/manage/insurance-report', '/manage/insurance-report?print=1', '/lists/wishlist/print', '/lists/missing/print',
    '/manage/add', '/workbench/sync/export/sets', '/workbench/sync/export/sets/preview',
)


def text_error(response, status, body):
    assert response.status_code == status
    assert response.mimetype == 'text/plain' and response.get_data(as_text=True) == body
    assert 'Content-Disposition' not in response.headers


def download(response, name, mimetype='text/csv'):
    assert response.status_code == 200 and response.mimetype == mimetype
    assert response.headers['Content-Disposition'] == f'attachment; filename={name}'
    assert response.headers['Cache-Control'] == 'no-store'


def test_the_list_csv_headers_and_plain_text_errors(world, client, monkeypatch):
    download(client.get('/lists/wishlist.csv'), f'brickwork-wishlist-{TODAY}.csv')
    text_error(client.get('/lists/missing.csv'), 400, 'Choose the sets whose missing parts to list')
    unknown = client.get('/lists/wishlist.csv?list=nope')
    assert unknown.status_code == 400 and unknown.mimetype == 'text/plain'

    def conflict(*args, **kwargs):
        raise errors.Conflict('Nothing to list')
    monkeypatch.setattr(list_exports, 'to_csv', conflict)
    text_error(client.get('/lists/wishlist.csv'), 409, 'Nothing to list')


def test_the_orders_csv_headers_and_plain_text_errors(world, client, monkeypatch):
    for kind in ('lines', 'summary'):
        download(client.get(f'/workbench/orders/export.csv?kind={kind}'), f'brickwork-orders-{kind}-{TODAY}.csv')
    assert client.get('/workbench/orders/export.csv?kind=bogus').mimetype == 'text/plain'
    assert client.get('/workbench/orders/export.csv?kind=bogus').status_code == 400

    def conflict(*args, **kwargs):
        raise errors.Conflict('Nothing to export')
    monkeypatch.setattr(order_exports, 'to_csv', conflict)
    text_error(client.get('/workbench/orders/export.csv'), 409, 'Nothing to export')


def test_the_insurance_csv_headers_and_plain_text_error(world, client, monkeypatch):
    download(client.get('/manage/insurance-report.csv'), 'brickwork-insurance-report.csv')

    def broken(db, *args):
        raise sqlite3.OperationalError('boom')
    monkeypatch.setattr(valuation, 'report_csv', broken)
    text_error(client.get('/manage/insurance-report.csv'), 400, 'Could not build the report · try again')


@pytest.mark.parametrize('url', PAGES)
def test_a_rendered_page_is_never_stored(world, client, url):
    response = client.get(url)
    assert response.status_code < 500, url
    assert response.headers['Cache-Control'] == 'no-store', url
