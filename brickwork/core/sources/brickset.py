"""Brickset API v3 on the 4.0 store (M.8f, issue #110; user journey 2): set metadata and country retail prices, never market values.

What Brickset says about a set is `item_property(source='brickset')` and, for the retail country, one `price_observation(guide='retail')`.
A set Brickset does not know gets `item_provider_status(brickset, unmatched, no_match)` (design 3.2): looked, nothing found.

The Brickset number of an item is, in order: a confirmed `brickset` link (`item_link`), the Rebrickable number of a Rebrickable-born set
(`6081-1` is Brickset's form too), else the BrickLink number of a BrickLink-born set (`6081` is read as `6081-1`).

A pasted EAN or UPC barcode is also resolved through `getSets` with `query` (undocumented by Brickset). Only the raw reply is kept in
`source_record`: a single matching set is remembered for good, and no match or several is remembered for 28 days."""
import json
import re
from decimal import Decimal
from urllib.parse import urlencode
from urllib.request import Request

from .. import items
from .. import pipeline
from ..pipeline import StepDone
from . import base
from .base import Source, SourceError, KeyRejected, observation, property_value, provider_no_match, clear_provider_no_match, step_error

BASE = 'https://brickset.com/api/v3.asmx'
CURRENCIES = {'DE': 'EUR', 'US': 'USD', 'UK': 'GBP', 'CA': 'CAD'}
PROPERTY_KEYS = ('setID', 'theme', 'subtheme', 'year', 'pieces', 'minifigs', 'name', 'category', 'availability')
NUMBER = re.compile('[A-Za-z0-9-]{1,32}')
BARCODE = re.compile('[0-9]{12,13}')
BARCODE_ERROR = 'The check digit is wrong · check the barcode'
BATCH = 500


def _canonical_barcode(value):
    # A 13-digit UPC padded with a leading 0 shares the key and comparison form of its 12-digit form.
    padded = value.zfill(13)
    return padded[1:] if padded.startswith('0') else padded


def barcode(text):
    """Canonical form of a pasted EAN or UPC barcode: checks the GS1 check digit and drops a leading 0 from 13 digits."""
    if not isinstance(text, str) or not BARCODE.fullmatch(text):
        raise ValueError(BARCODE_ERROR)
    padded = text.zfill(13)
    total = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(padded[:12]))
    if (10 - total % 10) % 10 != int(padded[12]):
        raise ValueError(BARCODE_ERROR)
    return _canonical_barcode(padded)


def _barcode_params(code):
    return {'query': code, 'pageSize': 5}


def _check_barcode_reply(reply):
    # Check only the shape here: a comparison error inside normalize would mark the reply failed and ask again.
    if not isinstance(reply, dict) or not isinstance(reply.get('sets'), list):
        raise ValueError('unexpected Brickset barcode reply')
    matches = reply.get('matches')
    if 'matches' in reply and (isinstance(matches, bool) or not isinstance(matches, int)):
        raise ValueError('unexpected Brickset barcode reply')
    for row in reply['sets']:
        if not isinstance(row, dict):
            raise ValueError('unexpected Brickset barcode reply')
        number, variant = row.get('number'), row.get('numberVariant')
        if number in (None, '') or variant in (None, '') or isinstance(number, (bool, dict, list)) or isinstance(variant, (bool, dict, list)):
            raise ValueError('unexpected Brickset barcode reply')
        codes = row.get('barcode')
        if codes is not None and not isinstance(codes, dict):
            raise ValueError('unexpected Brickset barcode reply')
    return reply


def _matches_barcode(row, code):
    codes = row.get('barcode') or {}
    for field in ('EAN', 'UPC'):
        value = codes.get(field)
        if isinstance(value, str) and BARCODE.fullmatch(value) and _canonical_barcode(value) == code:
            return True
    return False


def _read_barcode_reply(reply, code):
    """`(state, number)` of a checked `getSets` barcode reply: `'one'`, `'none'` or `'several'`."""
    rows = reply['sets']
    if reply.get('matches', len(rows)) > len(rows):
        return 'several', None
    found = {f"{row['number']}-{row['numberVariant']}" for row in rows if _matches_barcode(row, code)}
    if len(found) == 1:
        return 'one', next(iter(found))
    return ('several' if found else 'none'), None


def _stored_barcode_record(db, code):
    # The newest successful stored reply for a canonical barcode, as `(payload, fetched_at)`, or None.
    key = json.dumps(_barcode_params(code), sort_keys=True)
    return db.execute("""SELECT payload, fetched_at FROM main.source_record
                         WHERE source='brickset' AND kind='getSets' AND status='success' AND key=?
                         ORDER BY fetched_at DESC, id DESC LIMIT 1""", (key,)).fetchone()


