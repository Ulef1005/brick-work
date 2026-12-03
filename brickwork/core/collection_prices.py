"""Display-only selection and history from recorded price observations (conditions are words, design 5.1)."""
import calendar
import json
from functools import lru_cache
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from .sources.base import now


# #173: how a Brickset new/used value carried over from 3.3 is labelled; it is history and never refreshed.
LEGACY_LABEL = 'legacy · Brickset 3.3, not refreshed'


def priority(db):
    """The market-price source order per kind (`setting.source_priority`); a kind is a kind word, `*` is every other."""
    row = db.execute("SELECT value FROM setting WHERE key='source_priority'").fetchone()
    return json.loads(row[0]).get('market_price', {}) if row else {}


def dated(value):
    # Observation stamps repeat across rows and across sorts; parse each distinct string once.
    try:
        return _dated(value)
    except TypeError:  # unhashable value
        return _parse(value)


@lru_cache(maxsize=8192)
def _dated(value):
    return _parse(value)


def _parse(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result
    except (ValueError, AttributeError):
        return None


def choose(rows, kind, priorities, condition=None, *, prefer_sold=False):
    """Source priority first; freshest successful observation within that source."""
    sources = [s.split(':')[0] for s in priorities.get(kind, priorities.get('*', ['bricklink']))]
    candidates = [r for r in rows if not r.get('error') and r.get('price') is not None
                  and (condition is None or r.get('condition') == condition)]
    candidates.sort(key=lambda r: (dated(r.get('observed_at')) or datetime.min.replace(tzinfo=timezone.utc), r.get('id', r.get('observation_id', 0))), reverse=True)
    if prefer_sold:
        candidates.sort(key=lambda r: r['guide'] != 'sold')
    candidates.sort(key=lambda r: sources.index(r['source']) if r['source'] in sources else len(sources))
    return candidates[0] if candidates else None


def with_box(rows, kind, priorities):
    """A set's quote with box (`slot` 'boxed', any guide): what its price card shows as "With box" and what its max with box is held
    against (#131). One rule for both."""
    return choose([r for r in rows if r.get('slot') == 'boxed'], kind, priorities)


def market(rows):
    """The market quotes among `rows` (sold or listed, not with box); the single place for this rule, use it rather than writing a copy."""
    return [r for r in rows if r['guide'] in ('sold', 'stock') and r.get('slot') != 'boxed']


def condition_rows(rows, kind, priorities):
    quotes = market(rows)
    return [p for condition in ('used', 'new') if (p := choose(quotes, kind, priorities, condition, prefer_sold=True))]


def _window(end):
    """The start of the history window: six months before `end`, the day clamped to the shorter month."""
    month = (end.year * 12 + end.month - 1) - 6
    year, month = divmod(month, 12)
    return end.replace(year=year, month=month+1, day=min(end.day, calendar.monthrange(year, month+1)[1]))


def _points(rows, selected, start, end):
    """The selected series' observations inside the window, oldest first, each with a parsed date and a Decimal value."""
    points = []
    # Compare only one source/currency/region/slot. Never join unlike series.
    for row in rows:
        if row.get('error') or any(row.get(k) != selected.get(k) for k in ('source', 'currency', 'region', 'slot', 'condition', 'guide')):
            continue
        date = dated(row.get('observed_at'))
        try:
            value = Decimal(row['price'])
        except (InvalidOperation, TypeError):
            continue
        if date and start <= date <= end and value.is_finite() and value >= 0:
            points.append(dict(date=date, value=value, id=row.get('id', 0)))
    points.sort(key=lambda p: (p['date'], p['id']))
    return points


def history(rows, selected):
    # Simplified (P075 #980): the window and the points are `_window` and `_points`; this keeps the single-point answer and the axis scaling.
    if not selected or selected['condition'] != 'used' or selected['guide'] != 'sold':
        return None
    end = now()
    start = _window(end)
    points = _points(rows, selected, start, end)
    if not points:
        return None
    if len({p['date'] for p in points}) < 2:
        # #32: one date is a single price point, shown as text; a line needs two.
        last = points[-1]
        return dict(single=True, points=[dict(date=last['date'].isoformat(), value=str(last['value']))],
                    currency=selected['currency'] or 'Currency not recorded', source=selected['source'])
    low, high = min(p['value'] for p in points), max(p['value'] for p in points)
    # Rounded down axis start is labelled explicitly; equal values remain flat.
    floor = low.to_integral_value(rounding='ROUND_FLOOR')
    ceiling = max(high.to_integral_value(rounding='ROUND_CEILING'), floor+1)
    span = (end-start).total_seconds()
    for p in points:
        p['x'] = round((p['date']-start).total_seconds()/span*300, 2)
        p['y'] = round(float(70-(p['value']-floor)/(ceiling-floor)*60), 2)
        p['date'] = p['date'].isoformat()
    return dict(points=points, polyline=' '.join(f"{p['x']},{p['y']}" for p in points), low=str(floor), high=str(ceiling), currency=selected['currency'] or 'Currency not recorded', source=selected['source'])
