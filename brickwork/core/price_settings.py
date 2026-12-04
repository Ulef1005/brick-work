"""Price preferences in the `setting` table of the 4.0 store (M.8g); no Flask dependency."""
from decimal import Context, Decimal, InvalidOperation
import logging
import os
import re

from .errors import ValidationFailed, UnsupportedSetting, Conflict

DEFAULTS = dict(bricklink_region='eu', bricklink_currency='EUR', incomplete_discount_pct=30,
                repair_shipping='3.00', repair_fees='0.50', repair_min_order='0',
                repair_use_loose_stock=False, changed_at=None)
REGIONS = ('asia', 'africa', 'north_america', 'south_america', 'middle_east',
           'europe', 'eu', 'oceania', 'all')


MAX_ADJUSTED, MAX_STORED = 15, 64  # a price is below 10**16; stored text of a price setting is at most 64 characters (#1224)
PRICE_KEYS = ('repair_shipping', 'repair_fees', 'repair_min_order')
_TWELVE = Decimal('1e-12')
TOO_LARGE = 'Price is too large (below 10^16)'


def price_amount(value):
    """A repair amount as a bounded non-negative Decimal, or ValidationFailed: below 10**16, at most 12 decimals (more are rounded off).
    Nothing is written out before the bound is checked (single place, use it rather than writing a copy)."""
    try:
        if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
            raise InvalidOperation
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise ValidationFailed('Price must be a finite non-negative Decimal') from None
    if amount.is_zero():
        return Decimal(0)
    if amount.adjusted() > MAX_ADJUSTED:
        raise ValidationFailed(TOO_LARGE)
    if amount.as_tuple().exponent < -12:
        amount = amount.quantize(_TWELVE, context=Context(prec=40))   # round first: 9999999999999999.9999999999999 becomes 10^16
        if amount.is_zero():
            return Decimal(0)
        if amount.adjusted() > MAX_ADJUSTED:
            raise ValidationFailed(TOO_LARGE)
    return amount


def _stored_value(key, value):
    if value is None:
        if key == 'changed_at':
            return None
        raise ValueError('NULL preference')
    if key == 'bricklink_region' and (not isinstance(value, str) or value.lower() not in REGIONS):
        raise ValueError('Invalid region')
    if key == 'bricklink_currency' and (not isinstance(value, str) or not re.fullmatch('[A-Z]{3}', value)):
        raise ValueError('Invalid currency')
    if key in PRICE_KEYS:
        return format(price_amount(value), 'f')
    if key == 'incomplete_discount_pct':
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise ValueError('Invalid amount')
        if amount > 95:
            raise ValueError('Invalid discount')
        return int(amount) if amount == amount.to_integral_value() else float(amount)
    if key == 'repair_use_loose_stock':
        loose = str(value).lower()
        if loose in ('true', 'false'):
            return loose == 'true'
        amount = Decimal(loose)
        if not amount.is_finite() or amount < 0:
            raise ValueError('Invalid boolean')
        return bool(amount)
    return value


def _read(db):
    values = dict(db.execute('SELECT key,value FROM setting WHERE value IS NULL OR length(value)<=?', (MAX_STORED,)))
    result, invalid = dict(DEFAULTS), {k for (k,) in db.execute('SELECT key FROM setting WHERE length(value)>?', (MAX_STORED,)) if k in DEFAULTS}
    for key in DEFAULTS.keys() & values.keys():
        try:
            result[key] = _stored_value(key, values[key])
        except (InvalidOperation, ValueError, OverflowError):
            invalid.add(key)
            logging.getLogger(__name__).warning('Invalid stored price setting %s; using default', key)
    return result, invalid


def read(db):
    return _read(db)[0]


def region_locked():
    return os.environ.get('BW_PRICE_SETTINGS_LOCK', '1') != '0'


def _amount(value):
    """A repair amount as the text stored, or ValidationFailed."""
    return format(price_amount(value), 'f')


def _validated(old, data):
    """`old` with `data` laid over it and every field checked, in order, or the refusal (single place, use it rather than writing a copy)."""
    new = {**old, **data}
    if 'bricklink_region' in data and new['bricklink_region'] not in REGIONS:
        raise ValidationFailed('Invalid bricklink_region')
    if 'bricklink_currency' in data and (not isinstance(new['bricklink_currency'], str) or not re.fullmatch('[A-Z]{3}', new['bricklink_currency'])):
        raise ValidationFailed('Currency must be three uppercase ISO 4217 letters')
    if 'incomplete_discount_pct' in data and (type(new['incomplete_discount_pct']) is not int or not 0 <= new['incomplete_discount_pct'] <= 95):
        raise ValidationFailed('incomplete_discount_pct must be an integer from 0 to 95')
    if region_locked() and any(
            new[k] != old[k] for k in ('bricklink_region', 'bricklink_currency')):
        raise Conflict('BrickLink region and currency are locked; set BW_PRICE_SETTINGS_LOCK=0 to unlock')
    for key in ('repair_shipping', 'repair_fees', 'repair_min_order'):
        new[key] = _amount(new[key])
    if type(new['repair_use_loose_stock']) is not bool:
        raise ValidationFailed('repair_use_loose_stock must be true or false')
    return new


def save(db, data):
    # New checks go into _validated, not back into this body.
    from .admin import audit
    from .sources.base import now
    if not isinstance(data, dict):
        raise ValidationFailed('Invalid settings fields')
    if data.keys() - (DEFAULTS.keys() - {'changed_at'}):
        raise UnsupportedSetting('Unsupported setting')
    from .transaction import transaction
    with transaction(db):  # a savepoint inside a larger write (PATCH /settings), else BEGIN IMMEDIATE
        old, invalid = _read(db)
        new = _validated(old, data)
        if invalid.intersection(data) or any(new[k] != old[k] for k in data):
            new['changed_at'] = now().isoformat()
            written = {k: v for k, v in new.items() if k in data or k == 'changed_at'}  # a stored value that was not named stays as it is
            db.executemany('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)',
                           [(k, str(int(v)) if isinstance(v, bool) else str(v) if v is not None else None)
                            for k, v in written.items()])
            audit(db, 'settings', 'price', {k: v for k, v in old.items() if k not in invalid or k in data},
                  {k: v for k, v in new.items() if k not in invalid or k in data})
        return new
