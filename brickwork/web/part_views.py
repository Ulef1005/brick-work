"""#1969: the page "3D parts" (the search by words and the tree of part groups) and the page of one part in 3D. Only the POST of a shape writes,
and only into the store of shapes."""
import logging
from pathlib import Path
import re
import sqlite3

from flask import abort, flash, jsonify, make_response, redirect, render_template, request, send_file, url_for
from flask_login import login_required

from ..core import add, model_convert, part_inventory, part_misses, part_search, part_shape, part_tree
from ..core.media import media_root
from ..store4.connect import has_catalogue
from .admin_ops import brickwork_path, open_collection
from .formatting import short_stamp
from .model_views import _CC0_URL, _LICENCE_URLS, _is_read_only
from .sync_common import _guard, _same_origin
from .ui import passthrough_args
from .views import bw_add_csrf, bw_add_token, no_store, render_no_store, web_page

logger = logging.getLogger(__name__)

PAGE = 60                      # tiles of one step of "Show more"
MOST = 600                     # tiles on one page; after that the next page starts
SIZES = 6
PICTURES = {'g-bricks': 'bricks', 'g-slopes-and-curves': 'slopes', 'g-plates': 'plates', 'g-tiles': 'tiles', 'g-technic': 'technic',
            'g-hinges-bars-and-connectors': 'hinges', 'g-windows-doors-and-panels': 'windows', 'g-wheels-and-vehicles': 'wheels',
            'g-minifigure-parts': 'minifig', 'g-nature-and-creatures': 'nature', 'g-decoration-and-extras': 'extras',
            'g-duplo-and-other-systems': 'duplo'}
GREY = 'A0A5A9'
_MAX_ID = 2**63 - 1
_PICTURE = 'You see the catalogue’s picture.'
# (bold words, the rest, the sentence that needs a stored picture by kind)
STATES = {
    'no_colour': ('The catalogue knows no colour for this part.', 'It is shown in grey.', {}),
    'no_library': ('The 3D shapes are not on your server yet.',
                   'They come from the LDraw parts library: about 140 MB to download, about 620 MB on the disk.', {}),
    'none': ('LDraw.org has no 3D shape for this part.', '', {'own': _PICTURE, 'plain': _PICTURE}),
    'plain': ('The plain part, without its print.', 'LDraw.org has no shape with this print.', {}),
    'making': ('', 'Making the 3D shape. This takes a moment, the first time only.', {}),
    'busy': ('Still busy.', 'Another shape or model is being made.', {}),
    'failed': ('The 3D shape could not be made.', '', {'own': _PICTURE, 'plain': _PICTURE}),
    'no_webgl': ('This browser cannot show 3D.', '', {'own': 'You see the catalogue’s picture in the chosen colour.', 'plain': _PICTURE}),
    'unavailable': ('The 3D shape is not ready on this server.', '', {'own': _PICTURE, 'plain': _PICTURE}),
    'noscript': ('', 'The 3D view needs JavaScript.', {'own': _PICTURE, 'plain': _PICTURE}),
}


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


def _query(state, **changes):
    """The canonical arguments: only what differs from the default, always in the same order."""
    wanted = {**state, **changes}
    defaults = (('q', ''), ('node', ''), ('prints', False), ('every_colour', False), ('exact', False), ('unfinished', False), ('sizes', False),
                ('from', 0), ('show', PAGE))
    query = {}
    for name, default in defaults:
        value = wanted[name]
        if value != default:
            query[name] = 'all' if name == 'sizes' else '1' if value is True else value
    return query


def _address(state, **changes):
    return url_for('web.bw_parts3d', **_query(state, **changes))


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


def _colour(name):
    """`(id, rgb, is_trans)` of the one colour of a search; None when it cannot be read."""
    try:
        with open_collection(read_only=True) as db:
            row = db.execute('SELECT id, rgb, is_trans FROM main.color WHERE name=?', (name,)).fetchone()
            if row is None and has_catalogue(db):
                row = db.execute('SELECT id, rgb, is_trans FROM catalogue.color WHERE name=?', (name,)).fetchone()
    except (sqlite3.Error, OSError, ValueError):
        logger.warning('No colour id for the 3D parts page', exc_info=True)
        return None
    return row


