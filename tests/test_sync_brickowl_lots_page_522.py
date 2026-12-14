"""#522 slice 7a: the Brick Owl pages for loose stock lots: the choose tick, the preview rows and the result line. Invented data, no network."""
import pytest
from cryptography.fernet import Fernet

from brickwork.core.sources import base, brickowl
from brickwork.core import sync
from brickwork.core.sync import adapters, run_job
from tests.app4 import app4, client  # noqa: F401
from tests.sources4 import keyed, unkeyed
from tests.test_sync_brickowl_lots_522 import build_lot, figure_lot, part_lot
from tests.test_sync_brickowl_page import BASE, choose, db_of, form_of, link_of, pair, soup, start, text, token  # noqa: F401
from tests.test_sync_brickowl_run import BrickOwl as Base


class Lots(Base):
    def __init__(self):
        super().__init__()
        self.wishlist_extra = []
        self.extra = [part_lot('2', '3001-55', 3), figure_lot('5', '771', 2), build_lot('6', '500-1', 1)]

    def __call__(self, request):
        path = request.full_url.split('/v1/')[1].split('?')[0]
        if path == 'collection/lots':
            self.calls.append((path, {}))
            return self._lots()
        if path == 'wishlist/lots':
            self.calls.append((path, {}))
            return super().__call__(request) + self.wishlist_extra
        if path == 'catalog/color_list':
            self.calls.append((path, {}))
            return {'55': {'name': 'Red', 'bl_ids': [5]}, '56': {'name': 'White', 'bl_ids': [1]}}
        return super().__call__(request)

    def _lots(self):
        return [dict(lot_id=i, boid=self.boids[n], type='Set', qty=str(q), con='used', full_con=None, price=None, note=None,
                     ids=[{'id': n.removesuffix('-1') if n.endswith('-1') else n, 'type': 'set_number'}]) for i, n, q in self.lots['owned']] + self.extra


@pytest.fixture
def remote(pair, monkeypatch):
    unkeyed(monkeypatch)
    keyed(monkeypatch, 'brickowl')
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)
    fake = Lots()
    monkeypatch.setattr(brickowl.BrickOwl, 'batch_id_lookup',
                        lambda _c, numbers, item_type='Set', id_type='set_number': ({n: [str(fake.boids[n])] for n in numbers if n in fake.boids}, []))
    monkeypatch.setattr(base, 'transport', fake)
    monkeypatch.setattr(adapters, 'transport', fake)
    return fake


def to_preview(client, csrf, **changes):
    run_id = start(client, csrf, **changes)
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    return run_id


def test_the_choose_page_has_the_loose_tick_on_by_default_and_saves_it(client, remote, pair):
    csrf = token(client)
    page = soup(client.get(BASE + '/choose'))
    box = page.select_one('input[name=loose]')
    assert box is not None and box.has_attr('checked')
    assert 'Parts, minifigures and minibuilds come in as loose stock' in text(page)
    assert 'Everything else' not in text(page)
    choose(client, csrf, loose_posted='1')      # the box left out of the post: unticked
    assert link_of(pair)['loose'] is False
    assert not soup(client.get(BASE + '/choose')).select_one('input[name=loose]').has_attr('checked')
    choose(client, csrf, loose_posted='1', loose='1')
    assert link_of(pair)['loose'] is True


def test_the_preview_shows_the_lot_rows_and_cannot_place_rows(client, remote, pair):
    csrf = token(client)
    run_id = to_preview(client, csrf)
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    card = page.select_one('[data-bo-lots]')
    assert card is not None and 'Loose stock' in text(card) and 'Pulled only' in text(card)
    parts = [r for r in card.select('[data-sy-row]') if r.get('data-state') == 'parts']
    assert len(parts) == 1 and 'Add 3 here' in text(parts[0]) and parts[0].select_one('input[name=part][checked]')
    unmatched = [r for r in card.select('[data-sy-row]') if r.get('data-state') == 'unmatched']
    assert len(unmatched) == 2 and all('Cannot place' in text(r) for r in unmatched)
    build = next(r for r in unmatched if 'minibuild' in text(r))
    assert 'Brick Owl minibuilds have no place here' in text(build)
    assert [o['value'] for o in build.select('select option')] == ['skip', 'typed'] and build.select_one('option[selected]')['value'] == 'skip'
    figure = next(r for r in unmatched if 'minifigure' in text(r))
    assert figure.select_one('input[name^="lottyped:"]') is not None


