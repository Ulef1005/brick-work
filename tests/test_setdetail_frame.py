"""Set detail in the B′ design (frame 12, #507): the 'frames-setdetail' world stages 7213-1 copy 1 with the frame's gaps, loose stock, prices and part-out coverage."""
from decimal import Decimal
import json
import subprocess
from pathlib import Path

from bs4 import BeautifulSoup
import jinja2
import pytest

from brickwork.core import partout, selling
from brickwork.core.admin import database
from brickwork.demo import clock, frames_setdetail
from scripts import screen_gate
from tests import rendered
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
        assert head.select_one('[data-bc-pl-checked]')['aria-checked'] == 'true'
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
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(templates_dir)))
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
