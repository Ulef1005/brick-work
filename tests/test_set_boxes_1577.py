"""Set detail aside box order (#1577): reorder owned set copy modules and preserve wish aside order."""
import subprocess
from pathlib import Path

from bs4 import BeautifulSoup

from brickwork.core.sources.base import now
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401


def copy_page(client, item_id, copy_id):
    response = client.get(f'/collection/item/{item_id}?copy={copy_id}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def aside_modules(page):
    return [m['data-module'] for m in page.select('aside.bc-detail-aside > [data-module]')]


def test_set_copy_aside_module_order(coll, client):
    fresh = now().isoformat()
    coll.setting('bricklink_region', 'eu')
    coll.setting('bricklink_currency', 'EUR')
    keep = coll.item('sets', '1000-1')
    coll.price(keep, '58.00', condition='used', sold=14, observed=fresh, region='eu')
    coll.price(coll.item('parts', '3001'), '0.35', colour=coll.colour('4'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('parts', '3023'), '0.10', colour=coll.colour('15'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('minifigs', 'fig-000004'), '5.30', condition='used', region='eu', observed=fresh)
    copy = coll.add_copy('1000-1', condition='used', completeness='incomplete')
    coll.mark(copy, '3001', '4', missing=2)
    coll.mark(copy, '3023', '15', missing=1)
    coll.mark_figure(copy, 'fig-000004', missing=1)
    coll.tag('copy', copy, coll.flag('Set is checked', 'status'))
    page = copy_page(client, keep, copy)
    assert page.select_one('#bw-collection[data-b-copy]') is not None
    assert aside_modules(page) == ['info', 'part-list', 'links', 'prices', 'value', 'sell']


def test_set_wish_aside_keeps_main_module_order(world, client):
    response = client.get(f'/collection/wishes/{world.wish_set}')
    assert response.status_code == 200
    page = BeautifulSoup(response.data, 'html.parser')
    assert page.select_one('#bw-collection[data-b-wish]') is not None
    assert aside_modules(page) == ['wanted', 'prices']


# ---- slice 2: the six aside boxes of an owned copy fold

TITLES = {'info': 'Info', 'part-list': 'Part list', 'links': 'Links', 'prices': 'Prices', 'value': 'Value · Copy', 'sell': 'Sell this copy · Copy'}


def owned_copy_page(coll, client, used_price=True):
    fresh = now().isoformat()
    coll.setting('bricklink_region', 'eu')
    coll.setting('bricklink_currency', 'EUR')
    keep = coll.item('sets', '1000-1')
    if used_price:
        coll.price(keep, '58.00', condition='used', sold=14, observed=fresh, region='eu')
    coll.price(coll.item('parts', '3001'), '0.35', colour=coll.colour('4'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('parts', '3023'), '0.10', colour=coll.colour('15'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('minifigs', 'fig-000004'), '5.30', condition='used', region='eu', observed=fresh)
    copy = coll.add_copy('1000-1', condition='used', completeness='incomplete', price='40.00', currency='EUR')
    coll.mark(copy, '3001', '4', missing=2)
    coll.mark(copy, '3023', '15', missing=1)
    coll.mark_figure(copy, 'fig-000004', missing=1)
    coll.tag('copy', copy, coll.flag('Set is checked', 'status'))
    return copy_page(client, keep, copy)


def aside_box(page, module):
    return page.select_one(f'aside.bc-detail-aside > [data-module="{module}"]')


def fold_key(box):
    key = box.select_one('h2 > button.bw-fold-toggle > .bw-fold-key')
    return key.get_text() if key else None


def test_set_copy_aside_boxes_fold_and_start_shut(coll, client):
    page = owned_copy_page(coll, client)
    for module, title in TITLES.items():
        box = aside_box(page, module)
        assert box is not None and box.has_attr('data-fold') and 'bw-fold' in box['class'], module
        toggle = box.select_one('h2 > button.bw-fold-toggle[aria-expanded="false"][aria-controls]')
        assert toggle is not None and toggle.get_text().startswith(title), module
        assert toggle['aria-controls'] == f'bw-box-{module}'
        body = box.select_one('#' + toggle['aria-controls'])
        assert body is not None and body.has_attr('hidden') and 'bw-fold-body' in body['class'], module
        assert toggle.select_one('svg') is not None, 'the chevron'
        assert not toggle.select('button, a'), 'the actions stay outside the toggle'
    assert page.select_one('.bc-detail-aside [data-fold]') is not None
    assert len(page.select('aside.bc-detail-aside [data-fold]')) == 6
    # Edit, Switch, Update price and Preview stay next to the header, not in the folded body.
    for selector in ('[data-module="info"] .bc-info-edit', '[data-module="prices"] [data-bc-fetch-prices]', '[data-module="sell"] [data-bw-open="bc-sell-preview"]'):
        button = page.select_one('aside.bc-detail-aside ' + selector)
        if button is not None:
            assert button.find_parent(class_='bw-fold-body') is None and button.find_parent(class_='bw-fold-toggle') is None, selector
    # The fetch status line is reachable while the box is folded.
    status = aside_box(page, 'prices').select_one('[data-bc-fetch-status]')
    if status is not None:
        assert status.find_parent(class_='bw-fold-body') is None
    # The sell dialog is outside the hidden body, or it could not open.
    dialog = aside_box(page, 'sell').select_one('dialog#bc-sell-preview')
    assert dialog is not None and dialog.find_parent(class_='bw-fold-body') is None


def test_set_copy_fold_key_figures(coll, client):
    page = owned_copy_page(coll, client)
    assert fold_key(aside_box(page, 'info')) == 'Used · checked'
    lines = aside_box(page, 'part-list')
    assert fold_key(lines).endswith(' lines') and lines.select_one('p.mono').get_text().startswith(fold_key(lines))
    links = aside_box(page, 'links')
    wanted = [p.select_one('h3').get_text() for p in links.select('.bi-provider') if p.select('.bi-link:not(.bi-nokey)')]
    assert fold_key(links) == (' · '.join(wanted) if wanted else None)
    used = aside_box(page, 'prices').select_one('.bc-price .mono')
    assert fold_key(aside_box(page, 'prices')).startswith('Used ') and fold_key(aside_box(page, 'prices'))[5:] in used.get_text()
    gain = aside_box(page, 'value').select_one('.bc-value-gain b')
    assert fold_key(aside_box(page, 'value')) == (gain.get_text() if gain else None)
    ask = aside_box(page, 'sell').select_one('.bc-sell-price b')
    assert fold_key(aside_box(page, 'sell')) == (ask.get_text() if ask else None)


def test_set_copy_fold_key_left_out_when_empty(coll, client):
    page = owned_copy_page(coll, client, used_price=False)
    prices = aside_box(page, 'prices')
    assert prices.select_one('h2 > button.bw-fold-toggle') is not None
    assert prices.select_one('.bw-fold-key') is None
    assert not any(not k.get_text().strip() for k in page.select('.bw-fold-key')), 'a key is never empty'


def test_other_pages_have_no_fold_markup(world, coll, client):
    urls = {
        'wish': f'/collection/wishes/{world.wish_set}',
        'stock': f'/collection/item/{world.brick}?stock={world.stock_brick}&colour={world.red}',
        'figure': f'/collection/item/{world.figure}',
        'set without a copy': f'/collection/item/{world.gate}',
    }
    for name, url in urls.items():
        response = client.get(url)
        assert response.status_code == 200, name
        page = BeautifulSoup(response.data, 'html.parser')
        aside = page.select_one('aside.bc-detail-aside')
        assert aside is not None, name
        text = str(aside)
        for word in ('bw-fold', 'bw-fold-toggle', 'data-fold', 'aria-expanded'):
            assert word not in text, (name, word)
        assert not page.select('[data-fold]'), name


# ---- slice 3: status, the 3D model, Consists of and Other models fold too

SLICE3 = ('status', 'model3d', 'consists', 'other-models')


def module_boxes(page, module):
    return page.select(f'[data-module="{module}"]')


def test_set_copy_slice3_boxes_fold(coll, client):
    page = owned_copy_page(coll, client)
    seen = 0
    for module in SLICE3:
        boxes = module_boxes(page, module)
        if module == 'other-models' and not boxes:
            continue  # no other model in the fixture data
        if module == 'model3d' and not boxes:
            continue  # no ready 3D model in the fixture data
        assert len(boxes) == 1, module
        box = boxes[0]
        seen += 1
        assert box.has_attr('data-fold') and 'bw-fold' in box['class'], module
        toggle = box.select_one('button.bw-fold-toggle[aria-controls]')
        assert toggle is not None and toggle.select_one('svg') is not None, module
        assert toggle['aria-controls'] == f'bw-box-{module}'
        body = box.select_one('#' + toggle['aria-controls'])
        assert body is not None and 'bw-fold-body' in body['class'], module
        if module == 'other-models':
            assert toggle['aria-expanded'] == 'false' and body.has_attr('hidden')
        else:
            assert toggle['aria-expanded'] == 'true' and not body.has_attr('hidden'), module
    assert module_boxes(page, 'status') and module_boxes(page, 'consists')
    assert seen >= 2
    # The check actions stay outside the status toggle and body, and the ids the scripts read stay.
    head = page.select_one('[data-bc-copy-head]')
    assert head.select_one('[data-bc-pl-progress]') is module_boxes(page, 'status')[0]
    actions = head.select_one('.bc-check-actions')
    if actions is not None:
        assert actions.find_parent(class_='bw-fold') is None
    key = module_boxes(page, 'status')[0].select_one('h3 > button > .bw-fold-key')
    assert key is not None and key.get_text().count('/') == 1


def test_set_copy_other_models_key(coll, client):
    page = owned_copy_page(coll, client)
    boxes = module_boxes(page, 'other-models')
    if not boxes:
        import pytest
        pytest.skip('the fixtures have no set with other models')
    import re
    key = boxes[0].select_one('h3 > button > .bw-fold-key')
    assert key is not None and re.fullmatch(r'\d+ models?', key.get_text())
    assert key.get_text() == '1 model' or not key.get_text().startswith('1 ')


def test_other_pages_have_no_slice3_fold(world, coll, client):
    urls = {
        'wish': f'/collection/wishes/{world.wish_set}',
        'stock': f'/collection/item/{world.brick}?stock={world.stock_brick}&colour={world.red}',
    }
    for name, url in urls.items():
        response = client.get(url)
        assert response.status_code == 200, name
        page = BeautifulSoup(response.data, 'html.parser')
        for module in SLICE3:
            for box in module_boxes(page, module):
                assert not box.has_attr('data-fold'), (name, module)
                assert 'bw-fold' not in (box.get('class') or []), (name, module)
        assert not page.select('.bw-fold-toggle, .bw-fold-body, [data-fold]'), name


def test_set_boxes_runtime_harness():
    rendered.need_node()
    subprocess.run(['node', str(Path(__file__).with_name('toni_bw_set_boxes_runtime.cjs'))], check=True, capture_output=True, text=True)


def test_the_fold_header_and_the_3d_block_survive_the_desktop_and_hidden_group_rules():
    css = (Path(__file__).parent.parent / 'static/web/toni/bw-setdetail-b.css').read_text()
    # The 768 px rule in bw-collection.css clips the plain inventory heading to 1 px; the fold header must undo it.
    assert 'clip-path:none' in css.split('[data-module="consists"].bw-fold .bc-inventory-heading {', 1)[1].split('}', 1)[0]
    # A 3D block whose group is hidden hides with it, although the fold body now sits between them.
    assert '.bm-block:has(> .bw-fold-body > .bm-group[hidden]) {display:none}' in css
