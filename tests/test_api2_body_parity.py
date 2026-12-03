"""The body a write answers is the body the matching list holds for that row, key for key: stock parts, wishlists, flags and purchase places. Invented data."""
from tests.api2 import call, row, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401


def listed(v2, path, identifier):
    return next(r for r in call(v2, path).json['data'] if r['id'] == identifier)


def test_the_stock_parts_a_write_answers_are_the_parts_the_list_holds(v2, world, pair):
    line = row(pair, 'SELECT * FROM main.stock_part WHERE stock_id=? AND is_spare=0 AND retired_at IS NULL ORDER BY id LIMIT 1', (world.stock_figure,))
    entry = {'item': {'id': line['item_id']}, 'color': line['color_id'], 'spare': 0, 'missing': 1, 'checked': True}
    answered = write(v2, f'/stock/{world.stock_figure}/parts', 'patch', {'parts': [entry]})
    assert answered.status_code == 200
    assert answered.json['data']['parts'] == call(v2, f'/stock/{world.stock_figure}/parts?limit=200').json['data']
    assert any(p['checked'] is True for p in answered.json['data']['parts'])


def test_the_wishlist_a_write_answers_is_the_wishlist_the_list_holds(v2, world):
    made = write(v2, '/wishlists', body={'name': 'Holiday', 'note': 'Winter'})
    target = made.json['data']['id']
    assert made.json['data'] == listed(v2, '/wishlists', target)
    renamed = write(v2, f'/wishlists/{target}', 'patch', {'name': 'Gifts'})
    assert renamed.json['data'] == listed(v2, '/wishlists', target)
    moved = write(v2, f'/wishlists/{target}/transfer', body={'ids': [world.wish_part]})
    assert moved.status_code == 200
    again = write(v2, f'/wishlists/{target}', 'patch', {'note': 'Spring'})
    assert again.json['data'] == listed(v2, '/wishlists', target) and again.json['data']['count'] == 1


def test_the_flag_a_write_answers_is_the_flag_the_list_holds(v2, world):
    for kind in ('owner', 'status', 'tag'):
        made = write(v2, '/flags', body={'name': f'New {kind}', 'kind': kind})
        assert made.json['data'] == listed(v2, '/flags', made.json['data']['id'])
    renamed = write(v2, f'/flags/{world.tag}', 'patch', {'name': 'kept'})
    assert renamed.json['data'] == listed(v2, '/flags', world.tag)
    assert renamed.json['data']['count'] == 1 and isinstance(renamed.json['data']['shown_on_grid'], bool)


def test_the_place_a_write_answers_is_the_place_the_list_holds(v2, world):
    made = write(v2, '/places', body={'name': 'Fair'})
    assert made.json['data'] == listed(v2, '/places', made.json['data']['id'])
    renamed = write(v2, f'/places/{world.shop}', 'patch', {'name': 'Renamed shop'})
    assert renamed.json['data'] == listed(v2, '/places', world.shop)
    assert renamed.json['data']['count'] and renamed.json['data']['totals']
