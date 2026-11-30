"""#521 slice C: the BrickLink wanted-list page and its file. Invented data; nothing leaves for BrickLink."""
import csv
import io
from contextlib import closing
from xml.etree import ElementTree as ET

import pytest

from brickwork.core import orders, wishlists
from brickwork.core.connect import connect
from brickwork.core.sync import bricklink_run
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401
from tests.test_sync_bricklink_page import soup, BASE
from tests.test_sync_bricklink_page import remote  # noqa: F401


@pytest.fixture
def store(coll):
    """The default list with two wishes: red 3001 x3 ('any', a note with markup, a maximum of 1.25 EUR) and set 1000-2 x2 (new)."""
    part = coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'), quantity=3, condition='any', note='A & B < C', max_price='1.25', currency='EUR')
    kit = coll.add_wish(coll.item('sets', '1000-2'), quantity=2, condition='new')
    coll.part, coll.kit = part, kit
    return coll


def test_core_counts_and_export_choices(store, read):
    assert wishlists.counts(store.db) == {'default': {'sets': 1, 'parts': 1}}
    with read() as db:
        sets = wishlists.export(db, 'default', include='sets')
        parts = wishlists.export(db, 'default', include='parts')
    sets_items = ET.fromstring(sets['content']).findall('ITEM')
    parts_items = ET.fromstring(parts['content']).findall('ITEM')
    assert len(sets_items) == 1 and sets_items[0].findtext('ITEMTYPE') == 'S'
    assert len(parts_items) == 1 and parts_items[0].findtext('ITEMTYPE') == 'P'

    with read() as db:
        used = wishlists.export(db, 'default', condition='used')
    by_type = {i.findtext('ITEMTYPE'): i for i in ET.fromstring(used['content']).findall('ITEM')}
    assert by_type['P'].findtext('CONDITION') == 'U'                 # 'any' takes the chosen condition
    assert by_type['S'].findtext('CONDITION') == 'N'                 # the set's own 'new' stays

    with read() as db:
        plain = wishlists.export(db, 'default', condition=None)
    by_type = {i.findtext('ITEMTYPE'): i for i in ET.fromstring(plain['content']).findall('ITEM')}
    assert by_type['P'].find('CONDITION') is None

    for kwargs in ({'include': 'x'}, {'condition': 'bad'}):
        with pytest.raises(ValueError):
            with read() as db:
                wishlists.export(db, 'default', **kwargs)

    with read() as db:
        included = wishlists.export(db, 'all', format='rebrickable', include='sets')
        legacy = wishlists.export(db, 'all', format='rebrickable', kind='sets')
        assert included['content'] == wishlists.export(db, 'all', format='rebrickable')['content']
    assert list(csv.reader(io.StringIO(legacy['content']))) == [['Set Number', 'Quantity'], ['1000-2', '2']]


def test_site_page_says_wanted_lists_come_by_file(client, remote):
    page = soup(client.get(BASE))
    block = page.select_one('[data-bl-wanted]')
    assert block is not None
    text = block.get_text(' ', strip=True)
    assert 'Wanted lists by file' in text
    assert 'BrickLink offers no wanted lists through its API' in text
    link = block.select_one('a[href$="/workbench/sync/bricklink/wanted"]')
    assert link is not None and link.get_text(strip=True) == 'Build a wanted-list file'
    table = [[c.get_text(' ', strip=True) for c in tr.select('td')] for tr in page.select('[data-rb-what] tbody tr')]
    assert any(row[:2] == ['Wanted lists', 'By file'] for row in table)


def test_wanted_page_picks_a_list_and_shows_the_file(client, remote, store):
    page = soup(client.get(BASE + '/wanted'))
    assert page.select_one('[data-bl-wl-pick]')
    assert page.select_one('[data-bl-wl-file]')
    assert page.select_one('[data-bl-wl-upload]')

    radio = page.select_one('input[name=list][checked]')
    assert radio is not None and radio['value'] == 'default'
    label = radio.find_parent('label') or (page.select_one('label[for="%s"]' % radio['id']) if radio.get('id') else None)
    assert label is not None and '1 set · 1 part' in label.get_text(' ', strip=True)

    xml = page.select_one('pre[data-bl-xml]').get_text()
    assert '<INVENTORY>' in xml and '<ITEMID>3001</ITEMID>' in xml and '…' in xml
    assert '<ITEMID>1000-2</ITEMID>' in page.select_one('[data-bl-xml-full]').get_text()
    assert '2 items. BrickLink reads this as a wanted list.' in page.select_one('.sr-lede').get_text(' ', strip=True)
    download = page.select_one('a[download]')
    assert download['href'].startswith(BASE + '/wanted/file') and 'list=default' in download['href']
    upload = page.select_one('a[href="https://www.bricklink.com/v2/wanted/upload.page"]')
    assert 'noopener' in upload.get('rel', [])
    assert 'Brick Work does not see what happens there.' in page.get_text(' ', strip=True)

    sets_only = soup(client.get(BASE + '/wanted?include=sets'))
    assert '1 item.' in sets_only.select_one('.sr-lede').get_text(' ', strip=True)
    assert '<ITEMTYPE>P</ITEMTYPE>' not in sets_only.select_one('pre[data-bl-xml]').get_text()

    used = soup(client.get(BASE + '/wanted?condition=used'))
    assert '<CONDITION>U</CONDITION>' in used.select_one('pre[data-bl-xml]').get_text()

    bad = soup(client.get(BASE + '/wanted?include=x&condition=y'))
    assert '2 items.' in bad.select_one('.sr-lede').get_text(' ', strip=True)

    fallback = soup(client.get(BASE + '/wanted?list=nope'))
    assert fallback.select_one('input[name=list][checked]')['value'] == 'default'