def _link_tiles(page, state):
    """Each tile leads to the part in 3D, with the colour of the search when it has exactly one."""
    tiles = page['tiles'] + page['near']
    names = page.get('colours') or []
    found = _colour(names[0]) if tiles and len(names) == 1 and not state['every_colour'] else None
    colour = found[0] if found else None
    if found and re.fullmatch('[0-9A-Fa-f]{6}', found[1] or ''):
        page['rgb'], page['transparent'] = found[1], bool(found[2])
    for tile in tiles:
        tile['href'] = url_for('web.bw_parts3d_one', item_id=tile['item_id'], **_query(state), **({} if colour is None else {'colour': colour}))


def _draw_tiles(tiles):
    """What the script needs to draw the tiles without a stored picture from the part's shape; nothing without the LDraw library."""
    blank = [t for t in tiles if not t['image']]
    if not blank:
        return
    try:
        with open_collection(read_only=True) as db:
            library = model_convert.library(db)
            if library is None:
                return
            ready = part_shape.ready_folders(db, [t['item_id'] for t in blank], library=library)
    except (sqlite3.Error, OSError, ValueError):
        logger.warning('No shapes for the tiles of the 3D parts page', exc_info=True)
        return
    read_only = _is_read_only()
    for tile in blank:
        if not read_only:
            tile['post_url'] = url_for('web.bw_parts3d_shape', item_id=tile['item_id'])
        if tile['item_id'] in ready:
            tile['shape_url'] = url_for('web.bw_parts3d_file', item_id=tile['item_id'], v=ready[tile['item_id']])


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
        return part_search.search(path, state['q'], prints=state['prints'], colour=not state['every_colour'], within=target, limit=state['show'],
                                  offset=offset, correct=not state['exact'], finished=not state['unfinished'])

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
    page['lacks'] = bool(missing) or total == 0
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
        return no_store(redirect(_link(state, prints=toggle == '1')))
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
    _link_tiles(page, state)
    _draw_tiles(page['tiles'] + page['near'])
    page.update(q=state['q'], node=state['node'], prints=state['prints'], every_colour=state['every_colour'], address=_address(state),
                clear_href=_link(state, q='', exact=False, unfinished=False, every_colour=False),
                groups_href=_link(state, q='', node='', sizes=False, exact=False, unfinished=False, every_colour=False),
                spotter_href=url_for('web.bw_inventory'), admin_href=None if _is_read_only() else url_for('web.bw_admin', page='catalogue'))
    if request.args.get('fragment') == '1':
        return no_store(make_response(render_template('web/toni/web/_bw_parts3d_region.html', p3d=page).strip()))
    page['licence_url'] = _LICENCE_URLS.get('CC BY 4.0')
    if _is_read_only():
        return render_no_store('web/toni/web/bw_parts3d.html', p3d=page)
    page['csrf'] = bw_add_token()
    page['missed_url'] = url_for('web.bw_parts3d_missed')
    return render_no_store('web/toni/web/bw_parts3d.html', p3d=page)


@web_page.post('/workbench/3d-parts/missed')
@login_required
def bw_parts3d_missed():
    """Keep a search in 3D parts where no part has every word."""
    if _is_read_only():
        abort(403)
    _same_origin()
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    bw_add_csrf({'csrf_token': request.headers.get('X-CSRF-Token') or body.get('csrf_token', '')})
    q = body.get('q')
    if not part_misses.writable(q) or not q.strip():
        abort(400)
    response = jsonify(kept=part_misses.keep(brickwork_path(), q))
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/manage/part-searches')
@login_required
def bw_parts3d_searches():
    """Searches in 3D parts where no part has every word."""
    rows = part_misses.listing(brickwork_path())
    return render_no_store('web/toni/web/bw_part_searches.html', title='Searches without a hit', rows=rows, can_edit=not _is_read_only(),
                           csrf_token=bw_add_token(), short_stamp=short_stamp, most=part_misses.MOST,
                           back_href=url_for('web.bw_tools'), back_label='Tools & Admin')


@web_page.post('/manage/part-searches')
@login_required
def bw_parts3d_searches_clear():
    """Clear the saved searches without a hit."""
    if _is_read_only():
        abort(403)
    _guard()
    if not part_misses.clear(brickwork_path()):
        flash('The list could not be cleared: the server could not change its file.', 'warning')
    return redirect(url_for('web.bw_parts3d_searches'), code=303)


# --- one part in 3D ---------------------------------------------------------------------------------------------

def _part(db, item_id):
    """The catalogue's words for the item when it is a part, else None."""
    try:
        found = add.lookup(db, item_id)
    except ValueError:
        return None
    found = dict(found or {})
    return found if found.get('kind') == 'part' else None


