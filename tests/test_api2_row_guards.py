"""Pins for the row guards (P115): an id of 65 characters names nothing (404, each path's own message) on the read and write paths, and the guard's
order on one row (404, then the stale If-Match 412, then 409 archived). Invented data."""
import pytest

from tests.api2 import call, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

LONG = 'x' * 65

READS = [('/copies/{}', 'No such copy'), ('/copies/{}/parts', 'No such copy'), ('/stock/{}', 'No such stock line'), ('/stock/{}/parts', 'No such stock line'),
         ('/storages/{}', 'No such storage'), ('/lots/{}', 'No such lot'), ('/wishes/{}', 'No such wish'), ('/identifications/{}', 'No such identification'),
         ('/lots/{}/candidate-sets', 'No such lot'), ('/identifications/{}/thumb', 'No such identification'), ('/lots/{}/pull-list/1', 'No such lot'), ('/lots/{}/stock/s/stickers', 'No such part in this lot'),
         ('/lots/l/stock/{}/stickers', 'No such part in this lot')]

WRITES = [('patch', '/copies/{}', {'note': 'x'}, 'No such copy'), ('delete', '/copies/{}', None, 'No such copy'),
          ('post', '/copies/{}/restore', None, 'No such copy'), ('put', '/copies/{}/flags', {'flags': []}, 'No such copy'),
          ('patch', '/stock/{}', {'note': 'x'}, 'No such stock line'), ('delete', '/stock/{}', None, 'No such stock line'),
          ('post', '/stock/{}/restore', None, 'No such stock line'), ('put', '/stock/{}/flags', {'flags': []}, 'No such stock line'),
          ('patch', '/wishes/{}', {'note': 'x'}, 'No such wish'), ('delete', '/wishes/{}', None, 'No such wish'),
          ('post', '/wishes/{}/restore', None, 'No such wish'), ('put', '/wishes/{}/flags', {'flags': []}, 'No such wish'),
          ('patch', '/wishlists/{}', {'name': 'x'}, 'No such wishlist'), ('delete', '/wishlists/{}', None, 'No such wishlist'),
          ('post', '/wishlists/{}/restore', None, 'No such wishlist'),
          ('patch', '/storages/{}', {'name': 'x'}, 'No such storage'), ('delete', '/storages/{}', None, 'No such storage'),
          ('post', '/storages/{}/restore', None, 'No such storage'),
          ('patch', '/lots/{}', {'name': 'x'}, 'No such lot'), ('delete', '/lots/{}', None, 'No such lot'), ('post', '/lots/{}/restore', None, 'No such lot'),
          ('patch', '/places/{}', {'name': 'x'}, 'No such purchase place'), ('delete', '/places/{}', None, 'No such purchase place'),
          ('post', '/places/{}/restore', None, 'No such purchase place')]


@pytest.mark.parametrize('path, message', READS)
def test_a_65_character_id_is_404_on_every_read_with_its_own_message(v2, world, path, message):
    answer = call(v2, path.format(LONG))
    assert (answer.status_code, answer.json['detail']) == (404, message)


@pytest.mark.parametrize('method, path, body, message', WRITES)
def test_a_65_character_id_is_404_on_every_write_with_its_own_message(v2, world, method, path, body, message):
    answer = write(v2, path.format(LONG), method, body)
    assert (answer.status_code, answer.json['detail']) == (404, message)


def test_the_guard_checks_the_row_then_the_etag_then_the_archive(v2, world):
    stale = {'If-Match': '"stale"'}
    assert write(v2, '/copies/absent', 'patch', {'note': 'x'}, headers=stale).status_code == 404
    assert write(v2, f'/copies/{world.copy_b}', 'delete').status_code == 200
    etag = call(v2, f'/copies/{world.copy_b}').headers['ETag']
    assert write(v2, f'/copies/{world.copy_b}', 'patch', {'note': 'x'}, headers=stale).status_code == 412
    assert write(v2, f'/copies/{world.copy_b}', 'patch', {'note': 'x'}, headers={'If-Match': etag}).status_code == 409
