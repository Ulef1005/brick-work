"""Owned set copy page (#1700): the focus rules of the Add page, fold boxes that hold an error or notice, and the receipt slot outside the fold body."""
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from flask import render_template_string

from tests.app4 import app4, client, coll, csrf, pair, post, read  # noqa: F401 (fixtures)
from tests.m10a_data import build_world, make_a_pair
from tests.sources4 import keyed

ROOT = Path(__file__).parent.parent


@pytest.fixture
def pair(tmp_path):                                                    # noqa: F811  (the fixture pair with three versions of 1000-1)
    return make_a_pair(tmp_path)


@pytest.fixture
def w(coll, monkeypatch):
    keyed(monkeypatch, 'bricklink', 'rebrickable')
    return build_world(coll)


def copy_page(client, item_id, copy_id):
    response = client.get(f'/collection/item/{item_id}?copy={copy_id}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def test_the_focus_rules_of_the_checked_inputs_exist():
    css = (ROOT / 'static/web/toni/bw-add-b.css').read_text()
    selectors = [rule.split('{', 1)[0] for rule in re.findall(r'[^{}]+\{[^{}]*\}', css)]
    assert len([s for s in selectors if 'input:checked:focus-visible+span' in s]) >= 2


@pytest.mark.parametrize('module,macro,value', [
    ('sell', 'sell_card', dict(state='error', label='Set 1')),
    ('value', 'value_card', dict(error=True, label='Set 1')),
])
def test_a_load_error_renders_the_fold_box_open(app4, module, macro, value):
    source = f"{{% from 'web/toni/brickwork/{module}_module.html' import {macro} with context %}}{{{{ {macro}(v,fold) }}}}"

    def render(fold):
        with app4.test_request_context('/'):
            return BeautifulSoup(render_template_string(source, v=value, fold=fold), 'html.parser').select_one(f'[data-module="{module}"]')

    box = render(True)
    assert box.has_attr('data-fold') and box.has_attr('data-fold-notice')
    assert box.select_one('button.bw-fold-toggle')['aria-expanded'] == 'true'
    body = box.select_one(f'#bw-box-{module}')
    assert body is not None and not body.has_attr('hidden') and 'did not load' in body.get_text()
    plain = render(False)
    assert not plain.has_attr('data-fold-notice') and not plain.select('[aria-expanded], .bw-fold-body')


@pytest.mark.parametrize('where,copy', [('gate', 'copy_d'), ('keep', 'copy_e')])
def test_a_pending_or_changed_list_opens_the_part_list_box(client, w, where, copy):
    box = copy_page(client, getattr(w, where), getattr(w, copy)).select_one('[data-module="part-list"]')
    assert box.has_attr('data-fold-notice')
    assert box.select_one('button.bw-fold-toggle')['aria-expanded'] == 'true'
    assert not box.select_one('#bw-box-part-list').has_attr('hidden')


def test_a_copy_without_a_notice_keeps_the_part_list_box_shut(client, w):
    box = copy_page(client, w.keep, w.copy_f).select_one('[data-module="part-list"]')
    assert not box.has_attr('data-fold-notice')
    assert box.select_one('button.bw-fold-toggle')['aria-expanded'] == 'false'
    assert box.select_one('#bw-box-part-list').has_attr('hidden')


def test_the_receipt_slot_is_outside_the_fold_body(client, w):
    slot = copy_page(client, w.keep, w.copy_f).select_one('[data-bc-pl-receipt]')
    assert slot is not None and slot.find_parent(class_='bw-fold-body') is None
    assert slot.find_parent('section', attrs={'data-module': 'consists'}) is not None
    source = (ROOT / 'templates/web/toni/brickwork/collection_modules.html').read_text()
    assert source.index('data-bc-pl-receipt') < source.index('id="bw-box-consists"')
