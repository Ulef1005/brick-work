"""Set detail in the B′ design (frame 12, #507): the 'frames-setdetail' world stages 7213-1 copy 1 with the frame's gaps, loose stock, prices and part-out coverage."""
from contextlib import closing, contextmanager
from decimal import Decimal
import json
import re
import sqlite3
import subprocess
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup
import jinja2
import pytest

from brickwork.core import partout, selling
from brickwork.core.admin import database
from brickwork.demo import clock, frames_setdetail
from scripts import screen_gate
from brickwork.web import model_views
from tests import model3d_helpers, rendered
from tests.jinja_env import environment
from tests.test_orders_frame import fetch

COPY = frames_setdetail.COPY


@pytest.fixture(scope='module')
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp('setdetail') / 'brickwork.db'
    screen_gate.build_store('frames-setdetail', path)
    return path


def test_setdetail_world_database_and_values(store):
    patched = clock.freeze_clock()
    try:
        with database(store) as db:
            gaps = db.execute(
                '''SELECT i.born_key AS part, c.name AS colour, p.quantity, p.missing
                   FROM copy_part p
                   JOIN item i ON i.id = p.item_id
                   JOIN color c ON c.id = p.color_id
                   WHERE p.copy_id = ? AND p.copy_figure_id IS NULL AND p.retired_at IS NULL AND p.is_spare = 0 AND p.missing > 0''',
                (COPY,),
            ).fetchall()
            assert len(gaps) == 7
            assert sum(r['missing'] for r in gaps) == 10
            by_part = {(r['part'], r['colour']): (r['missing'], r['quantity']) for r in gaps}
            assert by_part['3008', 'Red'] == (2, 2)
            assert by_part['3633', 'Dark Bluish Gray'] == (3, 4)

            loose_total = db.execute(
                '''SELECT coalesce(sum(s.quantity), 0)
                   FROM stock s
                   WHERE s.kind = 'part' AND s.archived_at IS NULL
                     AND EXISTS (
                         SELECT 1 FROM copy_part p
                         WHERE p.copy_id = ? AND p.copy_figure_id IS NULL AND p.retired_at IS NULL
                           AND p.is_spare = 0 AND p.missing > 0
                           AND p.item_id = s.item_id AND p.color_id = s.color_id
                     )''',
                (COPY,),
            ).fetchone()[0]
            assert loose_total == 4

            lines, pieces = db.execute(
                'SELECT count(*), coalesce(sum(quantity), 0) FROM copy_part WHERE copy_id = ? AND copy_figure_id IS NULL AND retired_at IS NULL AND is_spare = 0',
                (COPY,),
            ).fetchone()
            assert (lines, pieces) == (131, 375)

            paid = db.execute('SELECT purchase_date, purchase_price, purchase_currency FROM copy WHERE id = ?', (COPY,)).fetchone()
            assert (paid['purchase_date'], Decimal(str(paid['purchase_price'])), paid['purchase_currency']) == ('2025-03-09', Decimal('35.00'), 'EUR')

            card = selling.card(db, COPY)
            assert card['ask']['text'] == '€46.18'
            assert [r['amount'] for r in card['rows'] if r['kind'] == 'deduction'] == ['less €2.40']
            made = partout.values(db, [COPY])[COPY]
            assert Decimal(made['value']) == Decimal('41.80') and (made['priced'], made['lines']) == (117, 130)   # the Prices card: 117 of 130 lines (part and colour)
    finally:
        clock.thaw_clock(patched)


@rendered.group
def test_the_page_carries_the_shapes_of_frame_12():
    """The copy head above the tabs, the card order of the right column and the missing-card section (#507)."""
    with screen_gate.world('frames-setdetail') as base:
        page = fetch(base, '/collection/item/set/7213-1')
        root = page.select_one('#bw-collection')
        assert root.has_attr('data-b-copy')
        assert any('bw-setdetail-b.css' in link['href'] for link in page.select('link[rel=stylesheet]'))
        head = root.select_one('[data-bc-copy-head]')
        assert head and head.find_previous_sibling(class_='bc-detail-hero') and head.find_next_sibling(class_='bc-detail-layout')
        assert head.select_one('h3').get_text().strip().split('\n')[0].strip() == '10 parts missing, 4 in loose stock'
        assert head.select_one('.bc-progress-present').get_text() == '365/375'
        assert [b.get_text(strip=True) for b in head.select('.bc-check-actions a, .bc-check-actions button')] == ['Check parts', 'Edit parts', 'Check missing only']
        assert root.select_one('[data-bc-copy-switches] [data-bc-pl-checked]')['aria-checked'] == 'true'
        assert not root.select_one('[data-module=consists] [data-bc-pl-progress]')
        assert [m['data-module'] for m in root.select('.bc-detail-aside > [data-module]')][:5] == ['info', 'part-list', 'links', 'prices', 'value']
        assert root.select_one('nav.bc-copy-seg [aria-current=page]')
        section = root.select_one('[data-module=consists] [data-bc-missing]')
        assert section.select_one('[data-bc-missing-label]') and section.select_one('[data-bc-missing-more]')
        cards = [c for c in root.select('.bc-missing-card') if c.select_one('.bc-missing-need')]
        assert len(cards) == 7 and all('--part-rgb:#' in c['style'] for c in cards)
        needs = {c.select_one('.bc-missing-meta .mono').get_text(): c.select_one('.bc-missing-need').get_text() for c in cards}
        assert needs['3008'] == 'needs 2 · 2 missing' and needs['3633'] == 'needs 4 · 3 missing'
        assert sorted(c.select_one('.bc-take-go').get_text() for c in cards if c.select_one('.bc-take-go')) == ['Take 1', 'Take 1', 'Take 2']


