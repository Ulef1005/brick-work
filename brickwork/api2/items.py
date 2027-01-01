"""Item addressing (M.11a, decisions 2 to 5 of issue #113): `/items/{id}`, the three by-number paths and `/lookup`.

All answer `200` with the same item body (design 7), so a client needs one round trip; `/items/{id}` alone adds `facts` (#2113,
`fact_bodies`) and `researched` (#2115, `researched_bodies`). A number that names several items is
`409 ambiguous` with the candidates, one that names none is `404`, a merged id is `307` to the survivor on GET and `409 merged` on a
write (`for_write`, used by the write pieces)."""
from contextlib import contextmanager
import re

from flask import jsonify, request

from ..core import errors, set_facts, trivia_file
from ..core.secrets import secret_values
from ..store4 import lookup
from . import database, route, serializers

@contextmanager
def snapshot(db):
    """One read snapshot for resolving an item and serialising it: a merge that commits in between must not mix two states in one answer.
    In WAL the first read after BEGIN pins the snapshot; the connection is read-only here, so the transaction is rolled back."""
    if db.in_transaction:
        yield
        return
    db.execute('BEGIN')
    try:
        yield
    finally:
        db.rollback()


DEFAULT_PROVIDER = 'bricklink'                            # decision 3: what every current client, order e-mail and the House API speak


def known_kind(kind):
    # The single place for the kind check and its message: use this, do not write another copy.
    if kind is not None and kind not in lookup.KINDS:
        raise errors.ValidationFailed('kind is one of ' + ', '.join(lookup.KINDS))


def item_id(text):
    """The integer of a path segment; an id that is not one names no item."""
    # Canonical only (no sign, no leading zero): a Location built from the id must differ from the URL it answers.
    if not re.fullmatch(r'[1-9][0-9]{0,17}', str(text)):
        raise errors.NotFound('No such item')
    return int(text)


def moved(old, live, segments=('items', 'minifigures')):
    """The `307` of a merged id: where the survivor is, with the rest of the path and the query kept."""
    # The single place that builds the 307 of a merged id (`segments` name the path segments that carry it): use it, do not write another copy.
    location = re.sub(rf'(/(?:{"|".join(map(re.escape, segments))})/){old}(?=[/?]|$)', rf'\g<1>{live}', request.full_path.rstrip('?'), count=1)
    return errors.Moved(f'Item {old} was merged into item {live}', location=location, survivor=live)


def live(db, text, segments=('items', 'minifigures')):
    """The id of the live item a path names, or `Moved` / `NotFound`. For reads."""
    old = item_id(text)
    found = lookup.live_id(db, old)
    if found is None:
        raise errors.NotFound('No such item')
    if found[1]:
        raise moved(old, found[0], segments)
    return old


def for_write(db, text):
    """The id of a live item a write names: a merged id is `409 merged` naming the survivor (decision 5), an unknown one `404`."""
    old = item_id(text)
    found = lookup.live_id(db, old)
    if found is None:
        raise errors.NotFound('No such item')
    if found[1]:
        raise errors.Merged(f'Item {old} was merged into item {found[0]}; write to the survivor', survivor=found[0])
    return old


def _arguments(allowed):
    unknown = set(request.args) - set(allowed)
    if unknown:
        raise errors.UnknownFilter('Unknown filter: ' + ', '.join(sorted(unknown)))
    return request.args


def colour_id(db, provider, color):
    # The single place that turns the store's colour ValueError into a 422: use this, do not write another copy.
    try:
        return lookup.brickwork_color(db, provider, color)
    except ValueError as error:
        raise errors.ValidationFailed(str(error)) from None


def found_items(db, provider, kind, key, colour, *, custom=True):
    # The single place that turns the store's find_items ValueError into a 422: use this, do not write another copy.
    try:
        return lookup.find_items(db, provider, kind, key, colour, custom=custom)
    except ValueError as error:
        raise errors.ValidationFailed(str(error)) from None


def resolve(db, provider, kind, key, color):
    """The item body for a provider number (and colour, in the provider's space), or 404, 409 ambiguous, 422."""
    if provider not in lookup.PROVIDERS:
        raise errors.ValidationFailed('provider is bricklink or rebrickable for an item number (a Brick Work colour id goes on /items/{id} paths)')
    known_kind(kind)
    if not key or len(key) > 64:
        raise errors.ValidationFailed('Enter an item number of 1 to 64 characters')
    color_id = None
    if color not in (None, ''):
        color_id = colour_id(db, provider, color)
    ids = found_items(db, provider, kind, key, color_id)
    if not ids:
        raise errors.NotFound(f'No {kind} {key} at {provider}')
    if len(ids) > 1:
        raise errors.Ambiguous(f'{provider} {kind} {key} names {len(ids)} items; address one by id',
                               candidates=[serializers.item(db, i) for i in ids])
    body = serializers.item(db, ids[0])
    if color_id is not None:
        body['color'] = serializers.color(db, color_id)   # the resolved Brick Work colour: a client maps provider colours through it
    return jsonify(data=body)


def pinned_resolve(provider, kind, key, color):
    db = database()
    with snapshot(db):
        return resolve(db, provider, kind, key, color)


def numbered(kind, *extra):
    args = _arguments(('provider', 'color', *extra))
    return args.get('provider', DEFAULT_PROVIDER), kind


def fact_bodies(db, item_id):
    """The `facts` of an item as the contract's `SetFact` entries; None (no catalogue table) stays None."""
    facts = set_facts.facts_of(db, item_id)
    if not facts:
        return facts
    secrets = secret_values()
    examples = serializers.items(db, [f['example_item_id'] for f in facts if f['example_item_id'] is not None], secrets)
    colours = serializers.colors(db, [f['example_color_id'] for f in facts if f['example_color_id'] is not None], secrets)
    return [{'kind': f['kind'], 'count': f['count'], 'item': examples.get(f['example_item_id']), 'color': colours.get(f['example_color_id']),
             'year': f['year'], 'theme': serializers.clean(f['theme'], secrets), 'source': f['source']} for f in facts]


def researched_bodies(db, item_id):
    """The `researched` facts of an item, all of them, as `{text, source, date}`; None (no file that can be read) stays None."""
    facts = trivia_file.facts_for(db, item_id)
    if not facts:
        return facts
    secrets = secret_values()
    return [{key: serializers.clean(f[key], secrets) for key in ('text', 'source', 'date')} for f in facts]


@route('/items/<id>')
def get_items_by_id(id):
    db = database()
    with snapshot(db):
        found = live(db, id)
        return jsonify(data={**serializers.item(db, found), 'facts': fact_bodies(db, found), 'researched': researched_bodies(db, found)})


@route('/sets/by-number/<no>')
def get_sets_by_number_by_no(no):
    provider, kind = numbered('set')
    return pinned_resolve(provider, kind, no, request.args.get('color'))


@route('/parts/by-number/<no>')
def get_parts_by_number_by_no(no):
    provider, kind = numbered('part')
    return pinned_resolve(provider, kind, no, request.args.get('color'))


@route('/minifigures/by-number/<no>')
def get_minifigures_by_number_by_no(no):
    provider, kind = numbered('minifigure')
    return pinned_resolve(provider, kind, no, request.args.get('color'))


@route('/lookup')
def get_lookup():
    args = _arguments(('provider', 'kind', 'key', 'color'))
    if not args.get('kind') or not args.get('key'):
        raise errors.ValidationFailed('kind and key are required')
    return pinned_resolve(args.get('provider', DEFAULT_PROVIDER), args['kind'], args['key'], args.get('color'))
