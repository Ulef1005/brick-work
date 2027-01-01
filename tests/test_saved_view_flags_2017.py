"""#2017: saved view tag and flag filters carry stored ids to the Sets page and match by id."""
import json
from pathlib import Path
import re
import subprocess
import uuid

from brickwork.core import saved_views
from tests import rendered
from tests.app4 import STAMP, coll, pair  # noqa: F401 (fixtures)
from tests.jinja_env import environment

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / 'tests' / 'toni_saved_view_flags_runtime.cjs'
BW_SETS_TEMPLATE = ROOT / 'templates' / 'web' / 'toni' / 'web' / 'bw_sets.html'


def test_present_view_gives_stored_flag_id_with_same_named_flag(coll):
    tag_id = coll.flag('Rare', 'tag')
    status_id = coll.flag('Rare', 'status')
    assert tag_id != status_id

    tag_copy = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', tag_copy, tag_id)
    status_copy = coll.add_copy('2070-1', condition='used', completeness='complete')
    coll.tag('copy', status_copy, status_id)

    vid = saved_views.create(coll.db, 'Rare tag', filters={'tag': tag_id})['id']
    view = saved_views.get(coll.db, vid)
    assert view['filters'] == {'tag': 'Rare'}
    assert view['stored_filters'] == {'tag': tag_id}
    assert view['flag_ids'] == {'tag': tag_id}
    assert view['flag_names'] == {'tag': 'Rare'}
    assert view['gone'] == {'tag': False}
    assert view['has_gone'] is False

    matched = saved_views.sets(coll.db, vid)
    assert matched['count'] == 1
    assert matched['rows'][0]['matching_ids'] == [tag_copy]


def test_present_view_keeps_deleted_flag_id_when_same_name_recreated(coll):
    old_tag = coll.flag('Vintage', 'tag')
    old_copy = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', old_copy, old_tag)
    vid = saved_views.create(coll.db, 'Old vintage', filters={'tag': old_tag})['id']

    coll.sql('UPDATE main.flag SET archived_at=? WHERE id=?', (STAMP, old_tag))
    old_row = dict(coll.db.execute('SELECT * FROM main.flag WHERE id=?', (old_tag,)).fetchone())
    new_tag = uuid.uuid4().hex
    old_row['id'] = new_tag
    old_row['archived_at'] = None
    cols = ','.join(old_row)
    marks = ','.join('?' for _ in old_row)
    coll.sql(f'INSERT INTO main.flag({cols}) VALUES({marks})', tuple(old_row.values()))
    new_copy = coll.add_copy('2070-1', condition='used', completeness='complete')
    coll.tag('copy', new_copy, new_tag)

    view = saved_views.get(coll.db, vid)
    assert view['filters'] == {'tag': 'Vintage'}
    assert view['stored_filters'] == {'tag': old_tag}
    assert view['flag_ids'] == {'tag': old_tag}
    assert view['flag_names'] == {}
    assert view['gone'] == {'tag': True}
    assert view['gone_names'] == {'tag': 'Vintage'}
    assert view['has_gone'] is True
    assert saved_views.sets(coll.db, vid) == {'rows': [], 'count': 0}


def test_bw_sets_template_emits_copy_flag_ids():
    source = BW_SETS_TEMPLATE.read_text(encoding='utf-8')
    match = re.search(r'<script type="application/json" data-bp-copy-flags>(.*?)</script>', source)
    assert match is not None
    env = environment(autoescape=False)
    env.filters['tojson'] = json.dumps
    template = env.from_string(match.group(1))

    rows = [
        {'instances': [{'id': 'c1', 'flags': [{'id': 'f1', 'name': 'Rare'}, {'id': 'f2', 'name': 'Box'}]}]},
        {'instances': [{'id': 'c2', 'flags': []}]},
        {'instances': None},
    ]
    assert json.loads(template.render(rows=rows)) == {'c1': ['f1', 'f2'], 'c2': []}
    assert json.loads(template.render(rows=[])) == {}


def test_present_view_flag_names_for_live_flag_flags_and_tag(coll):
    status_id = coll.flag('Alpha', 'status')
    owner_id = coll.flag('Beta', 'owner')
    tag_id = coll.flag('Gamma', 'tag')
    shelf = coll.storage('Shelf A')

    vid = saved_views.create(
        coll.db,
        'All flag keys',
        filters={'flag': status_id, 'flags': owner_id, 'tag': tag_id, 'storage': shelf, 'condition': 'used'},
    )['id']
    view = saved_views.get(coll.db, vid)
    assert view['flag_ids'] == {'flag': status_id, 'flags': owner_id, 'tag': tag_id}
    assert view['flag_names'] == {'flag': 'Alpha', 'flags': 'Beta', 'tag': 'Gamma'}

    coll.sql('UPDATE main.flag SET name=? WHERE id=?', ('Beta Renamed', owner_id))
    view = saved_views.get(coll.db, vid)
    assert view['flag_names'] == {'flag': 'Alpha', 'flags': 'Beta Renamed', 'tag': 'Gamma'}

    coll.sql('UPDATE main.flag SET archived_at=? WHERE id=?', (STAMP, status_id))
    view = saved_views.get(coll.db, vid)
    assert view['flag_ids'] == {'flag': status_id, 'flags': owner_id, 'tag': tag_id}
    assert view['flag_names'] == {'flags': 'Beta Renamed', 'tag': 'Gamma'}
    assert view['gone_names'] == {'flag': 'Alpha'}


def test_sets_page_flag_id_matching_runtime():
    node = rendered.need_node()
    done = subprocess.run([node, str(RUNTIME)], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