def _stored_barcode_reply(db, code):
    # The newest stored reply, parsed and checked, as `(reply, fetched_at)`; None when there is none or it is damaged.
    row = _stored_barcode_record(db, code)
    if row is None:
        return None
    try:
        return _check_barcode_reply(json.loads(row[0])), row[1]
    except ValueError:
        return None


def stored_barcode_sets(db, code):
    """The sets of the stored barcode reply whose EAN or UPC equals the code, in the reply's order, as `{number, name}`. Never asks Brickset."""
    code = barcode(code)
    stored = _stored_barcode_reply(db, code)
    if stored is None:
        return []
    found = []
    for entry in stored[0]['sets']:
        if not _matches_barcode(entry, code):
            continue
        name = entry.get('name')
        found.append(dict(number=f"{entry['number']}-{entry['numberVariant']}", name=name if isinstance(name, str) else None))
    return found


def stored_barcode(db, code, *, clock=base.now):
    """`(state, number)` from the newest successful stored barcode reply, or None when Brickset must be asked. Needs no key and no valid setting."""
    code = barcode(code)
    stored = _stored_barcode_reply(db, code)
    if stored is None:
        return None
    reply, fetched_at = stored
    answer = _read_barcode_reply(reply, code)
    if answer[0] == 'one':
        return answer
    from .. import models3d                                        # heavy import, only needed for the recheck window
    if clock() - base.parse(fetched_at) > models3d.RECHECK_AFTER:
        return None
    return answer


def linked_item(db, number):
    """The one set whose confirmed `brickset` link names this Brickset number, or None (also when several do)."""
    found = db.execute("""SELECT DISTINCT l.item_id FROM main.item_link l JOIN main.item i ON i.id=l.item_id
                          WHERE l.provider='brickset' AND l.provider_key=? AND l.status IN ('manual','matched','inferred') AND i.kind='set'
                          AND i.merged_into IS NULL LIMIT 2""", (number,)).fetchall()
    return found[0][0] if len(found) == 1 else None


class Brickset(Source):
    label = 'Brickset'
    source = 'brickset'
    daily_budget = 100
    minimum_spacing = 0
    credentials = ('BW_BRICKSET_API_KEY',)

    def __init__(self, db, **kwargs):
        super().__init__(db, **kwargs)
        self.daily_budget = self.budget_setting('BW_BRICKSET_DAILY_BUDGET', '100')

    def call(self, method, params=None, *, normalize=None, job_id=None):
        if method not in ('getSets', 'checkKey', 'getKeyUsageStats'):
            raise ValueError('unsupported Brickset endpoint')
        self.ready()
        body = dict(apiKey=self.credential_values()[0])
        if params is not None:
            body.update(userHash='', params=json.dumps(params))

        def consume(reply):
            if reply['status'] != 'success':
                if reply.get('message') == 'API limit exceeded':
                    raise base.RemoteBudgetExceeded()
                if re.search(r'invalid.*key|key.*invalid', str(reply.get('message', '')), re.IGNORECASE):
                    raise KeyRejected('Brickset API unsuccessful')
                raise SourceError('Brickset API unsuccessful')
            return normalize(reply) if normalize else reply
        request = Request(BASE + '/' + method, data=urlencode(body).encode(), headers={'Content-Type': 'application/x-www-form-urlencoded'})
        return self.request(method, json.dumps(params or {}, sort_keys=True), request, consume, charged=True, job_id=job_id)

    def check_key(self):
        return self.call('checkKey')

    def by_barcode(self, code):
        """Look up a set by its EAN or UPC barcode: `(state, number)` (`'one'`, `'none'` or `'several'`)."""
        code = barcode(code)
        stored = stored_barcode(self.db, code, clock=self.clock)
        if stored is not None:
            return stored
        reply = self.call('getSets', _barcode_params(code), normalize=_check_barcode_reply)
        return _read_barcode_reply(reply, code)

    def country(self):
        # Not retail.country: this one validates against CURRENCIES and raises; the plain reader does not.
        row = self.db.execute("SELECT value FROM setting WHERE key='retail_country'").fetchone()
        country = row[0] if row and row[0] else 'DE'
        if country not in CURRENCIES:
            raise ValueError('unsupported retail country')
        return country

    def number_of(self, item_id):
        """Brickset's number for a set item, or None when the item has nothing to ask with."""
        # Own ORDER BY (manual, matched, then the rest; no provider_kind tie-break), so not store4 identity.item_link_order.
        link = self.db.execute('''SELECT provider_key FROM main.item_link WHERE item_id=? AND provider='brickset' AND status IN ('manual','matched','inferred')
                                  ORDER BY preferred DESC, CASE status WHEN 'manual' THEN 0 WHEN 'matched' THEN 1 ELSE 2 END, provider_key LIMIT 1''',
                                (item_id,)).fetchone()
        if link:
            return link[0]
        label = items.label(self.db, item_id)
        if not label.at_provider:
            return None
        if label.source == 'bricklink':
            return label.number + '-1' if label.number.isdigit() else label.number
        return label.number

    def refresh(self, item_ids, *, job_id=None):
        """Ask Brickset about sets (up to 500 per call). Returns the item ids Brickset knew; the others get `unmatched/no_match`."""
        item_ids = list(dict.fromkeys(item_ids))
        mapping = {}
        for item_id in item_ids:
            number = self.number_of(item_id)
            if number is None or not NUMBER.fullmatch(number):
                raise ValueError(f'item {item_id} has no Brickset number')
            if mapping.setdefault(number, item_id) != item_id:
                raise ValueError('ambiguous Brickset mapping')
        country, known = self.country(), []
        for offset in range(0, len(mapping), BATCH):
            batch = dict(list(mapping.items())[offset:offset + BATCH])

            def consume(reply, batch=batch):
                rows = reply['sets']
                if not isinstance(rows, list) or reply.get('matches', len(rows)) > BATCH:
                    raise ValueError('unexpected Brickset batch')
                seen = set()
                for row in rows:
                    item_id = batch.get(f"{row['number']}-{row['numberVariant']}")
                    if item_id is None:
                        continue
                    items.ensure(self.db, item_id)
                    for key in PROPERTY_KEYS:
                        property_value(self.db, self.source, item_id, key, row.get(key))
                    retail = (row.get('LEGOCom') or {}).get(country) or {}
                    for key in ('dateFirstAvailable', 'dateLastAvailable'):
                        property_value(self.db, self.source, item_id, key, retail.get(key))
                    if retail.get('retailPrice') is not None:
                        price = Decimal(str(retail['retailPrice']))
                        if not price.is_finite() or price < 0:
                            raise ValueError('invalid retail price')
                        observation(self.db, self.source, item_id, guide='retail', price=format(price, 'f'), currency=CURRENCIES[country],
                                    region=country, slot='retail', job_id=job_id)
                    clear_provider_no_match(self.db, item_id, self.source)
                    seen.add(item_id)
                for number, item_id in batch.items():
                    if item_id not in seen:
                        items.ensure(self.db, item_id)
                        provider_no_match(self.db, item_id, self.source, {'brickset': number})
                return sorted(seen)
            known += self.call('getSets', {'setNumber': ','.join(batch), 'pageSize': BATCH}, normalize=consume, job_id=job_id)
        return known


