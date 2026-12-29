"""#2017: a new view keeps flag ids, the view button reads as the server renders it, and a sort alone shows no Clear filters."""
import json
from pathlib import Path
import re
import subprocess

import jinja2

from brickwork.core import saved_views
from tests import rendered
from tests.app4 import coll, pair  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / 'tests' / 'toni_saved_view_points_runtime.cjs'

# The macros bw_sets.html imports draw nothing these checks read.
STUBS = {
    'web/toni/brickwork/collection_modules.html': '{% macro toolbar(a, b, c) %}{% endmacro %}{% macro feedback() %}{% endmacro %}',
    'web/toni/shell-components.html': '{% macro bp_icon(name, size) %}{% endmacro %}',
    'web/toni/web/_bw_bulk_edit.html': '{% macro bulk_bar(kind) %}{% endmacro %}',
}


def _run(scenario, data=None):
    done = subprocess.run([rendered.need_node(), str(RUNTIME), scenario, json.dumps(data or {})],
                          cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert done.returncode == 0, done.stderr or done.stdout
    return done.stdout


def _sets_page(views, opened):
    env = jinja2.Environment(
        loader=jinja2.ChoiceLoader([jinja2.DictLoader(STUBS), jinja2.FileSystemLoader(ROOT / 'templates')]),
        autoescape=True,
    )
    env.globals['url_for'] = lambda *args, **kwargs: '/'
    row = {'statuses': ['complete'], 'quantity': 1, 'missing_parts': 0, 'price': None, 'instances': []}
    return env.get_template('web/toni/web/bw_sets.html').render(
        rows=[row, row], storage_index=[], source_chips=([], []), records='{}', export_base=None,
        title='Sets', can_edit=True, saved_views=views, open_view=opened,
    )


def _pick_label(page):
    return re.search(r'data-bp-view-pick[^>]*><span>(.*?)</span></button>', page).group(1)


def test_new_view_keeps_the_flag_id_among_same_named_flags(coll):
    tag_id = coll.flag('Rare', 'tag')
    status_id = coll.flag('Rare', 'status')
    tag_copy = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', tag_copy, tag_id)
    status_copy = coll.add_copy('2070-1', condition='used', completeness='complete')
    coll.tag('copy', status_copy, status_id)

    # The name alone would resolve to the tag, so the kept id is the status flag's.
    payloads = json.loads(_run('same_named_flags', {'keptId': status_id, 'otherId': tag_id}))

    for key, payload in payloads.items():
        made = saved_views.create(coll.db, 'New ' + key, filters=payload['filters'], sort=payload['sort'])
        assert saved_views.get(coll.db, made['id'])['stored_filters'] == {key: status_id}
        matched = saved_views.sets(coll.db, made['id'])
        assert [row['matching_ids'] for row in matched['rows']] == [[status_copy]]


def test_pick_button_after_delete_reads_as_the_server_renders_it():
    gone = {'id': 'v1', 'name': 'Synthetic view', 'count': 1}
    other = {'id': 'v2', 'name': 'Other view', 'count': 0}
    before = _pick_label(_sets_page([gone, other], gone))
    after = _pick_label(_sets_page([other], None))
    assert after == 'View: All sets · 2'
    _run('pick_label_after_delete', {'before': before, 'after': after, 'allCount': '2'})


def test_sort_alone_leaves_clear_filters_hidden():
    page = _sets_page([], None)
    assert re.search(r'<button[^>]*data-bp-clear-filters hidden>Clear filters</button>', page)
    _run('clear_filters_needs_a_filter')
