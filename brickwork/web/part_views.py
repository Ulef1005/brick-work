"""#1969: the page "3D parts": the search by words and the tree of part groups. It only reads: nothing is written, built or fetched."""
import logging
import re
import sqlite3

from flask import abort, redirect, render_template, request, url_for
from flask_login import login_required

from ..core import add, part_inventory, part_search, part_tree
from .admin_ops import brickwork_path, open_collection
from .model_views import _is_read_only
from .views import web_page

logger = logging.getLogger(__name__)

PAGE = 60                      # tiles of one step of "Show more"
MOST = 600                     # tiles on one page; after that the next page starts
SIZES = 6
PICTURES = {'g-bricks': 'bricks', 'g-slopes-and-curves': 'slopes', 'g-plates': 'plates', 'g-tiles': 'tiles', 'g-technic': 'technic',
            'g-hinges-bars-and-connectors': 'hinges', 'g-windows-doors-and-panels': 'windows', 'g-wheels-and-vehicles': 'wheels',
            'g-minifigure-parts': 'minifig', 'g-nature-and-creatures': 'nature', 'g-decoration-and-extras': 'extras',
            'g-duplo-and-other-systems': 'duplo'}


def _count(number, one, many=None):
    return f'{number:,} {one if number == 1 else many or one + "s"}'


def _number(name):
    text = request.args.get(name, '')
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else None


def _state():
    """The address parameters; a wrong value is as if it were absent."""
    args = request.args
    start, show = _number('from'), _number('show')
    return {'q': args.get('q', '').strip()[:part_search.MAX_QUERY], 'node': args.get('node', ''), 'prints': args.get('prints') == '1',
            'every_colour': args.get('every_colour') == '1', 'exact': args.get('exact') == '1', 'unfinished': args.get('unfinished') == '1',
            'sizes': args.get('sizes') == 'all', 'from': start if start is not None and start % PAGE == 0 else 0,
            'show': show if show is not None and PAGE <= show <= MOST and show % PAGE == 0 else PAGE}


def _address(state, **changes):
    """The canonical address: only what differs from the default, always in the same order."""
    wanted = {**state, **changes}
    defaults = (('q', ''), ('node', ''), ('prints', False), ('every_colour', False), ('exact', False), ('unfinished', False), ('sizes', False),
                ('from', 0), ('show', PAGE))
    query = {}
    for name, default in defaults:
        value = wanted[name]
        if value != default:
            query[name] = 'all' if name == 'sizes' else '1' if value is True else value
    return url_for('web.bw_parts3d', **query)


def _link(state, **changes):
    """An address that starts at the first tile again."""
    return _address(state, **{'from': 0, 'show': PAGE, **changes})


def _tile(row, *, folded=False):
    text = _count(row['colours'], 'colour') if row['colours'] else 'No colour listed'
    if folded and row.get('prints'):
        text += ' · ' + _count(row['prints'], 'print')
    return dict(item_id=row['item_id'], number=row['number'], name=row['name'], text=text, image=None, owned=0)


def _look_up(tiles):
    """The stored picture and what you have, for the page's tiles only. The search works without them."""
    if not tiles:
        return
    ids = [t['item_id'] for t in tiles]
    try:
        with open_collection(read_only=True) as db:
            owned = part_inventory.owned_counts(db, ids)
            rows = [dict(item_id=i, kind='part', color_id=None) for i in ids]
            images = {r['item_id']: r.get('image') for r in add.decorate_rows(db, rows) or rows}
    except (sqlite3.Error, OSError, ValueError):
        logger.warning('No pictures and counts for the 3D parts page', exc_info=True)
        return
    for tile in tiles:
        tile['image'], tile['owned'] = images.get(tile['item_id']), owned.get(tile['item_id'], 0)


def _paged(state, fetch, rows):
    """What `fetch(offset)` gives; an offset past the last result counts as absent."""
    found = fetch(state['from'])
    if state['from'] and not found[rows] and found['state'] == 'ready':
        state['from'] = 0
        found = fetch(0)
    return found