def _number_and_category(db, item_id, found):
    number = category = None
    if has_catalogue(db):
        row = db.execute("SELECT i.born_key, c.name FROM catalogue.item i LEFT JOIN catalogue.part_category c ON c.id=i.category_id "
                         "WHERE i.id=? AND i.born_namespace='parts'", (item_id,)).fetchone()
        if row:
            number, category = row
    number = number or found.get('number') or found.get('number_text') or found.get('item_no') or ''
    return number, category or found.get('category')


def _pictures(db, item_id, colour_ids):
    """`{colour id: picture}` in one read; None is the part's stored picture without colour, used where a colour has none of its own."""
    rows = [dict(item_id=item_id, kind='part', color_id=c) for c in [None, *colour_ids]]
    try:
        images = {r['color_id']: r.get('image') for r in add.decorate_rows(db, rows) or rows}
    except (sqlite3.Error, OSError, ValueError):
        logger.warning('No pictures for the 3D page of part %s', item_id, exc_info=True)
        images = {}
    plain = images.get(None)
    return {c: images.get(c) or plain for c in [None, *colour_ids]}


def _sentence(key, picture):
    bold, rest, seen = STATES[key]
    kind = picture if picture in ('own', 'plain') else ('plain' if picture else '')
    return bold, ' '.join(t for t in (rest, seen.get(kind, '')) if t)


def _colour_sentence(colour):
    owned = colour['owned']
    text = f'You have {owned:,}.' if owned else 'You have none.'
    if not colour['in_catalogue']:
        return text + ' The catalogue does not know this part in this colour.'
    places = list(dict.fromkeys(r.get('storage') or r.get('lot') for r in colour['rows'] if r.get('storage') or r.get('lot')))
    if owned and places:
        where = f'{len(places):,} places' if len(places) > 2 else ' and '.join(places)
        text = f'You have {owned:,}, loose in {where}.'
    return text


def _shown_colour(colours, wanted):
    by_id = next((c for c in colours if c['color_id'] == wanted), None)
    if by_id:
        return by_id
    owned = [c for c in colours if c['owned']]
    if owned:
        return max(owned, key=lambda c: c['owned'])
    return next((c for c in colours if c['name'] == 'Light Bluish Gray'), colours[0] if colours else None)


def _way_back(state, item_id):
    """`(words, address)` of the way back to where the part was opened."""
    if state['q']:
        return 'Back to the results', f'{_address(state)}#p-{item_id}'
    if state['node']:
        found = part_tree.groups(brickwork_path(), prints=state['prints'])
        group, category = _place(found['groups'], state['node']) if found['state'] == 'ready' else (None, None)
        if group is None:
            return 'Back to the groups', _link(state, node='', sizes=False)
        return f'Back to {(category or group)["name"]}', _address(state)
    return 'Back to 3D parts', _address(state)


def _shape_credit(credit):
    if credit is None:
        return None
    author = re.sub(r'\s+\[[^\[\]]+\]$', '', (credit['author'] or '').strip()) or 'Unknown'
    licence = credit['licence']
    url = _LICENCE_URLS.get(licence)
    if licence and 'CC0' in licence:
        licence, url = 'CC0', _CC0_URL
    return {'author': author, 'licence': licence or 'no licence given', 'licence_url': url}


def _file_url(item_id, found):
    """The address of a ready shape; `v` is the name of its store folder."""
    if found['state'] != 'ready':
        return None
    return url_for('web.bw_parts3d_file', item_id=item_id, v=Path(found['file']).parent.name)