def test_a_run_adds_the_lot_and_the_result_says_so(client, remote, pair):
    csrf = token(client)
    run_id = to_preview(client, csrf)
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    data = form_of(page, '/run')
    data['csrf_token'] = csrf
    response = client.post(f'{BASE}/run/{run_id}/run', data=data)
    assert response.status_code == 302
    with db_of(pair) as db:
        run_job.drain(db)
        quantity = db.execute("SELECT sum(s.quantity) FROM main.stock s JOIN main.lot l ON l.id=s.lot_id WHERE l.name='Brick Owl collection'").fetchone()[0]
        assert quantity == 3
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    assert '3 loose pieces added from 1 Brick Owl lot, in the lot "Brick Owl collection".' in text(result.select_one('[data-bo-lots-result]'))


def test_the_switch_off_shows_no_loose_card(client, remote, pair):
    csrf = token(client)
    run_id = to_preview(client, csrf, loose_posted='1')
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    assert page.select_one('[data-bo-lots]') is None
    assert 'catalog/color_list' not in [p for p, _ in remote.calls]


def test_what_syncs_names_the_loose_stock_as_pulled_only(client, remote, pair):
    csrf = token(client)
    choose(client, csrf)
    words = text(soup(client.get(BASE)))
    assert 'Loose parts, minifigures and minibuilds' in words and 'Into one lot, "Brick Owl collection"' in words


def test_what_syncs_says_pulled_only_for_to_brick_owl_and_both_ways(client, remote, pair):
    csrf = token(client)
    rows = {}
    for direction in ('into', 'to', 'both'):
        choose(client, csrf, owned_dir=direction)
        table = soup(client.get(BASE)).select('table tr')
        rows[direction] = [c.get_text(' ', strip=True) for tr in table for c in [tr] if 'Loose parts' in tr.get_text()]
    assert 'Into Brick Work' in rows['into'][0]
    assert 'Pulled only' in rows['to'][0] and 'Pulled only' in rows['both'][0]


@pytest.mark.parametrize('extra, line', [([('7', '3001-55', 2)], '1 wishlist lot of parts and minifigures is not pulled yet.'),
                                         ([('7', '3001-55', 2), ('8', '3002-55', 1)], '2 wishlist lots of parts and minifigures are not pulled yet.')])
def test_wishlist_lots_show_one_info_line_and_no_rows(client, remote, pair, extra, line):
    remote.wishlist_extra = [part_lot(i, b, q) for i, b, q in extra]
    run_id = to_preview(client, token(client))
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    card = page.select_one('[data-bo-lots]')
    info = card.select_one('[data-bo-wishlist-lots]')
    assert info is not None and text(info) == line
    assert len([r for r in card.select('[data-sy-row]')]) == 3      # the collection's rows only: no row for a wishlist lot
    assert 'wishlist' not in ' '.join(text(r) for r in card.select('[data-sy-row]')).lower()


def test_no_info_line_without_wishlist_lots(client, remote, pair):
    run_id = to_preview(client, token(client))
    assert soup(client.get(f'{BASE}/run/{run_id}/preview')).select_one('[data-bo-wishlist-lots]') is None


def test_the_pick_page_lede_names_what_comes_in_and_what_goes_back(client, remote, pair):
    run_id = start(client, token(client))
    page = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    assert text(page.select_one('[data-bo-lede]')) == ('Sets come in from your Brick Owl collection and wishlists; '
                                                       'parts and minifigures from your collection. Only sets go back to Brick Owl.')
    assert 'only sets have been read so far' not in text(page)