def test_the_split_page_holds_the_switches_left_and_the_model_right(monkeypatch):
    """#1607 review fix: at 1024 and up the copy's switch row is in the left column; the 3D model block is in the right column, before the aside boxes."""
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        page = fetch(base, '/collection/item/set/7213-1')
    left, right = page.select_one('#bw-collection .bm-hero-left'), page.select_one('#bw-collection .bm-hero-right')
    assert left and right
    assert left.select_one('[data-bc-copy-switches]') is not None and right.select_one('[data-bc-copy-switches]') is None
    model = right.select_one('[data-bm-block="3d"]')
    aside = right.select_one('.bm-boxes-right > .bc-detail-aside')
    assert model is not None and aside is not None and left.select_one('[data-bm-block="3d"]') is None
    text = str(right)
    assert text.index('data-bm-block="3d"') < text.index('bc-detail-aside')


@rendered.group
def test_on_a_phone_the_parts_toolbar_shows_icons_and_the_cards_fill_the_page():
    """#1391: below 768 px Filters and Sort are their icons, from there on their words; the columns are as wide as the page however narrow their content."""
    node, chrome = rendered.need_node(), rendered.chrome()
    with screen_gate.world('frames-setdetail') as base:
        result = subprocess.run([node, 'tests/toni_bw_setdetail_phone.cjs', str(chrome), base + '/collection/item/set/7213-1', '390', '1024'],
                                capture_output=True, text=True, timeout=180, cwd=screen_gate.ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    shown = json.loads(result.stdout.splitlines()[0])
    phone, desktop = shown['390'], shown['1024']
    assert all(b['icon'] > 0 and b['word'] == 0 for b in phone['buttons']), phone
    assert all(b['icon'] == 0 and b['word'] > 0 for b in desktop['buttons']), desktop
    assert all(abs(width - phone['full']) <= 1 for width in phone['columns']) and phone['scroll'] <= 390, phone



@contextmanager
def _world_with_models(monkeypatch, *sets, world='frames-setdetail', items='', alternate=True, photo=False, state='ready'):
    """World `world` with a 3D model in `state` (and, with `alternate`, an alternate one) for each of `sets` (set numbers) and of the items the query
    `items` names, and with `photo` one photo of each set's first copy (the picture row's photo entry), served; yields its base URL (#1607)."""
    build = screen_gate.build_store

    def with_models(name, store):
        build(name, store)
        with closing(sqlite3.connect(str(store))) as db:
            db.row_factory = sqlite3.Row
            ids = [db.execute("SELECT id FROM item WHERE born_namespace='sets' AND born_key=?", (born,)).fetchone()[0] for born in sets]
            for item in ids if photo else []:
                db.execute("INSERT INTO photo(id,item_id,copy_id,local_path,created_at) SELECT 'photo-1607-'||id,item_id,id,'data/images/own/1607.png',"
                           "'2026-12-01T00:00:00.000Z' FROM copy WHERE item_id=? ORDER BY id LIMIT 1", (item,))
            for item in ids + ([row[0] for row in db.execute(items)] if items else []):
                model3d_helpers.add_model(db, item, state, tmp_path=Path(store).parent, title='Main model')
                if alternate:
                    model3d_helpers.add_model(db, item, 'ready', tmp_path=Path(store).parent, title='Alternate model', position=1, flags=['alternate'])
            db.commit()

    monkeypatch.setattr(screen_gate, 'build_store', with_models)
    with screen_gate.world(world) as base:
        yield base


def _wide(base, path, width=1440, mode='viewer'):
    node, chrome = rendered.need_node(), rendered.chrome()
    result = subprocess.run([node, 'tests/toni_bw_setdetail_wide.cjs', str(chrome), base + path, str(width), mode],
                            capture_output=True, text=True, timeout=240, cwd=screen_gate.ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.splitlines()[0])


def _assert_two_columns(shown, box_gap=0, aside=6, frame=164):
    """Frames 164 and 165 at 1440 (design/sources/x/x12_frames.py): columns 7/12 and 5/12 of 1376 with 32 between, the 3D box 560 x 350, the blocks
    of a column 24 apart, the boxes of the left stack `box_gap` apart (a copy's flat boxes touch, frame 164; a wish's cards stand 24 apart, frame 165),
    the `aside` boxes 10 apart. Frame 164 only: every header of a column on one left edge, and the columns end near each other. Frame 165 draws the parts
    flat at the column's edge; the page keeps them in their card, whose header stands 15 px in, and keeps the aside cards in the right column under
    the model, where the frame has only the model and Can I build it?: both are the page's choice, not the frame's, so these two checks skip it."""
    assert shown['light']['body'] != shown['dark']['body'], 'the dark theme did not apply'
    for theme, page in shown.items():
        left, right, stage = page['left'], page['right'], page['stage']
        assert page['scroll'] <= 1440, (theme, page['scroll'])
        assert abs(stage['w'] - 560) <= 1 and abs(stage['h'] - 350) <= 1, (theme, stage)
        assert abs(left['column']['x'] - 32) <= 1 and abs(left['column']['w'] - 784) <= 1, (theme, left['column'])
        assert abs(right['column']['x'] - 848) <= 1 and abs(right['column']['w'] - 560) <= 1, (theme, right['column'])
        for column in (left, right):
            blocks = column['blocks']
            # A copy's status box (the head's last part) meets the boxes below it: frame 164 draws them as one flat stack.
            gaps = [box_gap if frame == 164 and column is left and b is blocks[-1] else 24 for b in blocks[1:]]
            assert all(abs(b['y'] - a['bottom'] - gap) <= 1 for a, b, gap in zip(blocks, blocks[1:], gaps)), (theme, [b['y'] - a['bottom'] for a, b in zip(blocks, blocks[1:])], blocks)
            assert frame != 164 or column['heads'] and max(column['heads']) - min(column['heads']) <= 1, (theme, column['heads'], column['boxes'])
        boxes = left['boxes']
        assert all(abs(b['y'] - a['bottom'] - box_gap) <= 1 for a, b in zip(boxes, boxes[1:])), (theme, boxes)
        cards = right['boxes']
        assert len(cards) == aside and all(abs(b['y'] - a['bottom'] - 10) <= 1 for a, b in zip(cards, cards[1:])), (theme, cards)
        # The columns end near each other: less than the tallest box apart (frame 164 itself ends 206 px apart with Consists of 493 tall).
        tallest = max(b['h'] for b in boxes + cards)
        assert frame != 164 or abs(left['column']['bottom'] - right['column']['bottom']) < tallest, (theme, left['column'], right['column'], tallest)


@rendered.group
def test_at_1440_the_copy_page_stands_in_two_columns(monkeypatch):
    """#1607 slice 3, frame 164: a copy with a ready 3D model; left the facts, status, In the 3D model and Consists of; right the model and the six aside boxes."""
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        shown, phone = _wide(base, '/collection/item/set/7213-1', mode='media'), _wide(base, '/collection/item/set/7213-1', 390)
    _assert_media_follows_the_choice(shown.pop('media'))
    _assert_two_columns(shown)
    names = [b['name'] for b in shown['light']['left']['boxes']]
    assert names[:1] == ['status'] and names[-1] == 'consists' and 'model3d' not in names and 'other-models' not in names, names
    _assert_models_side_by_side(shown)
    for theme, page in shown.items():
        right_blocks = [b['name'] for b in page['right']['blocks']]
        assert right_blocks[:3] == ['bm-hero-model', 'model3d', 'other-models'], (theme, right_blocks)
        assert [b['name'] for b in page['right']['boxes']] == ['info', 'part-list', 'links', 'prices', 'value', 'sell'], theme
    # The phone order is frame 160's: the model, the picker, the one actions row (Play build, Open 3D view), the credit, the rows, then the text.
    # The frames-setdetail fixture with add_model has Sections and no stuck row.
    expected_rows = ['sections']
    expected_order = ['back', 'stage', 'title', 'setup', 'picker', 'controls', 'open3d', 'credit', *expected_rows, 'others', 'text', 'copy',
                      'aside', 'main']
    for theme in ('light', 'dark'):
        assert phone[theme]['order'] == expected_order, (theme, phone[theme]['order'])
        assert phone[theme]['scroll'] <= 390, (theme, phone[theme]['scroll'])
        _assert_action_pair(shown[theme]['buttons'], ('1440', theme), '14px')
        _assert_action_pair(phone[theme]['buttons'], ('390', theme), '9px')
        assert phone[theme]['mediaRow'], (theme, phone[theme]['mediaRow'])
        above = phone[theme]['at']['picker'] or phone[theme]['mediaRow']
        # Frame 160 at 390: 12 px from the strip (or the Model select) to the button row (#1683).
        assert abs(phone[theme]['at']['controls']['y'] - above['bottom'] - 12) <= 1, (theme, above, phone[theme]['at']['controls'])
        assert shown[theme]['mediaRow'] and abs(shown[theme]['at']['controls']['y'] - shown[theme]['mediaRow']['bottom'] - 10) <= 1, (theme, shown[theme]['mediaRow'], shown[theme]['at']['controls'])


def _assert_action_pair(buttons, label, padding_x):
    """Frame 160: Play build and Open 3D view draw as one pair (44 px tall, border 0, matching padding and 600 14 px font)."""
    play, open3d = buttons['play'], buttons['open3d']
    assert play and open3d, (label, buttons)
    assert abs(play['h'] - open3d['h']) <= 1 and abs(play['h'] - 44) <= 1, (label, play, open3d)
    for key in ('borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth'):
        assert play[key] == open3d[key] == '0px', (label, key, play[key], open3d[key])
    for key in ('paddingTop', 'paddingBottom'):
        assert play[key] == open3d[key] == '0px', (label, key, play[key], open3d[key])
    for key in ('paddingLeft', 'paddingRight'):
        assert play[key] == open3d[key] == padding_x, (label, key, play[key], open3d[key])
    assert play['fontSize'] == open3d['fontSize'] == '14px', (label, play['fontSize'], open3d['fontSize'])
    assert play['fontWeight'] == open3d['fontWeight'] == '600', (label, play['fontWeight'], open3d['fontWeight'])
    # The visible outline is the inset shadow, the same on both.
    assert play['boxShadow'] == open3d['boxShadow'] and 'inset' in play['boxShadow'], (label, play['boxShadow'], open3d['boxShadow'])


def test_action_and_build_buttons_render_frame_160_icons(monkeypatch):
    """#1581 polish (frame 160): Play build, Open 3D view, wanted-list export and Share picture carry the frame's inline SVGs and label spans."""
    _buildable(monkeypatch)
    with _world_with_models(monkeypatch, '6085-1') as base:
        page = fetch(base, '/collection/item/set/6085-1')
    play = page.select_one('button.bm-play-build[data-bm-play]')
    assert play and [p['d'] for p in play.select('svg.ic path')] == ['M7 5l12 7-12 7z']
    assert play.select_one('span[data-bm-play-label]').get_text(strip=True) == 'Play build'
    open3d = page.select_one('p.bm-open-3d > a.bm-ext-btn')
    assert open3d and [p['d'] for p in open3d.select('svg.ic path')] == ['M12 3l8 4.5v9L12 21l-8-4.5v-9z', 'M4 7.5l8 4.5 8-4.5M12 12v9']
    export = page.select_one('.bm-build > a.bm-ext-btn')
    assert export and [p['d'] for p in export.select('svg.ic path')] == ['M12 4v12M7 11l5 5 5-5M4 20h16']
    share = page.select_one('.bm-build > button.bm-share-btn[data-bm-build-share]')
    assert share and [p['d'] for p in share.select('svg.ic path')] == ['M12 4v12M7 11l5 5 5-5M4 20h16']
    assert share.select_one('svg.ic')['stroke-width'] == '1.6'
    assert share.select_one('span[data-bm-label]').get_text(strip=True) == 'Share picture'
    assert 'M12 3v12M7 8l5-5 5 5M5 21h14' not in str(page)


@rendered.group
def test_at_1440_a_set_without_a_copy_stands_in_two_columns(monkeypatch):
    """#1607 slice 4, frame 165: a set without a copy; the parts move up into the left column, the right column holds the model and the cards."""
    _buildable(monkeypatch)
    monkeypatch.setattr(
        model_views.models3d,
        'sections',
        lambda *_args, **_kwargs: {
            'model_id': 'm1',
            'copy_id': None,
            'sections': [
                {
                    'id': 's1',
                    'name': 'Section 1',
                    'state': 'complete',
                    'parts': 10,
                    'missing': 0,
                }
            ],
            'section_of': {},
        },
    )
    with _world_with_models(monkeypatch, '6085-1') as base:
        shown = _wide(base, '/collection/item/set/6085-1')
        mid = _wide(base, '/collection/item/set/6085-1', 900)
        phone = _wide(base, '/collection/item/set/6085-1', 390)
        page = fetch(base, '/collection/item/set/6085-1')
    # The Model select beside Other models goes with the model group: a chosen photo hides it, as it did inside the group before the split.
    assert page.select_one('.bm-models > .bm-picker').get('data-bm-group') == 'model'
    _assert_two_columns(shown, box_gap=24, aside=3, frame=165)
    _assert_build_under_the_model(shown)
    _assert_models_side_by_side(shown)
    assert 'consists' in [b['name'] for b in shown['light']['left']['boxes']], shown['light']['left']['boxes']
    # At 390 px, Sections (#1581 fix 5) sits right after Can I build it?, before Other models.
    expected_phone = ['back', 'stage', 'picker', 'controls', 'open3d', 'credit', 'build', 'sections', 'others', 'text', 'aside', 'main']
    for theme in ('light', 'dark'):
        assert phone[theme]['order'] == expected_phone, (theme, phone[theme]['order'])
        assert phone[theme]['scroll'] <= 390, (theme, phone[theme]['scroll'])
    # At 900 px and 1440 px, the Sections row stays in the model group with its unchanged column alignment and relative order.
    for theme, view in mid.items():
        right900 = [m for m in view['order'] if m in ('credit', 'rows', 'stuck', 'sections', 'build', 'others')]
        assert right900 == ['credit', 'rows', 'sections', 'build', 'others'], (theme, right900)
        at = view['at']
        assert abs(at['sections']['x'] - at['stage']['x']) <= 1 and abs(at['sections']['w'] - at['stage']['w']) <= 1, (theme, at['sections'], at['stage'])
        assert abs(at['sections']['x'] - at['rows']['x']) <= 1 and abs(at['sections']['w'] - at['rows']['w']) <= 1, (theme, at['sections'], at['rows'])
        assert abs(at['rows']['y'] - at['credit']['bottom'] - 12) <= 1, (theme, at['rows'], at['credit'])
        assert abs(at['sections']['y'] - at['rows']['y']) <= 1 and abs(at['sections']['bottom'] - at['rows']['bottom']) <= 1, (theme, at['sections'], at['rows'])
        assert abs(at['build']['y'] - at['rows']['bottom'] - 12) <= 1, (theme, at['build'], at['rows'])
    for theme, view in shown.items():
        right1440 = [m for m in view['order'] if m in ('credit', 'build', 'rows', 'stuck', 'sections', 'others')]
        assert right1440 == ['credit', 'build', 'rows', 'sections', 'others'], (theme, right1440)
        at = view['at']
        assert abs(at['sections']['x'] - at['stage']['x']) <= 1 and abs(at['sections']['w'] - at['stage']['w']) <= 1, (theme, at['sections'], at['stage'])
        assert abs(at['sections']['x'] - at['rows']['x']) <= 1 and abs(at['sections']['w'] - at['rows']['w']) <= 1, (theme, at['sections'], at['rows'])
        assert abs(at['rows']['y'] - at['build']['bottom'] - 24) <= 1, (theme, at['rows'], at['build'])
        assert abs(at['sections']['y'] - at['rows']['y']) <= 1 and abs(at['sections']['bottom'] - at['rows']['bottom']) <= 1, (theme, at['sections'], at['rows'])
        assert abs(at['others']['y'] - at['rows']['bottom'] - 24) <= 1, (theme, at['others'], at['rows'])


@rendered.group
def test_at_390_stuck_without_sections_stays_above_build(monkeypatch):
    """#1581 fix 5 (F1): with only Build until stuck (no Sections), stuck keeps order 9 above Can I build it? (order 10) and drops its bottom divider."""
    _buildable(monkeypatch)
    _stuck(monkeypatch)
    monkeypatch.setattr(
        model_views.models3d,
        'sections',
        lambda *_args, **_kwargs: {'model_id': 'm1', 'copy_id': None, 'sections': [], 'section_of': {}},
    )
    with _world_with_models(monkeypatch, '6085-1') as base:
        phone = _wide(base, '/collection/item/set/6085-1', 390)
    expected_phone = ['back', 'stage', 'picker', 'controls', 'open3d', 'credit', 'stuck', 'build', 'others', 'text', 'aside', 'main']
    for theme in ('light', 'dark'):
        assert phone[theme]['order'] == expected_phone, (theme, phone[theme]['order'])
        assert phone[theme]['order'].index('stuck') < phone[theme]['order'].index('build'), (theme, phone[theme]['order'])
        assert phone[theme]['rowAboveBuildBorderBottom'] == '0px', (theme, phone[theme]['rowAboveBuildBorderBottom'])
        assert phone[theme]['scroll'] <= 390, (theme, phone[theme]['scroll'])


@rendered.group
def test_at_390_stuck_and_sections_split_around_build_without_double_divider(monkeypatch):
    """#1581 fix 5 (F2): with both rows and Can I build it? at 390 px, stuck sits above build with no border-bottom and Sections sits below."""
    _buildable(monkeypatch)
    _stuck(monkeypatch)
    monkeypatch.setattr(
        model_views.models3d,
        'sections',
        lambda *_args, **_kwargs: {
            'model_id': 'm1',
            'copy_id': None,
            'sections': [
                {
                    'id': 's1',
                    'name': 'Section 1',
                    'state': 'complete',
                    'parts': 10,
                    'missing': 0,
                }
            ],
            'section_of': {},
        },
    )
    with _world_with_models(monkeypatch, '6085-1') as base:
        phone = _wide(base, '/collection/item/set/6085-1', 390)
    expected_phone = ['back', 'stage', 'picker', 'controls', 'open3d', 'credit', 'stuck', 'build', 'sections', 'others', 'text', 'aside', 'main']
    for theme in ('light', 'dark'):
        assert phone[theme]['order'] == expected_phone, (theme, phone[theme]['order'])
        assert phone[theme]['rowAboveBuildBorderBottom'] == '0px', (theme, phone[theme]['rowAboveBuildBorderBottom'])
        assert phone[theme]['scroll'] <= 390, (theme, phone[theme]['scroll'])


@rendered.group
def test_between_761_and_1023_the_set_page_keeps_the_grid_of_main(monkeypatch):
    """#1607: the two-column regroup starts at 1024 px; at 900 the page stands as on main (526960d8, measured with this fixture): the hero's 5:7 grid
    with 32 between, the model across the right column, its boxes full width below."""
    with _world_with_models(monkeypatch, '7213-1', '6085-1') as base:
        copy, plain = _wide(base, '/collection/item/set/7213-1', 900), _wide(base, '/collection/item/set/6085-1', 900)
    for name, shown, main in (('7213-1', copy, {'stage': (396, 488, 336), 'copy': (16, 348), 'aside': (16, 868)}),
                              ('6085-1', plain, {'stage': (397, 483, 333), 'text': (20, 345), 'aside': (20, 860)})):
        for theme, page in shown.items():
            at = page['at']
            assert page['scroll'] <= 900, (name, theme, page['scroll'])
            stage, aside = at['stage'], at['aside']
            # The grid: content width W from the boxes below, the left column 5/12 of W - 32, the model 32 to its right, as wide as the rest.
            left = (aside['w'] - 32) * 5 / 12
            assert abs(stage['x'] - (aside['x'] + left + 32)) <= 1 and abs(stage['w'] - (aside['w'] - 32 - left)) <= 1, (name, theme, stage, aside)
            assert abs(stage['x'] - main['stage'][0]) <= 1 and abs(stage['w'] - main['stage'][1]) <= 1 and abs(stage['h'] - main['stage'][2]) <= 1, (name, theme, stage)
            for mark, (x, w) in ((k, v) for k, v in main.items() if k != 'stage'):
                assert abs(at[mark]['x'] - x) <= 1 and abs(at[mark]['w'] - w) <= 1, (name, theme, mark, at[mark])
            # As on main, the back link and the model start on one line, left at the content edge.
            assert abs(at['back']['y'] - stage['y']) <= 1 and abs(at['back']['x'] - aside['x']) <= 1, (name, theme, at['back'], stage)
            # Every right-hand element of the model stands in the right column, the boxes below everything else.
            for mark in ('controls', 'credit', 'others'):
                assert at[mark] and abs(at[mark]['x'] - stage['x']) <= 1, (name, theme, mark, at[mark])
            assert at['open3d'] and at['open3d']['x'] >= stage['x'] - 1, (name, theme, 'open3d', at['open3d'])
            assert aside['y'] >= max(b['bottom'] for b in at.values() if b and b is not aside and b['x'] >= stage['x'] - 1), (name, theme, aside)
            assert at['picker'] and abs(at['picker']['x'] - stage['x']) <= 1, (name, theme, 'picker', at['picker'], stage)
            if name == '6085-1':
                # 12 px between the parts of the right column in frame 160's order (stage, Model select, Play build and Open 3D view, credit).
                for upper, lower in (('stage', 'picker'), ('picker', 'controls'), ('controls', 'credit')):
                    assert abs(at[lower]['y'] - at[upper]['bottom'] - 12) <= 1, (name, theme, upper, lower, at[upper], at[lower])


@rendered.group
def test_below_1024_the_model_header_hides_with_the_model(monkeypatch):
    """#1607 review: below 1024 px the In the 3D model header goes when another picture is chosen or the viewer fails, as the folded block
    does on main (bw-setdetail-b.css), and comes back with the model."""
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        shown = {width: _wide(base, '/collection/item/set/7213-1', width, mode='media')['media'] for width in (390, 900)}
    for width, media in shown.items():
        assert media['start']['entries'] >= 2 and media['start']['title'] == 1, (width, media)
        assert media['other']['title'] == 0 and media['model']['title'] == 1 and media['failed']['title'] == 0, (width, media)


@rendered.group
def test_photo_thumb_picks_the_photo_into_the_stage(monkeypatch):
    """#1678: clicking the copy's photo thumb in the picture picker shows the photo in the stage instead of opening the generic lightbox."""
    node, chrome = rendered.need_node(), rendered.chrome()
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        page = fetch(base, '/collection/item/set/7213-1')
        expected_src = page.select_one('.bm-strip [data-bm-entry="photo"] img')['src'].removesuffix('?w=320')
        has_picture = page.select_one('.bm-strip [data-bm-entry="picture"]') is not None
        result = subprocess.run([node, 'tests/toni_bw_hero_photo.cjs', str(chrome), base + '/collection/item/set/7213-1', '1440'],
                                capture_output=True, text=True, timeout=240, cwd=screen_gate.ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    shown = json.loads(result.stdout.splitlines()[0])
    assert shown['thumb_checked'] is True, shown
    assert shown['stage_src'] == expected_src and shown['stage_visible'] is True, (expected_src, shown)
    assert shown['lightbox_open'] is False, shown
    assert shown['after_3d']['model_visible'] is True and shown['after_3d']['photo_hidden'] is True, shown
    if has_picture:
        assert shown['after_picture']['stage_visible'] is True and shown['after_picture']['picture_visible'] is True, shown


@rendered.group
def test_at_1440_a_set_picture_without_a_model_is_not_cropped(monkeypatch):
    """#1607 review: the split's 3D box is 16:10; the catalogue picture (16:11) of a set whose model is still pending is fitted into it, never
    cropped (DESIGN-CHECK, set images)."""
    with _world_with_models(monkeypatch, '7213-1', state='pending', alternate=False) as base:
        shown = _wide(base, '/collection/item/set/7213-1', mode='plain')
    for theme, page in shown.items():
        stage, picture = page['stage'], page['picture']
        assert picture, (theme, page['at'])
        assert picture['x'] >= stage['x'] - 1 and picture['y'] >= stage['y'] - 1, (theme, stage, picture)
        assert picture['x'] + picture['w'] <= stage['x'] + stage['w'] + 1 and picture['bottom'] <= stage['bottom'] + 1, (theme, stage, picture)
        assert page['scroll'] <= 1440


@rendered.group
def test_at_1440_the_wish_page_stands_in_two_columns(monkeypatch):
    """#1607 slice 4, frame 165: the wish page of screen 46 with a ready 3D model; its answer and parts in the left column, the model in the right."""
    with _world_with_models(monkeypatch, world='demo-wish-parts', items="SELECT item_id FROM wish WHERE id='wish-parts'", alternate=False) as base:
        shown, phone = _wide(base, '/collection/wishes/wish-parts'), _wide(base, '/collection/wishes/wish-parts', 390)
    _assert_two_columns(shown, box_gap=24, aside=2, frame=165)                   # the wish's own box and Prices
    # No Can I build it? here: the wished set has a copy in this world, and the box shows only for a set without one (model_views).
    assert [b['name'] for b in shown['light']['left']['boxes']][-2:] == ['bc-wish-answer', 'consists'], shown['light']['left']['boxes']
    # The phone order is frame 160's: the model, the picker, the one actions row (Play build, Open 3D view), the credit, the rows, then the text.
    expected_phone = ['back', 'stage', 'controls', 'open3d', 'credit', 'sections', 'text', 'answer', 'aside', 'main']
    for theme in ('light', 'dark'):
        assert phone[theme]['order'] == expected_phone, (theme, phone[theme]['order'])
        assert phone[theme]['scroll'] <= 390, (theme, phone[theme]['scroll'])


@rendered.group
def test_1652_the_wish_pages_full_view_link_opens(monkeypatch):
    """#1652: a wish's full view opens (the route's detail has no wish_id), so the wish page keeps its Open 3D view link (frame 165)."""
    with _world_with_models(monkeypatch, world='demo-wish-parts', items="SELECT item_id FROM wish WHERE id='wish-parts'", alternate=False) as base:
        with urllib.request.urlopen(base + '/collection/wishes/wish-parts', timeout=30) as response:
            assert response.status == 200
            body = response.read().decode('utf-8')
        links = [href.replace('&amp;', '&') for href in re.findall(r'href="(/collection/item/\d+/3d[^"]*)"', body)]
        assert links
        for href in links:
            with urllib.request.urlopen(base + href, timeout=30) as response:
                assert response.status == 200, href


def _buildable(monkeypatch):
    """Can I build it? shows for a ready model: the stub of test_model3d_setpage._real_buildable (517 of 631 parts)."""
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: {
        'percent': 82, 'parts_available': 517, 'parts_total': 631, 'missing_parts': 114, 'missing_lines': 13,
        'not_matched': 0, 'not_matched_lines': [],
        'export_url': '/workbench/build-scout/x/export'})


def _stuck(monkeypatch):
    """Ensure the ready 3D model carries a Build until stuck row for layout tests."""
    orig_render = jinja2.Template.render
    entry = {'url': '/collection/item/set/6085-1/stuck', 'sentence': 'Stuck at step 3'}

    def with_stuck(self, *args, **kwargs):
        ctx = args[0] if args and isinstance(args[0], dict) else kwargs
        model = ctx.get('model3d')
        if isinstance(model, dict) and model.get('state') == 'ready' and not model.get('stuck'):
            model = {**model, 'stuck': entry}
            if args and isinstance(args[0], dict):
                args = ({**ctx, 'model3d': model}, *args[1:])
            else:
                kwargs = {**kwargs, 'model3d': model}
        elif isinstance(ctx.get('detail'), dict):
            dm = ctx['detail'].get('model3d')
            if isinstance(dm, dict) and dm.get('state') == 'ready' and not dm.get('stuck'):
                detail = {**ctx['detail'], 'model3d': {**dm, 'stuck': entry}}
                if args and isinstance(args[0], dict):
                    args = ({**ctx, 'detail': detail}, *args[1:])
                else:
                    kwargs = {**kwargs, 'detail': detail}
        return orig_render(self, *args, **kwargs)

    monkeypatch.setattr(jinja2.Template, 'render', with_stuck)


def _assert_build_under_the_model(shown):
    """Frame 165: Can I build it? stands in the right column 24 px under the model's block (x12_frames.py, GAP)."""
    for theme, page in shown.items():
        blocks = page['right']['blocks']
        names = [b['name'] for b in blocks]
        assert names[:2] == ['bm-hero-model', 'bm-build'], (theme, names)
        assert abs(blocks[1]['y'] - blocks[0]['bottom'] - 24) <= 1, (theme, blocks[:2])


def _assert_media_follows_the_choice(media):
    """bw-hero-media.js on the two-column page: the model's rows in the left column and the Model select beside Other models show only while the
    3D model is the chosen medium, and hide for good when the viewer fails; the In the 3D model header goes with its rows."""
    assert media['start']['entries'] >= 2, media
    assert media['start']['rows'] > 0 and media['start']['picker'] == 1 and media['start']['title'] == 1, media
    assert media['other']['rows'] == 0 and media['other']['picker'] == 0 and media['other']['title'] == 0, media
    assert media['model'] == media['start'], media
    assert media['failed']['rows'] == 0 and media['failed']['picker'] == 0 and media['failed']['title'] == 0, media


def _assert_models_side_by_side(shown):
    """Frame 110: the Model select stands beside Other models, their tops level."""
    for theme, page in shown.items():
        others, picker = page['models']['others'], page['models']['picker']
        assert picker['x'] >= others['x'] + others['w'] - 1 and abs(picker['y'] - others['y']) <= 1, (theme, page['models'])


@rendered.group
def test_the_sell_box_chevron_sits_on_the_missing_parts_line():
    """#1576: the chevron before 'Missing parts · N pieces', and the one before 'Price records · N' in Prices, is centred on its label's first
    line (not on the 44 px tap height) and starts on the box's text edge, at 390 and 1440, light and dark, shut and open; open turns it."""
    node, chrome = rendered.need_node(), rendered.chrome()
    with screen_gate.world('frames-setdetail') as base:
        result = subprocess.run([node, 'tests/toni_bw_sell_chevron.cjs', str(chrome), base + '/collection/item/set/7213-1', '390', '1440'],
                                capture_output=True, text=True, timeout=240, cwd=screen_gate.ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(json.loads(result.stdout.splitlines()[0])) == 16


def test_the_sell_box_chevron_rule_aligns_to_the_first_line():
    """#1576 without Chrome (PRs run none): the sell box's deduction chevron and the Price records chevron start at the top and sit in the middle of the first 1.4em line."""
    css = (Path(__file__).parent.parent / 'static/web/toni/bw-setdetail-b.css').read_text()
    rule = css.split('#bw-collection[data-b-copy] .bc-sell .bc-sell-dis>summary::before {', 1)[1].split('}', 1)[0]
    assert 'align-self:flex-start' in rule and 'margin-top:calc((1.4em - 16px) / 2)' in rule
    assert 'font:400 13.5px/1.4 ' in css.split('.bc-sell-dis>summary {', 1)[1].split('}', 1)[0]
    # The same in Prices (Price records · N): its summary gets the 1.4 line the margin is computed from.
    records = '#bw-collection[data-b-copy] [data-module="prices"] .bc-price-records>summary'
    rule = css.split(records + '::before {', 1)[1].split('}', 1)[0]
    assert 'align-self:flex-start' in rule and 'margin-top:calc((1.4em - 16px) / 2)' in rule
    assert records + ' {line-height:1.4}' in css

def test_missing_identity_splits_missing_and_damaged():
    """The short-part deficit line splits missing and damaged pieces and caps damaged at the rest (#1396)."""
    templates_dir = Path(__file__).resolve().parents[1] / 'templates'
    env = environment(str(templates_dir), autoescape=False)
    env.tests['plain_day'] = lambda value: False
    env.globals.update(toni_part_name=lambda name: name, toni_nowrap_tail=lambda text: text, toni_icon=lambda name: '')
    missing_identity = env.get_template('web/toni/brickwork/collection_modules.html').module.missing_identity

    cases = [
        (dict(quantity=2, deficit=1, missing=1, damaged=0), 'needs 2 · 1 missing'),
        (dict(quantity=2, deficit=1, missing=0, damaged=1), 'needs 2 · 1 damaged'),
        (dict(quantity=4, deficit=3, missing=2, damaged=1), 'needs 4 · 2 missing · 1 damaged'),
        (dict(quantity=2, deficit=2, missing=5, damaged=5), 'needs 2 · 2 missing'),
        (dict(quantity=2, deficit=2, missing=1, damaged=5), 'needs 2 · 1 missing · 1 damaged'),
    ]
    base = dict(item_type='P', name='Brick 1 x 4', item_no='3010', number_text='3010',
                unidentified=False, unresolved=False, color_id=5, color_name='Red', rgb='C91A09', ink='#fff')
    for overrides, expected in cases:
        html = missing_identity({**base, **overrides}, need=True)
        assert BeautifulSoup(str(html), 'html.parser').select_one('.bc-missing-need').get_text() == expected
