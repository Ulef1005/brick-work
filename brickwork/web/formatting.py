"""Shared presentation text for Toni pages; stored values stay unchanged."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re

from markupsafe import Markup

from ..core.part_size import NUMBER


def money(value, currency='EUR', signed=False, precision=2, fixed=False):
    """Format money with word differences, unspaced symbols and spaced labels.

    ``fixed=True`` keeps all decimals (two by default); precision and stored
    values are unchanged. Missing values use an em dash; other text passes through.
    """
    if value is None or value == '':
        return '—'
    try:
        amount = Decimal(str(value)).quantize(Decimal(1).scaleb(-precision))
        if not amount.is_finite():
            return str(value)
    except (InvalidOperation, ValueError):
        return str(value)
    direction = ' below' if amount < 0 else ' above' if signed and amount > 0 else ''
    number = format(abs(amount), f',.{precision}f')
    if not fixed and number.endswith('.' + '0' * precision):
        number = number[:-(precision + 1)]
    currency = {'€': 'EUR', '$': 'USD', '£': 'GBP'}.get(currency, currency)
    currency = currency or ''
    label = currency if currency == 'Currency not recorded' else currency.upper()
    prefix = {'EUR': '€', 'USD': '$', 'GBP': '£'}.get(currency.upper(), label + ' ' if label else '')
    return prefix + number + direction


def parse_stamp(value):
    # The single place to read a stored timestamp ('…Z' or an offset, as stored) into a datetime, or None: use it rather than writing a copy.
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None


MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def _moment(value):
    """A stored date or timestamp as a datetime, or None when it cannot be read."""
    try:
        return (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, (int, float)) else
                value if isinstance(value, datetime) else
                datetime.fromisoformat(str(value).replace('/', '-').replace('Z', '+00:00')))
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _now():
    """The clock of the texts below; tests/conftest.py sets it, so that a test with a date of this year passes next year too."""
    return datetime.now(timezone.utc)


def _day(at, now, digits=2):
    """"16 Oct", and "16 Oct 2025" for a day of another year than now."""
    return f'{at.day:0{digits}d} {MONTHS[at.month - 1]}' + ('' if at.year == now.year else f' {at.year}')


# How a time of day is written. static/web/toni/bw-time.js has the same forms and rewrites them in the time zone of the device (#1806).
TIME_FORMS = {
    'stamp': lambda at, now: f'{_day(at, now)} · {at:%H:%M}',
    'comma': lambda at, now: f'{_day(at, now)}, {at:%H:%M}',
    'said': lambda at, now: f'{"today" if at.date() == now.date() else _day(at, now, 1)}, {at:%H:%M}',
    'saved': lambda at, now: ('' if at.date() == now.date() else _day(at, now, 1) + ', ') + f'{at:%H:%M}',
    'day': _day,
    'date': _day,      # a plain date without a time: the same day on every device
    'iso': lambda at, now: f'{at:%Y-%m-%d · %H:%M}',
}


def local_time(value, form='stamp', missing='—'):
    """A stored time of day as a <time> element: UTC, and it says so, until bw-time.js writes it in the time zone of the device. The single
    place for a time of day on a page: use it rather than writing a copy. A time without a zone is UTC, as stored."""
    at = _moment(value) if value else None
    if at is None:
        return missing
    if form == 'date':                             # a plain date: no zone, so it is the same day on every device
        return Markup('<time datetime="{}" data-bw-time="date">{}</time>').format(f'{at:%Y-%m-%d}', _day(at, _now()))
    at = at.astimezone(timezone.utc) if at.tzinfo else at.replace(tzinfo=timezone.utc)
    text = TIME_FORMS[form](at, _now())
    return Markup('<time datetime="{}" data-bw-time="{}">{}{}</time>').format(f'{at:%Y-%m-%dT%H:%M:%SZ}', form, text, '' if form == 'day' else ' UTC')


def short_date(value, with_time=False):
    if with_time:
        return local_time(value, 'said', 'Date not recorded')
    date = _moment(value) if value else None
    return f'{date.day} {MONTHS[date.month - 1]} {date.year}' if date else 'Date not recorded'


def short_stamp(value, with_time=False):
    """"16 Oct" or "16 Oct · 09:12" for a stored timestamp, with the year when it is not this one; a lone dash when there is none."""
    plain = re.fullmatch(r'\d{4}[-/]\d\d[-/]\d\d', str(value))
    return local_time(value, 'stamp' if with_time else 'date' if plain else 'day')


def source_label(source):
    return {'bricklink': 'BrickLink', 'bricklink_stock': 'BrickLink',
            'brickset': 'Brickset', 'manual': 'Manual'}.get(source, 'Unknown source')


def source_line(quote, slot=''):
    source = quote.get('source')
    label = source_label(source)
    condition = (quote.get('slot') or slot).removeprefix('bricklink_')
    if condition in ('new', 'used'):
        label += ' ' + condition
    if source in ('bricklink', 'bricklink_stock'):
        label += ' · ' + ('listings, not sales' if source == 'bricklink_stock' else 'sold average')
    return label + ' · ' + short_date(quote.get('observed_at'))


def missing_counts(parts, figures):
    return ' / '.join(f"{count} {noun if count == 1 else noun + 's'} missing"
                      for count, noun in ((parts, 'part'), (figures, 'figure')) if count)


def plural(count, noun, plural_noun=None):
    # single place for "count and noun" wording, use it rather than writing a copy
    return f"{count} {noun if count == 1 else plural_noun or noun + 's'}"


def short_age(value):
    text = short_date(value)
    return text.rsplit(' ', 1)[0] if text != 'Date not recorded' else 'Age not recorded'


def difference(value, precision=0, suffix='', below='missing', above='surplus'):
    """Unsigned display count/difference; preserve missing and nonnumeric text."""
    if value is None or value == '':
        return '—'
    try:
        number = Decimal(str(value)).quantize(Decimal(1).scaleb(-precision))
        if not number.is_finite():
            return str(value)
    except (InvalidOperation, ValueError):
        return str(value)
    direction = below if number < 0 else above if number > 0 else ''
    return format(abs(number), f'.{precision}f') + suffix + (' ' + direction if direction else '')


def ratio(value, short=False):
    """Display gain per unit spent without a numeric sign."""
    if value is None or value == '':
        return '—'
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            return str(value)
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    word = 'lost' if amount < 0 else 'gained'
    number = difference(value, precision=2, below='', above='')
    return f'{number}× {word}' if short else f'{number} {word} per 1 spent'


# Mirror part_size's dimension grammar; retain decimal commas in display names.
_TAIL_NUMBER = NUMBER.replace(r'\d', '[0-9]').replace(r'\.', '[.,]')
_TAIL_DIMENSIONS = re.compile(
    rf'(^|\s)({_TAIL_NUMBER}\s*[x×]\s*{_TAIL_NUMBER}(?:\s*[x×]\s*{_TAIL_NUMBER})?)$',
    re.I,
)


def part_name(value):
    """Use a mid-dot for a dimension separator; never alter catalogue identity."""
    return re.sub(r' - (?=[0-9])', ' · ', '' if value is None else str(value))


_TIMES = re.compile(r'([0-9]) x (?=[0-9])')


def nowrap_tail(value):
    """Keep a trailing dimension group, or the final two words, together; a dimension's " x " is shown as the times sign (frame 15, #501)."""
    text = _TIMES.sub(r'\1 × ', '' if value is None else str(value))
    dimensions = _TAIL_DIMENSIONS.search(text)
    if dimensions:
        return text[:dimensions.start(2)] + re.sub(r'\s', '\u00a0', dimensions.group(2))
    head, separator, tail = text.rpartition(' ')
    return head + '\u00a0' + tail if separator else text