# ---------- the pipeline step ----------

def metadata(db, job, step, *, http=None):
    """The `metadata` step: properties and retail price. `StepDone('unidentified')` for a set with no number to ask with,
    `StepDone('not_found')` when Brickset does not know it (a finding, not a failure: asking again gives the same).

    #194: Brickset charges per `getSets` call and one call takes up to `BATCH` numbers, so the step also takes the other jobs whose next
    step is this one (`pipeline.claim_batchmates`, the worker's own claim), asks for all in one call and ends each one's step with its
    own result. If the call fails they are released as they were and only this job gets the failure."""
    item_id = job['item_id']
    client = Brickset(db, http=http)
    mine = client.number_of(item_id)
    if mine is None:
        raise StepDone('unidentified', 'The set has no number from any provider, so Brickset cannot be asked')
    numbers = {mine: item_id}

    def accept(other):
        number = client.number_of(other)
        return number is not None and NUMBER.fullmatch(number) is not None and numbers.setdefault(number, other) == other   # the rest are asked alone
    mates, finished = [], set()
    try:
        if NUMBER.fullmatch(mine):
            mates = pipeline.claim_batchmates(db, 'metadata', 'brickset', exclude=job['id'], limit=BATCH - 1, accept=accept)
        try:
            known = client.refresh(list(dict.fromkeys([item_id] + [m['item_id'] for m in mates])), job_id=job['id'])
        except BaseException as error:
            raise step_error(error) from None
        for mate in mates:
            if mate['item_id'] in known:
                pipeline.finish_batchmate(db, mate, 'metadata', 'brickset')
            else:
                pipeline.finish_batchmate(db, mate, 'metadata', 'brickset', 'not_found', 'Brickset does not know this set')
            finished.add(mate['job'])
    except BaseException:
        pipeline.release_batchmates(db, [m for m in mates if m['job'] not in finished])      # finished ones stay done
        raise
    if item_id not in known:
        raise StepDone('not_found', 'Brickset does not know this set')


def handlers(*, http=None):
    def run(db, job, step):
        with base.audit_origin(job['via'], job.get('actor')):
            metadata(db, job, step, http=http)
    return {('metadata', 'brickset'): run}
