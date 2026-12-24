"""Server-side list controls for the Figures planning tab."""
from decimal import Decimal
from collections import defaultdict
import json
from flask import url_for
from .valuation_views import PAGE_SIZE, pager
from ..core.figures import RULE
from ..core import partout
from .formatting import money

SORTS = [('gain', 'Gain from completing'), ('cost', 'Cost to complete'), ('parts', 'Value of its parts'), ('number', 'Number'), ('name', 'Name')]


def _field(row, key):
    return 'Price missing' if key == 'recommendation' and row['needs_evidence'] else str(row.get({'storage': 'storage_id'}.get(key, key)) or '')


def _shown(rows, params):
    q = params['q'].casefold()
    params['recommendation'] = {'Needs evidence': 'Price missing'}.get(params['recommendation'], params['recommendation'])  # old URL value
    return [r for r in rows if q in (r['number_text'] + ' ' + (r['name'] or '')).casefold()
            and all(not params[k] or _field(r, k) == params[k] for k in ('where', 'recommendation', 'theme', 'storage'))]


def _sort_key(sort):
    def key(r):
        field = {'gain': 'gain', 'cost': 'to_complete', 'parts': 'parts_value'}.get(sort)
        value = r[field] if field else r['number_text'] if sort == 'number' else r['name'] or ''
        value = Decimal(value) * (-1 if field != 'to_complete' else 1) if field and value is not None else value
        return r['needs_evidence'], r['where'] != 'loose', value is None, value if value is not None else '', r['place']
    return key


def listing(rows, args, currency='EUR'):
    # new branches go into the helpers above (_shown, _field, _sort_key) or valuation_views.pager, not back into this body
    params = {k: args.get(k, '').strip()[:100] for k in ('q', 'where', 'recommendation', 'theme', 'storage', 'sort')}
    if params['sort'] not in dict(SORTS):
        params['sort'] = 'gain'
    options = dict(where=[('loose', 'Loose'), ('sets', 'In a set')],
                   recommendation=[(v, v) for v in ('Complete it', 'Part out', 'Keep as is', 'Price missing')],
                   theme=[(v, v) for v in sorted({r['theme'] for r in rows if r['theme']})],
                   storage=sorted({(r['storage_id'], r['storage_name'] or r['storage_id']) for r in rows if r['storage_id']}))
    shown = _shown(rows, params)
    all_complete = bool(shown) and all(not r['missing_count'] for r in shown)
    shown = [r for r in shown if r['missing_count']]
    shown.sort(key=_sort_key(params['sort']))
    def link(**change):
        query = {'tab':'figures', **params, **change}
        return url_for('web.bw_planning', screen='complete-sets', **{k:v for k,v in query.items() if v})
    paging = pager(len(shown), args.get('page', 1), PAGE_SIZE, lambda n: link(page=n))
    page = paging['page']
    best=max((r for r in shown if r['recommendation']=='Complete it'),key=lambda r: Decimal(r['gain']),default=None)
    return dict(best=best, rule=RULE.format(minimum_gain=money(partout.MINIMUM_GAIN, currency, fixed=True)), rows=shown[(page-1)*PAGE_SIZE:page*PAGE_SIZE], params=params, options=options, sorts=SORTS, pager=paging, link=link,
                all_complete=all_complete, has_rows=bool(rows))


def refresh_state(db, rows):
    """Price refresh availability, using the source's actual daily budget."""
    from ..core.sources.bricklink import BrickLink
    state = BrickLink(db).status()
    wanted = sorted({i for r in rows for i in r['unpriced_items']})[:200]
    colours = defaultdict(set)
    for row in db.execute('''SELECT item_id,color_id FROM (
        SELECT item_id,color_id FROM copy_part WHERE retired_at IS NULL
        UNION SELECT item_id,color_id FROM stock WHERE archived_at IS NULL AND color_id IS NOT NULL
        UNION SELECT item_id,color_id FROM stock_part WHERE retired_at IS NULL
        UNION SELECT item_id,color_id FROM wish WHERE archived_at IS NULL AND color_id IS NOT NULL)
        WHERE item_id IN (SELECT value FROM json_each(?))''', (json.dumps(wanted),)):
        colours[row['item_id']].add(row['color_id'])
    # market_price fetches new and used for every held colour, even when only one is missing here.
    state.update(items=wanted, calls=sum(2 * max(1, len(colours[i])) for i in wanted))
    state['exhausted'] = state['used_today'] + state['calls'] > state['budget']
    return state
