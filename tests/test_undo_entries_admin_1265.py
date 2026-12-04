"""#1265: an undo entry in core that passes no token identity (collection.undo, planning.undo, manual_prices.undo, the plain undo_event)
cannot undo an admin-only change from an API request, whatever route would reach it; from the web or the CLI it still can, and the API's
own undo route keeps checking the token's scope. Invented data."""
import pytest

from brickwork.core import collection, errors, manual_prices, planning, undo
from brickwork.core.sources.base import audit_origin
from tests.api2 import call, stored_token, v2, write  # noqa: F401 (fixtures)
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)

ENTRIES = [collection.undo, planning.undo, manual_prices.undo, lambda db, event: undo.undo_event(db, event)]


def settings_change(v2):
    changed = write(v2, '/settings', 'patch', {'retail_country': 'US'})
    assert changed.status_code == 200
    return changed.json['event_id']


@pytest.mark.parametrize('entry', ENTRIES, ids=['collection', 'planning', 'manual_prices', 'undo_event'])
def test_an_api_request_cannot_undo_an_admin_change_through_an_entry_without_identity(v2, coll, entry):
    event = settings_change(v2)
    with audit_origin('api', actor='writer'), pytest.raises(errors.Forbidden):
        entry(coll.db, event)
    assert not undo.is_undone(coll.db, event)
    assert call(v2, '/settings').json['data']['retail_country'] == 'US'


def test_an_undo_passed_via_api_without_identity_is_refused_too(v2, coll):
    event = settings_change(v2)
    with pytest.raises(errors.Forbidden):
        undo.undo_event(coll.db, event, via='api', actor='writer')          # the argument names the API even without an API context
    assert not undo.is_undone(coll.db, event)


@pytest.mark.parametrize('via', ['app', 'cli'])
def test_the_web_and_the_cli_still_undo_an_admin_change(v2, coll, via):
    event = settings_change(v2)
    with audit_origin(via):
        planning.undo(coll.db, event)
    assert undo.is_undone(coll.db, event)
    assert call(v2, '/settings').json['data']['retail_country'] == 'DE'


def test_an_api_request_still_undoes_a_change_that_is_not_admin_only(coll, world):
    event = collection.save(coll.db, 'copy', [world.copy_a], dict(note='api note'))
    with audit_origin('api', actor='writer'):
        collection.undo(coll.db, event)
    assert undo.is_undone(coll.db, event)


def test_the_api_undo_route_keeps_checking_the_tokens_scope(v2, pair):
    event = settings_change(v2)
    writer = stored_token(pair, ['read', 'write'], 'writer')
    assert write(v2, f'/events/{event}/undo', token=writer).status_code == 403
    assert write(v2, f'/events/{event}/undo').status_code == 200                          # the admin bootstrap token may