@web_page.get('/workbench/3d-parts/part/<int:item_id>')
@login_required
def bw_parts3d_one(item_id):
    """One part in 3D. It converts nothing: the script asks for the shape."""
    if item_id > _MAX_ID:
        abort(404)
    state, wanted, read_only = _state(), _number('colour'), _is_read_only()
    with open_collection(read_only=True) as db:
        moved = db.execute('SELECT new_id FROM main.item_redirect WHERE old_id=?', (item_id,)).fetchone()
        if moved:
            return redirect(url_for('web.bw_parts3d_one', item_id=moved[0], **passthrough_args('item_id')), code=301)
        item = _part(db, item_id)
        if item is None:
            abort(404)
        number, category = _number_and_category(db, item_id, item)
        offered = part_inventory.offered_colours(db, item_id)
        images = _pictures(db, item_id, [c['color_id'] for c in offered])
        found = part_shape.state(db, item_id)
    back, back_href = _way_back(state, item_id)
    shown = _shown_colour(offered, wanted)
    plain = images.get(None)
    colours, current = [], None
    for c in offered:
        image = images.get(c['color_id'])
        kind = 'own' if image and image != plain else 'plain' if image else ''
        colour = dict(id=c['color_id'], name=c['name'], rgb=c['rgb'], transparent=c['is_trans'], owned=c['owned'], on=c is shown,
                      sentence=_colour_sentence(c), image=image, kind=kind,
                      href=url_for('web.bw_parts3d_one', item_id=item_id, **_query(state), colour=c['color_id']),
                      part_href=url_for('web.bw_collection_item', item_id=item_id, colour=c['color_id']))
        colours.append(colour)
        if colour['on']:
            current = colour
    picture = current['image'] if current else plain
    kind = current['kind'] if current else ('plain' if plain else '')
    visible = [] if colours else ['no_colour']
    if found['state'] in ('no_library', 'none', 'failed', 'unavailable'):
        visible.append(found['state'])
    elif found['state'] == 'ready' and found['shape'] == 'plain':
        visible.append('plain')
    part = dict(item_id=item_id, name=item.get('name') or number, number=number, line=' · '.join(t for t in (number, category) if t),
                back=back, back_href=back_href, colours=colours, current=current, picture=picture, kind=kind,
                owned_first=next((c['owned'] for c in colours if c['owned']), 0),
                part_href=current['part_href'] if current else url_for('web.bw_collection_item', item_id=item_id),
                state=found['state'], shape=found['shape'], url=_file_url(item_id, found), credit=_shape_credit(found['credit']),
                says={key: _sentence(key, kind) for key in STATES}, states=STATES, visible=visible, grey=GREY,
                post_url=None if read_only else url_for('web.bw_parts3d_shape', item_id=item_id),
                library_href=None if read_only else url_for('web.bw_admin', page='catalogue'))
    return render_no_store('web/toni/web/bw_parts3d_one.html', part=part, csrf_token=bw_add_token())


@web_page.post('/workbench/3d-parts/part/<int:item_id>/shape')
@login_required
def bw_parts3d_shape(item_id):
    """Make the shape of a part, or say where it stands. The connection is read-only, so no write lock is held while converting."""
    if item_id > _MAX_ID:
        abort(404)
    if _is_read_only():
        abort(403)
    _same_origin()
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    bw_add_csrf({'csrf_token': request.headers.get('X-CSRF-Token') or body.get('csrf_token', '')})
    with open_collection(read_only=True) as db:
        if _part(db, item_id) is None:
            abort(404)
        found = part_shape.state(db, item_id) if body.get('own') is True else None
        if found and found['shape'] == 'plain':                  # a tile wants the part's own shape only
            found = {**found, 'state': 'none'}
        else:
            found = part_shape.convert(db, item_id, retry=body.get('retry') is True)
        if found['state'] == 'ready':
            key = 'plain' if found['shape'] == 'plain' else None
        else:
            key = {'busy': 'making', 'not_made': None}.get(found['state'], found['state'])
        picture = False
        if key:
            picture = any(_pictures(db, item_id, [c['color_id'] for c in part_inventory.offered_colours(db, item_id)]).values())
    message = ' '.join(t for t in _sentence(key, picture) if t) if key else ''
    response = jsonify(state=found['state'], shape=found['shape'], number=found['number'], credit=_shape_credit(found['credit']),
                       url=_file_url(item_id, found), message=message)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/workbench/3d-parts/part/<int:item_id>/shape.glb')
@login_required
def bw_parts3d_file(item_id):
    """Serve a ready shape (gzip when accepted). The file is the one `state` names, never one from the address."""
    if item_id > _MAX_ID:
        abort(404)
    with open_collection(read_only=True) as db:
        found = part_shape.state(db, item_id)
        root = Path(media_root(db)).resolve()
    if found['state'] != 'ready':
        abort(404)
    target, gz = (root / found['file']).resolve(), (root / found['gz']).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        abort(404)
    use_gzip = request.accept_encodings.quality('gzip') > 0 and gz.is_relative_to(root) and gz.is_file()

    response = send_file(gz if use_gzip else target, mimetype='model/gltf-binary', conditional=False)
    if use_gzip:
        response.headers['Content-Encoding'] = 'gzip'
    else:
        response.headers.pop('Content-Encoding', None)
    response.vary.add('Accept-Encoding')
    version = Path(found['file']).parent.name
    response.set_etag(version)
    current = request.args.get('v') == version
    response.headers['Cache-Control'] = 'private, max-age=31536000, immutable' if current else 'private, no-cache'
    return response
