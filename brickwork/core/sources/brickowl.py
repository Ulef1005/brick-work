"""Brick Owl API v1 client (#522)."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import os
import re
from urllib.parse import urlencode
from urllib.request import Request

from . import base
from .base import KeyRejected, Source, SourceError

BASE = 'https://api.brickowl.com/v1'
_ENDPOINTS = {
    'GET': re.compile(
        r'(?:user/details|collection/lots|wishlist/(?:lists|lots)|order/(?:list|view|items)|catalog/(?:id_lookup|color_list))'
    ),
    'POST': re.compile(
        r'(?:collection/(?:create_lot|update|delete_lot)|wishlist/(?:create_lot|update|delete_lot)|bulk/batch)'
    ),
}
_WRITES = re.compile(r'(?:collection|wishlist)/(?:create_lot|update|delete_lot)')   # not charged against the daily read budget
_ID_TYPES = ('item_no', 'design_id', 'bl_item_no', 'set_number')
_TEXT_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,64}')
_BOID_START = re.compile(r'[A-Za-z0-9]')
_INT_PATTERN = re.compile(r'[0-9]+')
_KEY_REFUSED = re.compile(r'access\s+denied|invalid\s+(?:api\s+)?key|(?:api\s+)?key\s+(?:is\s+)?invalid', re.IGNORECASE)


def _validate_id(value, pattern, message):
    if value is None or isinstance(value, bool) or not pattern.fullmatch(str(value)):
        raise ValueError(message)
    return str(value)


def _validate_positive_int(value, message):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(message)
    return value


def _validate_positive_decimal(value, message):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(message)
    try:
        price = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message)
    if not price.is_finite() or price <= 0 or -price.as_tuple().exponent > 3:
        raise ValueError(message)
    return format(price, 'f')


def _error_text(reply):
    if not isinstance(reply, dict) or not reply.get('error'):
        return ''
    error = reply['error']
    if isinstance(error, dict):
        return ' '.join(str(v) for v in error.values() if isinstance(v, (str, int)) and not isinstance(v, bool))
    return str(error)


def _succeeded(reply):
    if isinstance(reply, dict) and reply.get('status') not in (None, 'Success'):
        raise SourceError('Brick Owl refused the change')      # an explicit status other than Success
    if not isinstance(reply, dict) or reply.get('status') != 'Success':
        raise SourceError('Brick Owl did not confirm the change')      # no status at all: whether it happened is not known
    return reply


def _created_lot(reply):
    _succeeded(reply)
    lot_id = reply.get('lot_id') if isinstance(reply, dict) else None
    if lot_id is None or isinstance(lot_id, bool) or not isinstance(lot_id, (str, int)) or not str(lot_id).strip():
        raise SourceError('Brick Owl did not return a lot')
    return str(lot_id).strip()


def _colour_entries(reply):
    if not isinstance(reply, dict):
        raise base.InvalidReply('Brick Owl returned an invalid colour list')
    return {str(key): entry for key, entry in reply.items() if isinstance(entry, dict)}


def _batch_id_lookup(numbers):
    """Build a normalizer for a bulk id_lookup reply, mapped by position to `numbers`."""
    def normalize(reply):
        if not isinstance(reply, list) or len(reply) != len(numbers):
            raise base.InvalidReply('Brick Owl returned an invalid batch reply')
        found, throttled = {}, []
        for position, (entry, number) in enumerate(zip(reply, numbers), 1):
            if not isinstance(entry, dict):
                raise base.InvalidReply('Brick Owl returned an invalid batch reply')
            code = entry.get('code')
            if isinstance(code, bool) or not isinstance(code, int):
                raise base.InvalidReply('Brick Owl returned an invalid batch reply')
            if 'req_num' in entry:
                req_num = entry['req_num']
                if isinstance(req_num, bool) or req_num != position:
                    raise base.InvalidReply('Brick Owl returned an invalid batch reply')
            if code == 429:
                throttled.append(number)
                continue
            if code != 200:      # only this number goes unanswered, whatever its body; the next run asks it again
                continue
            body = entry.get('body')
            boids = body.get('boids') if isinstance(body, dict) else None
            if not isinstance(boids, list):
                raise base.InvalidReply('Brick Owl returned an invalid batch reply')
            if any(isinstance(b, bool) or not isinstance(b, (str, int)) or not _TEXT_PATTERN.fullmatch(str(b)) or not _BOID_START.match(str(b)) for b in boids):
                boids = []      # an id that is not one: answered, but nothing to store (never 'None' or a repr)
            found[number] = [str(boid) for boid in boids]
        return found, throttled
    return normalize


def _unix_timestamp(since):
    if isinstance(since, bool):
        raise ValueError('invalid since timestamp')
    if isinstance(since, (int, float)):
        if not math.isfinite(since) or since < 0:
            raise ValueError('invalid since timestamp')
        return int(since)
    if isinstance(since, datetime):
        moment = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
        return int(moment.timestamp())
    if isinstance(since, str):
        if _INT_PATTERN.fullmatch(since):
            return int(since)
        try:
            return int(base.parse(since).timestamp())
        except ValueError:
            pass
    raise ValueError('invalid since timestamp')


class BrickOwl(Source):
    """Brick Owl API v1 client."""

    label = 'Brick Owl'
    source = 'brickowl'
    daily_budget = 2000
    minimum_spacing = 0.2
    credentials = ('BW_BRICKOWL_API_KEY',)

    def __init__(self, db, **kwargs):
        super().__init__(db, **kwargs)
        value = os.environ.get('BW_BRICKOWL_DAILY_BUDGET', str(self.daily_budget))
        if not _INT_PATTERN.fullmatch(value) or int(value) <= 0:
            raise SourceError('BW_BRICKOWL_DAILY_BUDGET must be a positive integer')
        self.daily_budget = min(self.daily_budget, int(value))

    def key_refused(self, reply):
        """True only when an error reply reports access denied or invalid key."""
        text = _error_text(reply)
        return bool(text and re.search(r'access\s+denied|invalid.*key|key.*invalid', text, re.IGNORECASE))

    def call(self, path, params=None, *, method='GET', normalize=None, job_id=None, charged=None):
        """Send one GET or POST request to an allow-listed Brick Owl endpoint."""
        allowed = _ENDPOINTS.get(method)
        if not allowed or not isinstance(path, str) or not allowed.fullmatch(path):
            raise ValueError('unsupported Brick Owl endpoint')
        if charged is None:
            charged = 0 if method == 'POST' and _WRITES.fullmatch(path) else 1
        self.ready()
        api_key = self.credential_values()[0]
        clean = {k: v for k, v in (params or {}).items() if v is not None and k != 'key'}
        record_key = f'{path}?{urlencode(sorted(clean.items()))}' if clean else path
        payload = urlencode({'key': api_key, **clean})
        if method == 'POST':
            request = Request(
                f'{BASE}/{path}',
                data=payload.encode(),
                method='POST',
                headers={'User-Agent': base.USER_AGENT, 'Content-Type': 'application/x-www-form-urlencoded'},
            )
        else:
            request = Request(f'{BASE}/{path}?{payload}', headers={'User-Agent': base.USER_AGENT})

        def consume(reply):
            text = _error_text(reply)
            if text:
                if re.search(r'quota\s+exceeded|rate\s+limit|too\s+many\s+requests', text, re.IGNORECASE):
                    raise base.RemoteBudgetExceeded()
                if _KEY_REFUSED.search(text):
                    raise KeyRejected('Brick Owl API unsuccessful')
                raise SourceError('Brick Owl API unsuccessful')
            return normalize(reply) if normalize else reply

        return self.request(path, record_key, request, consume, charged=charged, job_id=job_id)

    def check_key(self):
        """Verify the Brick Owl API key with a user/details call."""
        return self.call('user/details')

    def collection_lots(self):
        """Fetch the account collection lots."""
        return self.call('collection/lots')

    def color_list(self):
        """Fetch Brick Owl's colours (#522 slice 7a): `{Brick Owl colour id: entry}` where an entry carries `bl_ids`, the BrickLink colour ids."""
        return self.call('catalog/color_list', normalize=_colour_entries)

    def wishlist_lists(self):
        """Fetch the account wishlists."""
        return self.call('wishlist/lists')

    def wishlist_lots(self, wishlist_id):
        """Fetch lots for one wishlist."""
        wid = _validate_id(wishlist_id, _TEXT_PATTERN, 'invalid wishlist id')
        return self.call('wishlist/lots', {'wishlist_id': wid})

    def orders(self, list_type='customer', *, limit=500, offset=0, since=None):
        """Fetch customer or store orders."""
        if list_type not in ('customer', 'store'):
            raise ValueError('invalid order list type')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5000:
            raise ValueError('invalid limit')
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError('invalid offset')
        params = {'list_type': list_type, 'limit': limit, 'offset': offset}
        if since is not None:
            params['update_time'] = _unix_timestamp(since)
        return self.call('order/list', params)

    def order(self, order_id):
        """Fetch one order by id."""
        oid = _validate_id(order_id, _INT_PATTERN, 'invalid order id')
        return self.call('order/view', {'order_id': oid})

    def order_items(self, order_id):
        """Fetch items for one order."""
        oid = _validate_id(order_id, _INT_PATTERN, 'invalid order id')
        return self.call('order/items', {'order_id': oid})

    def id_lookup(self, id_value, item_type, id_type=None):
        """Look up a Brick Owl catalog id."""
        if id_value is None or isinstance(id_value, bool) or not str(id_value).strip():
            raise ValueError('invalid id')
        if not isinstance(item_type, str) or not re.fullmatch(r'[A-Za-z_]{1,32}', item_type):
            raise ValueError('invalid item type')
        if id_type is not None and id_type not in _ID_TYPES:
            raise ValueError('invalid id type')
        params = {'id': str(id_value).strip(), 'type': item_type}
        if id_type is not None:
            params['id_type'] = id_type
        return self.call('catalog/id_lookup', params)

    def batch_id_lookup(self, numbers, item_type='Set', id_type='set_number'):
        """Look up many catalog ids in one bulk batch; reads are charged per inner lookup.

        Return `(found, throttled)`: `found` maps each answered original input value to its list of boids,
        and `throttled` lists the original input values whose inner reply was 429, in input order.
        """
        if not isinstance(numbers, list) or not numbers or len(numbers) > 50:
            raise ValueError('invalid numbers')
        if any(isinstance(n, bool) or not isinstance(n, (str, int)) or not str(n).strip() for n in numbers):
            raise ValueError('invalid numbers')
        if not isinstance(item_type, str) or not re.fullmatch(r'[A-Za-z_]{1,32}', item_type):
            raise ValueError('invalid item type')
        if id_type is not None and id_type not in _ID_TYPES:
            raise ValueError('invalid id type')
        values = [str(n).strip() for n in numbers]
        if len(set(values)) != len(values):      # each number is charged once: a repeat would be charged twice and answered once
            raise ValueError('invalid numbers')
        params = {'type': item_type} if id_type is None else {'type': item_type, 'id_type': id_type}      # as id_lookup: no id_type key when None
        requests = [
            {'endpoint': 'catalog/id_lookup', 'request_method': 'GET', 'params': [dict(id=n, **params)]}
            for n in values
        ]
        payload = json.dumps({'requests': requests})
        found, throttled_values = self.call('bulk/batch', {'requests': payload}, method='POST',
                                            normalize=_batch_id_lookup(values), charged=len(numbers))
        throttled_set = set(throttled_values)
        return (
            {original: found[stripped] for original, stripped in zip(numbers, values) if stripped in found},
            [original for original, stripped in zip(numbers, values) if stripped in throttled_set],
        )

    def create_collection_lot(self, boid, color_id=None):
        """Create a collection lot and return its lot id."""
        params = {'boid': _validate_id(boid, _TEXT_PATTERN, 'invalid boid')}
        if color_id is not None:
            params['color_id'] = _validate_id(color_id, _INT_PATTERN, 'invalid color id')
        return self.call('collection/create_lot', params, method='POST', normalize=_created_lot)

    def update_collection_lot(self, lot_id, quantity=None):
        """Update quantity of one collection lot."""
        lid = _validate_id(lot_id, _TEXT_PATTERN, 'invalid lot id')
        if quantity is None:
            raise ValueError('nothing to update')
        params = {'lot_id': lid, 'quantity': _validate_positive_int(quantity, 'invalid quantity')}
        return self.call('collection/update', params, method='POST', normalize=_succeeded)

    def delete_collection_lot(self, lot_id):
        """Delete one collection lot."""
        lid = _validate_id(lot_id, _TEXT_PATTERN, 'invalid lot id')
        return self.call('collection/delete_lot', {'lot_id': lid}, method='POST', normalize=_succeeded)

    def create_wishlist_lot(self, wishlist_id, boid):
        """Create a wishlist lot and return its lot id."""
        wid = _validate_id(wishlist_id, _TEXT_PATTERN, 'invalid wishlist id')
        bid = _validate_id(boid, _TEXT_PATTERN, 'invalid boid')
        return self.call('wishlist/create_lot', {'wishlist_id': wid, 'boid': bid}, method='POST', normalize=_created_lot)

    def update_wishlist_lot(self, wishlist_id, lot_id, minimum_quantity=None, maximum_price=None, minimum_condition=None):
        """Update minimum quantity, maximum price or minimum condition of one wishlist lot."""
        wid = _validate_id(wishlist_id, _TEXT_PATTERN, 'invalid wishlist id')
        lid = _validate_id(lot_id, _TEXT_PATTERN, 'invalid lot id')
        if minimum_quantity is None and maximum_price is None and minimum_condition is None:
            raise ValueError('nothing to update')
        params = {'wishlist_id': wid, 'lot_id': lid}
        if minimum_quantity is not None:
            params['minimum_quantity'] = _validate_positive_int(minimum_quantity, 'invalid quantity')
        if maximum_price is not None:
            params['maximum_price'] = _validate_positive_decimal(maximum_price, 'invalid price')
        if minimum_condition is not None:
            params['minimum_condition'] = _validate_id(minimum_condition, _TEXT_PATTERN, 'invalid condition')
        return self.call('wishlist/update', params, method='POST', normalize=_succeeded)

    def delete_wishlist_lot(self, wishlist_id, lot_id):
        """Delete one wishlist lot."""
        wid = _validate_id(wishlist_id, _TEXT_PATTERN, 'invalid wishlist id')
        lid = _validate_id(lot_id, _TEXT_PATTERN, 'invalid lot id')
        return self.call('wishlist/delete_lot', {'wishlist_id': wid, 'lot_id': lid}, method='POST', normalize=_succeeded)
