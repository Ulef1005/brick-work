"""#1875: the tag MOC beside the name of a custom set in the lists of sets."""
import json
from pathlib import Path
import re

from flask import url_for
import pytest

from brickwork.core import list_records
from tests.api2 import app4, coll, pair, v2, world  # noqa: F401
from tests.test_custom_set_add_page import CSV, _add, _item_id, _ok, env  # noqa: F401
from tests.test_own_model_view import web  # noqa: F401

TAG = '<span class="tag bp-self">MOC</span>'
TEMPLATES = Path(__file__).parents[1] / 'templates/web/toni/web'


def _macro(env, row):
    return str(env['client'].application.jinja_env.get_template('web/toni/brickwork/moc_tag.html').module.moc_tag(row))


def _source(name):
    return (TEMPLATES / name).read_text()


def _page(env, endpoint, **values):
    with env['client'].application.test_request_context():
        url = url_for(endpoint, **values)
    response = env['client'].get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


@pytest.fixture
def incomplete(env):  # noqa: F811
    """A custom set with one copy that misses a piece of each of its part lines."""
    item_id = _item_id(_ok(_add(env, files={'parts_file': (CSV, 'a.csv')})))
    db = env['db']
    [copy_id] = [row['id'] for row in db.execute('SELECT id FROM copy WHERE item_id=?', (item_id,))]
    assert db.execute('UPDATE copy_part SET missing=1 WHERE copy_id=?', (copy_id,)).rowcount
    db.execute("UPDATE copy SET completeness='incomplete' WHERE id=?", (copy_id,))
    db.commit()
    return env


def test_the_macro_tags_only_a_custom_set(env):  # noqa: F811
    assert _macro(env, {'number_source': 'custom'}) == TAG
    for row in ({'number_source': 'bricklink'}, {'number_source': None}, {}):
        assert _macro(env, row) == '', row


def test_the_record_in_sets_says_custom(env):  # noqa: F811
    _ok(_add(env, files={'parts_file': (CSV, 'a.csv')}))
    page = env['client'].get('/collection/sets').get_data(as_text=True)
    data = json.loads(re.search(r'<script[^>]*data-bc-records[^>]*>(.*?)</script>', page, flags=re.S).group(1))
    [record] = [row for row in list_records.decode(data['rows']) if row['name'] == 'Dock']
    assert record['source'] == 'custom'


@pytest.mark.parametrize('number_source, source', [('custom', 'custom'), ('bricklink', 'bricklink'), ('rebrickable', None), (None, None)])
def test_the_source_of_a_record(number_source, source):
    data = json.loads(str(list_records.payload([dict(item_type='S', id=1, name='Harbour', number_source=number_source)])))
    [record] = list_records.decode(data['rows'])
    assert record['source'] == source


@pytest.mark.parametrize('endpoint, values', [('web.bw_picker', {}), ('web.bw_planning', {'screen': 'complete-sets'})])
def test_the_pages_tag_the_custom_set(incomplete, endpoint, values):
    page = _page(incomplete, endpoint, **values)
    assert re.search(r'<strong>Dock</strong>' + re.escape(TAG), page)
    assert page.count(TAG) == 1


def test_the_set_inspector_list_tags_the_custom_set(incomplete):
    page = _page(incomplete, 'web.bw_check_parts')
    assert re.search(r'<h3>Dock</h3>' + re.escape(TAG), page)
    assert page.count(TAG) == 1


@pytest.mark.parametrize('template, call', [
    ('bw_planning.html', '<strong>{{ toni_nowrap_tail(r.name) }}</strong>{{ moc_tag(r) }}'),
    ('bw_workbench.html', "<strong>{{ toni_nowrap_tail(row['copy'].set_name or row['copy'].set_no) }}</strong>{{ moc_tag(row['copy']) }}"),
    ('bw_build_scout.html', '<span class="bs-set-name">{{ p.name }}</span> {{ moc_tag(p) }}'),
    ('bw_build_scout.html', '<span class="bs-title">{{ toni_nowrap_tail(r.name or r.number_text) }}</span>{{ moc_tag(r) }}'),
])
def test_the_template_calls_the_tag_beside_the_name(template, call):
    assert call in _source(template)


def test_build_scout_styles_the_tag():
    """It does not load bw-collection.css, where the other pages have the rule."""
    assert '#bw-build-scout .tag.bp-self {' in (TEMPLATES.parents[3] / 'static/web/toni/bw-build-scout.css').read_text()