def test_an_unreadable_lot_is_a_skip_only_row_and_a_stopped_lookup_says_so(client, remote, pair):
    bad = part_lot('9', '3001-55', 1)
    bad['qty'] = 'many'
    remote.extra.append(bad)
    csrf = token(client)
    run_id = to_preview(client, csrf)
    card = soup(client.get(f'{BASE}/run/{run_id}/preview')).select_one('[data-bo-lots]')
    row = next(r for r in card.select('[data-sy-row]') if 'Lot 9' in text(r))
    assert 'Brick Work cannot place this lot' in text(row) and row.select_one('select') is None
    assert card.select_one('[data-bo-lots-stopped]') is None
    with db_of(pair) as db:
        plan_id = sync_run_plan(db, run_id)
        value = sync.load_plan(db, plan_id, 'parts')
        value['stopped'] = True
        sync._store_plan(db, value)
    note = soup(client.get(f'{BASE}/run/{run_id}/preview')).select_one('[data-bo-lots-stopped]')
    assert note is not None and text(note) == 'Not every minifigure could be looked up this time. The rest are looked up on a later run.'


def sync_run_plan(db, run_id):
    from brickwork.core.sync import run as sync_run
    return sync_run.load(db, run_id)[0]['parts']


def test_a_refused_lot_placement_names_the_brick_owl_lot_id(client, remote, pair):
    csrf = token(client)
    run_id = to_preview(client, csrf)
    data = form_of(soup(client.get(f'{BASE}/run/{run_id}/preview')), '/run')
    data.update(csrf_token=csrf, **{'lotpick:figure:771': 'typed', 'lottyped:figure:771': 'no-such-9'})
    response = client.post(f'{BASE}/run/{run_id}/run', data=data, follow_redirects=True)
    assert 'Lot 5 not placed' in text(soup(response))


def test_a_budget_stop_at_the_colour_list_gives_a_preview_note_and_the_run_still_starts(client, remote, pair, monkeypatch):
    def stopped(self):
        raise base.WaitingForBudget(retry_at='2026-12-02T00:00:00')
    monkeypatch.setattr(brickowl.BrickOwl, 'color_list', stopped)
    run_id = to_preview(client, token(client))
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    note = page.select_one('[data-bo-colours-note]')
    assert note is not None and text(note).startswith("Brick Owl's colour list was not read: Brick Owl is paused: the daily budget is used up")
    assert text(note).endswith('. Parts that need a colour wait for a later run.')
    assert 'the colour list could not be read' in text(page.select_one('[data-bo-lots]'))


def test_a_lot_with_no_number_is_called_brick_owl_lot_and_its_pick_counts_as_a_change(client, remote, pair):
    bad = part_lot('', '3001-55', 1)
    remote.extra.append(bad)
    card = soup(client.get(f'{BASE}/run/{to_preview(client, token(client))}/preview')).select_one('[data-bo-lots]')
    row = next(r for r in card.select('[data-sy-row]') if 'Brick Owl lot' in text(r))
    assert 'without a number' not in text(card)
    assert all(sel.has_attr('data-sy-place') for sel in card.select('select[name^=lotpick]'))


def test_the_choosable_count_leaves_out_rows_that_only_differ(client, remote, pair):
    remote.extra = [part_lot('2', '3001-55', 3)]
    csrf = token(client)
    before = soup(client.get(f'{BASE}/run/{to_preview(client, csrf)}/preview')).select_one('[data-sy-of]')['data-sy-of']
    remote.extra = [part_lot('2', '3001-55', 3), part_lot('3', '3001-56', 1)]
    with db_of(pair) as db:
        from tests.app4 import Coll
        c = Coll(db)
        c.add_stock('part', c.item('parts', '3001'), colour=c.colour('15'), quantity=4)      # here 4, there 1: differs, not tickable
    page = soup(client.get(f'{BASE}/run/{to_preview(client, csrf)}/preview'))
    rows = page.select_one('[data-bo-lots]').select('[data-state=parts]')
    assert len(rows) == 2 and sum(1 for r in rows if r.select_one('input[name=part]:not([disabled])')) == 1
    assert page.select_one('[data-sy-of]')['data-sy-of'] == before      # the differing row adds nothing to it


