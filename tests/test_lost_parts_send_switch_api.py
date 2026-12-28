"""The Lost Parts send is off by default and the API switches it on (#1961); MCP writes go through this API."""
from contextlib import closing

from brickwork.core.connect import connect
from brickwork.core.sync import lost_parts_send
from tests.api2 import call, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401


def test_patch_settings_switches_the_send_on_and_off(v2, world, pair):  # noqa: F811
    assert call(v2, '/settings').get_json()['data']['rebrickable_lost_parts_send'] is False
    assert write(v2, '/settings', 'patch', {'rebrickable_lost_parts_send': True}).status_code == 200
    assert call(v2, '/settings').get_json()['data']['rebrickable_lost_parts_send'] is True
    with closing(connect(pair)) as db:
        assert lost_parts_send.enabled(db) is True
    assert write(v2, '/settings', 'patch', {'rebrickable_lost_parts_send': False}).status_code == 200
    assert call(v2, '/settings').get_json()['data']['rebrickable_lost_parts_send'] is False