def _paging(page, state, shown, total):
    page['tiles_total'] = total
    if state['from']:
        page['range'] = f'{state["from"] + 1:,} to {state["from"] + shown:,} of {total:,}'
        page['first_href'] = _link(state)
    if state['from'] + shown < total:
        if state['show'] < MOST:
            page['more_href'] = _address(state, show=state['show'] + PAGE)
        else:
            page['more_href'] = _address(state, **{'from': state['from'] + MOST, 'show': PAGE})


def _quoted(words):
    quoted = [f'“{w}”' for w in words]
    return quoted[0] if len(quoted) == 1 else ', '.join(quoted[:-1]) + ' and ' + quoted[-1]


def _corrected(q, corrected):
    """The typed text with the corrected words put in."""
    words = {c['typed'].lower(): c['word'] for c in corrected}
    pattern = '|'.join(re.escape(w) for w in words)
    return re.sub(rf'(?<!\w)(?:{pattern})(?!\w)', lambda m: words.get(m[0].lower(), m[0]), q, flags=re.IGNORECASE)


def _near_line(near):
    lacking = [row['missing'] for row in near]
    if all(len(words) == 1 for words in lacking):
        if all(words == lacking[0] for words in lacking):
            return f'These fit all but {_quoted(lacking[0])}.'
        return 'These fit all but one word.'
    return 'These fit all but two words.'


def _results(page, state, path, target):
    def fetch(offset):
        query = state['q'] if state['unfinished'] else state['q'] + ' '
        return part_search.search(path, query, prints=state['prints'], colour=not state['every_colour'], within=target, limit=state['show'],
                                  offset=offset, correct=not state['exact'])

    found = _paged(state, fetch, 'hits')
    if found['state'] != 'ready':
        page['state'] = found['state']
        return
    total, missing = found['total'], found['missing']
    page['total'] = total
    page['tiles'] = [_tile(row) for row in found['hits']]
    page['near'] = [_tile(row) for row in found['near']]
    _paging(page, state, len(page['tiles']), total)
    if found['corrected']:
        page['corrected'] = _corrected(state['q'], found['corrected'])
        page['exact_href'] = _link(state, exact=True)
    if missing and total:
        page['missing'] = _quoted(missing)
    page['colours'] = list(dict.fromkeys(c['name'] for c in found['colours'] if not c['open']))
    page['colour_href'] = _link(state, every_colour=not state['every_colour'])
    # With every word left out only `hidden_all` still knows the prints.
    if not state['prints'] and total < 10 and max(found['hidden'], found['hidden_all']):
        page['prints_line'] = ('No result' if not total else _count(total, 'result')) + ' without prints.'
        page['prints_href'] = _link(state, prints=True)
    page['nothing'] = not total and not page.get('prints_line')
    say = _count(total, 'result') if total else 'No part fits'
    if missing and total:
        say += f', without {_quoted(missing)}'
    if page['near']:
        page['near_line'] = _near_line(found['near'])
        say += ', ' + _count(len(page['near']), 'near match', 'near matches')
    page['say'] = say


def _place(groups, key):
    """(the group, the category or None) of a node key."""
    wanted = key if key.startswith('g-') else key.partition('-')[0]
    for group in groups:
        if group['key'] == wanted:
            return group, None
        for category in group['categories']:
            if category['key'] == wanted:
                return group, category
    return None, None


def _size_name(size):
    return size.replace('x', ' × ') if size else 'Other sizes'


def _nav(state, groups, group, category):
    lines = []
    for g in groups:
        is_open = g['key'] == group['key']
        if g['count'] or is_open:
            lines.append(dict(name=g['name'], count=f'{g["count"]:,}', href=_link(state, q='', node=g['key'], sizes=False),
                              inner=False, open=is_open, on=is_open and category is None))
        if not is_open:
            continue
        for c in g['categories']:
            on = category is not None and c['key'] == category['key']
            if c['count'] or on:
                lines.append(dict(name=c['name'], count=f'{c["count"]:,}', href=_link(state, q='', node=c['key'], sizes=False),
                                  inner=True, open=False, on=on))
    return lines