def test_wanted_file_downloads_xml_for_the_chosen_list(client, remote, store):
    response = client.get(BASE + '/wanted/file?list=default')
    assert response.status_code == 200
    assert response.headers['Content-Type'].startswith('application/xml')
    assert response.headers['Content-Disposition'] == 'attachment; filename=wanted-list.xml'
    root = ET.fromstring(response.data)
    assert root.tag == 'INVENTORY' and len(root.findall('ITEM')) == 2
    assert 'A &amp; B &lt; C' in response.get_data(as_text=True)

    fallback = client.get(BASE + '/wanted/file?list=nope')
    assert fallback.status_code == 200 and len(ET.fromstring(fallback.data).findall('ITEM')) == 2
    single = client.get(BASE + '/wanted/file?list=default&include=sets')
    items = ET.fromstring(single.data).findall('ITEM')
    assert single.status_code == 200 and len(items) == 1 and items[0].findtext('ITEMTYPE') == 'S'


def test_wanted_page_when_the_only_list_has_no_wishes(client, remote, world, pair):
    with closing(connect(pair)) as db:
        db.execute("UPDATE wish SET archived_at='2026-11-01T00:00:00.000Z'")
        db.commit()
    page = soup(client.get(BASE + '/wanted'))
    assert 'Nothing to put in a file for this choice' in page.get_text(' ', strip=True)
    assert not page.select_one('a[download]')


def test_nothing_is_sent_to_bricklink(client, remote, store, monkeypatch):
    def fail(db):
        raise AssertionError('BrickLink must not be called')

    monkeypatch.setattr(bricklink_run, 'BrickLink', fail)
    monkeypatch.setattr(orders, 'BrickLink', fail, raising=False)
    assert client.get(BASE + '/wanted').status_code == 200
    assert client.get(BASE + '/wanted/file?list=default').status_code == 200


def test_core_counts_add_up_kinds(store):
    part = store.db.execute("SELECT * FROM wish WHERE wishlist_id='default' AND kind='part' AND archived_at IS NULL").fetchone()
    cols = [r['name'] for r in store.db.execute('PRAGMA table_xinfo(wish)') if r['hidden'] not in (2, 3)]

    def add(kind, item, identifier):
        store.project(item)
        values = {c: part[c] for c in cols}
        values.update(id=identifier, kind=kind, item_id=item)
        if kind != 'part':
            values['color_id'] = None
        store.db.execute('INSERT INTO wish(' + ','.join(values) + ') VALUES(' + ','.join('?' for _ in values) + ')', tuple(values.values()))

    def pick(kind):
        row = store.db.execute(
            "SELECT id FROM catalogue.item WHERE kind=? AND retired_at IS NULL AND id NOT IN (SELECT item_id FROM main.wish WHERE wishlist_id='default') ORDER BY id LIMIT 1",
            (kind,),
        ).fetchone()
        return row[0] if row is not None else None

    add('part', pick('part'), 'deadbeef' * 4)
    other_ids = ['cafebabe' * 4, 'feedface' * 4]
    added = 0
    for kind in ('minifigure', 'box'):
        item = pick(kind)
        if item is not None:
            add(kind, item, other_ids[added])
            added += 1
    if added < 2:
        kinds = [r[0] for r in store.db.execute('SELECT DISTINCT kind FROM catalogue.item') if r[0] not in ('set', 'part')]
        for kind in kinds:
            while added < 2:
                item = pick(kind)
                if item is None:
                    break
                add(kind, item, other_ids[added])
                added += 1
    assert added == 2
    store.db.commit()
    assert wishlists.counts(store.db)['default'] == dict(sets=1, parts=2)
