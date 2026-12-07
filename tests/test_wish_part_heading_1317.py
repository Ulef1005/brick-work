"""Screen gate state and CSS check for #1317 (wish item page part-group heading alignment)."""
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from scripts import screen_gate as gate

ROOT = Path(__file__).resolve().parent.parent


def test_demo_wish_parts_world_stages_wish_and_grouping(tmp_path):
    store = tmp_path / 'brickwork.db'
    gate.build_store('demo-wish-parts', store)
    with closing(sqlite3.connect(store)) as db:
        db.row_factory = sqlite3.Row
        wish = db.execute("SELECT * FROM wish WHERE id='wish-parts'").fetchone()
        assert wish is not None and wish['kind'] == 'set'
        assert db.execute('SELECT count(*) FROM copy WHERE item_id=?', (wish['item_id'],)).fetchone()[0] >= 1
        setting = db.execute("SELECT value FROM setting WHERE key='part_list_grouping'").fetchone()
        assert setting is not None and setting['value'] == 'grouped'


def test_part_group_toggle_is_left_aligned_in_collection_css():
    css = (ROOT / 'static' / 'web' / 'toni' / 'bw-collection.css').read_text(encoding='utf-8')
    match = re.search(r'#bw-collection\s+\.bc-part-group-toggle\s*\{([^}]*)\}', css)
    assert match is not None and re.search(r'justify-content\s*:\s*flex-start\b', match.group(1))


def test_part_group_counts_use_the_singular_for_one():
    template = (ROOT / 'templates/web/toni/brickwork/collection_modules.html').read_text(encoding='utf-8')
    assert ' rows · ' not in template and template.count("toni_plural(batch.rows|length,'row')") == 2
    from brickwork.web.formatting import plural
    assert (plural(1, 'row'), plural(1, 'piece'), plural(2, 'row')) == ('1 row', '1 piece', '2 rows')


def test_the_wish_page_keeps_the_card_gap_above_the_parts_on_a_phone():
    css = (ROOT / 'static/web/toni/bw-detail-b.css').read_text(encoding='utf-8')
    assert '[data-b-wish]:not(#_):not(#_) .bc-detail-aside+.bc-detail-main {margin-top:10px}' in css