def _size_row(page, state, path, key):
    found = part_tree.category(path, key, prints=state['prints'])
    if not found or found['by'] != 'size':
        return
    sizes = [s for s in found['sizes'] if s['count']]
    shown = sizes if state['sizes'] else sizes[:SIZES]
    shown += [s for s in sizes if s['key'] == state['node'] and s not in shown]
    row = [dict(name='All sizes', count=f'{found["count"]:,}', on=state['node'] == key, href=_link(state, node=key))]
    row += [dict(name=_size_name(s['size']), count=f'{s["count"]:,}', on=state['node'] == s['key'], href=_link(state, node=s['key'])) for s in shown]
    page['sizes'] = row
    if not state['sizes'] and len(sizes) > SIZES:
        page['more_sizes'] = _link(state, sizes=True)


def _browse(page, state, path, group, category):
    """The tiles of a node, without words."""
    def fetch(offset):
        return part_tree.shapes(path, state['node'], prints=state['prints'], limit=state['show'], offset=offset)

    found = _paged(state, fetch, 'shapes')
    if found['state'] != 'ready':
        page['state'] = found['state']
        return
    total = found['total']
    page['total'], page['say'] = total, _count(total, 'result')
    page['tiles'] = [_tile(row, folded=state['prints']) for row in found['shapes']]
    _paging(page, state, len(page['tiles']), total)
    name = page['name']
    if category is None:
        page['chips'] = [dict(name=c['name'], count=f'{c["count"]:,}', href=_link(state, node=c['key'])) for c in group['categories'] if c['count']]
    else:
        _size_row(page, state, path, category['key'])
        size = state['node'].partition('-')[2]
        if size:
            name += ', ' + _size_name('' if size == 'none' else size)
    page['heading'] = f'{name} · {total:,}'


def _tree(page, state, path, target):
    groups = part_tree.groups(path, prints=state['prints'])
    if groups['state'] != 'ready':
        page['state'] = groups['state']
        return
    groups = groups['groups']
    if not state['node']:
        if state['q']:
            _results(page, state, path, None)
        else:
            page['groups'] = [dict(name=g['name'], count=_count(g['count'], 'part'), picture=PICTURES.get(g['key']), href=_link(state, node=g['key']))
                              for g in groups if g['count']]
        return
    group, category = _place(groups, state['node'])
    if group is None:
        abort(404)
    name = (category or group)['name']
    crumb = [dict(name='All groups', href=_link(state, q='', node='', sizes=False))]
    if category is not None:
        crumb.append(dict(name=group['name'], href=_link(state, q='', node=group['key'], sizes=False)))
    page.update(in_node=True, name=name, crumb=crumb + [dict(name=name, href=None)], nav=_nav(state, groups, group, category),
                everywhere_href=_link(state, node='', sizes=False))
    if state['q']:
        _results(page, state, path, target)
    else:
        _browse(page, state, path, group, category)


@web_page.get('/workbench/3d-parts')
@login_required
def bw_parts3d():
    """Describe a part in words or click through the groups; works without a script."""
    state = _state()
    toggle = request.args.get('toggle')
    if toggle in ('0', '1'):
        return redirect(_link(state, prints=toggle == '1'))
    path = brickwork_path()
    index = part_search.status(path)
    target = None
    if index['state'] == 'ready' and state['node']:
        target = part_tree.node(path, state['node'])
        if target is None:
            abort(404)
    page = dict(state=index['state'], keywords=index['keywords'], total=0, say='', in_node=False, tiles=[], near=[])
    if page['state'] == 'ready':
        _tree(page, state, path, target)
    _look_up(page['tiles'] + page['near'])
    page.update(q=state['q'], node=state['node'], prints=state['prints'], every_colour=state['every_colour'], address=_address(state),
                clear_href=_link(state, q='', exact=False, unfinished=False, every_colour=False),
                groups_href=_link(state, q='', node='', sizes=False, exact=False, unfinished=False, every_colour=False),
                spotter_href=url_for('web.bw_inventory'), admin_href=None if _is_read_only() else url_for('web.bw_admin', page='catalogue'))
    if request.args.get('fragment') == '1':
        return render_template('web/toni/web/_bw_parts3d_region.html', p3d=page).strip()
    return render_template('web/toni/web/bw_parts3d.html', p3d=page)