# Review round 3 -------------------------------------------------------------------------------------------------

def run_it(client, pair, csrf):
    run_id = to_preview(client, csrf)
    data = form_of(soup(client.get(f'{BASE}/run/{run_id}/preview')), '/run')
    data['csrf_token'] = csrf
    assert client.post(f'{BASE}/run/{run_id}/run', data=data).status_code == 302
    with db_of(pair) as db:
        run_job.drain(db)
    return run_id


def lots_stock(pair):
    with db_of(pair) as db:
        return db.execute("SELECT coalesce(sum(s.quantity), 0) FROM main.stock s JOIN main.lot l ON l.id=s.lot_id WHERE l.name='Brick Owl collection' AND s.archived_at IS NULL").fetchone()[0]


def test_a_lots_only_run_is_undone_through_the_page_and_shows_in_the_log(client, remote, pair):
    csrf = token(client)
    remote.lots['owned'] = []
    remote.lots['wanted'] = []
    run_id = run_it(client, pair, csrf)
    assert lots_stock(pair) == 3
    with db_of(pair) as db:
        events = db.execute("SELECT field FROM event WHERE entity_kind='sync' AND field IN ('receipt', 'brickowl_lots_receipt')").fetchall()
    assert [e['field'] for e in events] == ['brickowl_lots_receipt']
    page = text(soup(client.get(BASE)))
    assert '3 loose pieces added from 1 Brick Owl lot' in page
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    event = result.select_one('form[action$="/undo"] input[name=event]')['value']
    response = client.post(f'{BASE}/undo', data={'csrf_token': csrf, 'event': event})
    assert response.status_code == 302
    assert lots_stock(pair) == 0
    assert 'Pull ' in text(soup(client.get(BASE))) and 'Undone' in text(soup(client.get(BASE)))


def test_a_mixed_run_shows_the_lots_in_the_log_and_one_undo_takes_back_both(client, remote, pair):
    csrf = token(client)
    run_id = run_it(client, pair, csrf)
    assert lots_stock(pair) == 3
    assert '3 loose pieces added from 1 Brick Owl lot' in text(soup(client.get(BASE)))
    event = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('form[action$="/undo"] input[name=event]')['value']
    assert client.post(f'{BASE}/undo', data={'csrf_token': csrf, 'event': event}).status_code == 302
    assert lots_stock(pair) == 0


def test_a_run_that_only_links_a_lot_says_so_on_the_result_page(client, remote, pair):
    csrf = token(client)
    remote.lots['owned'] = []
    remote.lots['wanted'] = []
    remote.extra = [part_lot('2', 'syn-p2-56', 4, design='unknown-design')]
    with db_of(pair) as db:
        from tests.app4 import Coll
        c = Coll(db)
        fig = c.local('part', 'Syn page part', born_key='syn-p2')
        c.add_stock('part', fig, colour=c.colour('15'), quantity=4)
    run_id = to_preview(client, csrf)
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    data = form_of(page, '/run')
    key = next(k for k in data if k.startswith('lotpick:'))
    data.update({'csrf_token': csrf, key: 'typed', key.replace('lotpick:', 'lottyped:'): 'syn-p2'})
    assert client.post(f'{BASE}/run/{run_id}/run', data=data).status_code == 302
    with db_of(pair) as db:
        run_job.drain(db)
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    assert '1 lot placed as you chose.' in text(result.select_one('[data-bo-lots-result]'))
    assert 'Nothing changed here' not in text(result)
