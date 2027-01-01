"""Shared local browser shell and v3 navigation."""
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import request, url_for
from jinja2.ext import InternationalizationExtension
from urllib.parse import urlsplit
from markupsafe import Markup, escape

from ..core.list_records import payload as bw_collection_records
from ..core import collection_prices, language
from .formatting import short_age as bw_age
from .formatting import local_time, money, short_date, short_stamp, source_label, source_line, missing_counts, plural, difference, nowrap_tail, part_name, ratio

ROOT = Path(__file__).resolve().parents[2]
PREFIX = 'web/toni/'


def lot_total(rows):
    """How many distinct lots the rows name: their `lots` flattened, 'null' left out, distinct as Jinja's `unique` counts (strings
    without regard to case). Linear; the template's `sum(start=[])` of the same lists copied the growing list once per row."""
    seen = set()
    for row in rows:
        for lot in row['lots']:
            if lot != 'null':
                seen.add(lot.lower() if isinstance(lot, str) else lot)
    return len(seen)


def bw_price_order(prices):
    return sorted(prices, key=lambda p: {'used': 0, 'new': 1}.get(p.get('condition'), 2))


class _Translations(InternationalizationExtension):
    """Jinja's i18n extension without `{% trans %}`, which marks the translated text as safe HTML."""

    def parse(self, parser):
        parser.fail("{% trans %} is not used, it marks a translation as safe HTML. Write {{ _('…') }} or {{ ngettext(…) }} (ADR 0069).",
                    parser.stream.current.lineno)


def translations(env):
    """Give a Jinja environment `_`, `gettext` and `ngettext`; the app and the tests' own environments share this."""
    env.add_extension(_Translations)
    # newstyle would wrap each translation in Markup, so HTML in a catalogue would reach the page.
    env.install_gettext_callables(language.gettext, language.ngettext, newstyle=False)
    env.globals['_'] = language.gettext
    return env


def install(app):
    app.extensions['web_ui'] = {'mode': 'toni'}
    env = translations(app.jinja_env)

    def toni_template(name):
        return PREFIX + name.removeprefix(PREFIX)

    def inline_icon(path):
        # Preserve provenance in the asset, without repeating its binary metadata
        # in every rail, tab and button in the HTML response.
        source = re.sub(r'<metadata>.*?</metadata>', '', path.read_text(), flags=re.S)
        return Markup(source.replace(' xmlns="http://www.w3.org/2000/svg"', '').replace(
            '<svg ', '<svg class="icon" aria-hidden="true" focusable="false" ', 1))

    def plain_day(value):
        """True for an empty value or a real `yyyy-mm-dd` day: what a date picker can show and send back unchanged."""
        if not value:
            return True
        try:
            return len(value) == 10 and datetime.strptime(value, '%Y-%m-%d').date().isoformat() == value
        except (TypeError, ValueError):
            return False

    env.tests['plain_day'] = plain_day
    icons = {p.stem: inline_icon(p) for p in (ROOT / 'static/web/toni/icons').glob('*.svg')}
    icons.update({p.stem: inline_icon(p) for p in (ROOT / 'static/brickwork/icons-ui').glob('*.svg')
                  if p.stem != 'sprite'})
    mapping = json.loads((ROOT / 'static/web/toni/icon-aliases.json').read_text())

    def icon(name):
        return icons.get(mapping.get(name, name), '')

    # Same-host links become relative; outbound links (Rebrickable, BrickLink) and content images
    # keep their real URLs. The offline rule covers what the shell loads (styles, scripts, fonts),
    # not where a user may navigate (review change 2026-10-05: no signed redirect indirection).
    def local_link(url):
        if not url:
            return ''
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https') and parsed.netloc == request.host:
            return parsed.path + ('?' + parsed.query if parsed.query else '') + ('#' + parsed.fragment if parsed.fragment else '')
        return url

    def local_asset(url):
        # Content images keep their real URL, local or remote (USE_REMOTE_IMAGES), as upstream
        # shows them; the offline rule covers the shell's own styles, scripts and fonts only.
        return local_link(url)

    def date_value(value):
        # Individual items/lots store UNIX timestamps; set forms already supply
        # yyyy/mm/dd. Use the upstream writers' local datetime convention.
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value).strftime('%Y/%m/%d')
        return value or ''

    from ..core.collection import defects
    from .setup_state import key_missing

    def picture_attrs(image_id, sizes='160px'):
        # Thumbnail src/srcset/sizes plus the original for the lightbox (images.js reads data-full).
        from flask import url_for
        base = url_for('web.bw_image', image_id=image_id)
        return Markup(f'src="{base}?w=320" srcset="{base}?w=320 320w, {base}?w=640 640w" '
                      f'sizes="{escape(sizes)}" data-full="{base}"')

    hero_sizes = '(max-width: 700px) 100vw, 480px'                    # the large picture of a detail page

    def picture_preload(image_id):
        # For the head of a detail page: its large picture stands behind the whole part list, so the browser would find it last (#1778).
        # Without the priority the picture waits behind all style sheets.
        from flask import url_for
        base = url_for('web.bw_image', image_id=image_id)
        return Markup(f'<link rel="preload" as="image" fetchpriority="high" href="{base}?w=320" imagesrcset="{base}?w=320 320w, {base}?w=640 640w" '
                      f'imagesizes="{escape(hero_sizes)}">')

    env.globals.update(bw_picture_attrs=picture_attrs, bw_picture_preload=picture_preload, bw_hero_sizes=hero_sizes, bw_price_order=bw_price_order, bw_age=bw_age, bw_defects=defects, toni_template=toni_template, toni_icon=icon, bw_static=bw_static, bw_noun=bw_noun,
                       toni_link=local_link, toni_date=date_value, toni_asset=local_asset, toni_json=json.loads,
                       toni_ratio=ratio, toni_difference=difference, toni_nowrap_tail=nowrap_tail, toni_part_name=part_name, toni_money=money, toni_short_date=short_date, toni_local_time=local_time, toni_stamp=short_stamp,
                       toni_source=source_label, toni_source_line=source_line,
                       toni_missing=missing_counts, toni_plural=plural, bw_key_missing=key_missing,
                       bw_legacy_label=collection_prices.LEGACY_LABEL)
    def shell_context():
        groups = navigation()
        active = next((name for name, links in groups if any(link['active'] for link in links)), 'Manage')
        return dict(toni_navigation=groups, toni_active_group=active)

    app.context_processor(shell_context)


# The nouns of a collection list, the same as singularNoun and listNoun in static/web/toni/bw-collection.js,
# so the page reads the same before and after the script runs.
_LIST_NOUNS = {'S': ('set', 'sets'), 'M': ('minifigure', 'minifigures'), 'P': ('part', 'parts'), 'I': ('booklet', 'booklets'),
               'O': ('box', 'boxes'), 'G': ('gear', 'gear'), 'B': ('book', 'books'), 'C': ('catalog', 'catalogs'),
               '?': ('item', 'unresolved items'), 'wish': ('wish', 'wishes')}


def bw_noun(kind, count):
    one, many = _LIST_NOUNS.get(kind, ('result', 'results'))
    return one if count == 1 else many


def bw_static(filename):
    """Version Brick Work assets using the deployed file's nanosecond mtime."""
    from flask import current_app
    try:
        version = (Path(current_app.static_folder) / filename).stat().st_mtime_ns
    except FileNotFoundError:
        return url_for('static', filename=filename)
    return url_for('static', filename=filename, v=str(version))



def _links(definitions):
    """Keep configured visibility and upstream permissions on every deep link."""
    from flask import current_app
    links = []
    for title, endpoint, icon, flags, args in definitions:
        if any(current_app.config.get(flag, False) for flag in flags):
            continue
        links.append(dict(title=title, endpoint=endpoint, url=url_for(endpoint, **args), icon=icon,
                          active=request.endpoint == endpoint))
    return links


def passthrough_args(*route_params):
    """The request's query arguments, safe to hand to url_for(**args) (#68).

    url_for treats _external, _anchor, _method and _scheme as instructions and route parameters as the
    path, so a query argument of that name answered 500 or built a link to another host.
    """
    from flask import request
    return {k: v for k, v in request.args.to_dict(flat=False).items() if not k.startswith('_') and k not in route_params}


# The Workbench workflows the jump search lists by name. The old names stay as aliases so that a user who knows "Matcher" or "Part Picker"
# still finds the page (#204); the URLs, routes and endpoints keep their old names.
WORKFLOW_PAGES = (   # the Workbench rail's order (design R-01, #731)
    ('Sync', 'web.bw_sync_hub', ()),
    ('Set Inspector', 'web.bw_check_parts', ('Check Set Parts',)),
    ('Part Spotter', 'web.bw_inventory', ('Part to Inventory',)),
    ('3D parts', 'web.bw_parts3d', ()),
    ('Lot Sorter', 'web.bw_lot_sorter', ()),
    ('Part Runner', 'web.bw_picker', ('Part Picker',)),
    ('Matchmaker', 'web.bw_matcher', ('Matcher',)),
    ('Build Scout', 'web.bw_build_scout', ()),
)


def workflow_matches(query):
    """Jump-search rows for the Workbench workflows: the query (three characters at least) starts a word of the name or of a former name."""
    needle = ' '.join(query.casefold().split())
    if len(needle) < 3:
        return []

    def starts_a_word(name):
        return f' {needle}' in f' {name.casefold()}'
    rows = []
    for title, endpoint, aliases in WORKFLOW_PAGES:
        former = next((alias for alias in aliases if starts_a_word(alias)), None)
        if starts_a_word(title) or former:
            rows.append(dict(kind='page', number=title, name=title, type_label='Workbench', url=url_for(endpoint),
                             note=f'Was {former}' if former and not starts_a_word(title) else 'Workbench'))
    return rows


_SYNC_ENDPOINTS = ('web.bw_sync_hub', 'web.bw_sync', 'web.bw_sync_site', 'web.bw_sync_link', 'web.bw_sync_plan', 'web.bw_sync_write',
                   'web.bw_import_page', 'web.bw_import_file', 'web.bw_import_choose', 'web.bw_import_preview', 'web.bw_import_run',
                   'web.bw_import_result', 'web.bw_import_undo_run', 'web.bw_export_page', 'web.bw_export_choose', 'web.bw_export_preview',
                   'web.bw_export_result', 'web.bw_export_file')
_NAV_EXACT = {
    **{endpoint: 'Order missing parts' for endpoint in ('web.bw_planning_order', 'web.bw_planning_order_file')},
    **{endpoint: 'Sets' for endpoint in ('web.bw_sets', 'index.index')},
    'web.bw_lot_sorter': 'Lot Sorter',
    **{endpoint: 'Lot Sorter' for endpoint in ('web.bw_collection_lot', 'web.bw_lot_sticker', 'web.bw_pull_list', 'web.bw_pull_confirm')},
    'web.bw_collection_places': 'Storage',
    # What is this? identifies by photo too (#142)
    **{endpoint: 'Part Spotter' for endpoint in ('web.bw_inventory', 'web.bw_what_is_this')},
    **{endpoint: 'Set Inspector' for endpoint in ('web.bw_check_parts', 'web.bw_check_copy', 'web.bw_check_write')},
    'web.bw_picker': 'Part Runner',
    'web.bw_matcher': 'Matchmaker',
    **{endpoint: 'Build Scout' for endpoint in ('web.bw_build_scout', 'web.bw_build_scout_set')},
    **{endpoint: 'Tools & Admin' for endpoint in ('web.bw_parts3d_searches', 'web.bw_parts3d_searches_clear')},
    **{endpoint: 'Tools & Admin' for endpoint in ('web.bw_sign_in', 'web.bw_sign_in_change', 'web.bw_second_factor_start',
                                                  'web.bw_second_factor_set_up', 'web.bw_second_factor_turn_on',
                                                  'web.bw_sign_out_everywhere', 'web.bw_confirm', 'web.bw_confirm_check')},
    **{endpoint: 'Sync' for endpoint in _SYNC_ENDPOINTS},
}
_NAV_PREFIXES = (
    ('web.bw_collection_wish', 'Wishlist'),
    ('web.bw_add', 'Add'),
    ('web.bw_custom_set', 'Add'),
    ('web.bw_custom_version', 'Sets'),
    ('web.bw_order', 'Orders'),
    ('web.bw_storage', 'Storage'),
    ('web.bw_parts3d', '3D parts'),
    (('web.bw_sync_rb_', 'web.bw_sync_bs_', 'web.bw_sync_bo_', 'web.bw_sync_bl_'), 'Sync'),
)
_NAV_PLANNING = {'wishlist': 'Wishlist', 'prices': 'Prices', 'complete-sets': 'Complete sets'}
_NAV_KINDS = {'S': 'Sets', 'M': 'Minifigures', 'P': 'Parts', 'I': 'Instructions', 'O': 'Boxes', 'G': 'Gear', 'B': 'Books', 'C': 'Catalogs'}


def _admin_current(view_args):
    return 'Appearance' if view_args.get('page') == 'appearance' else None


def _planning_current(view_args):
    return _NAV_PLANNING.get(view_args.get('screen'), 'Wishlist')


def _collection_current(view_args):
    from flask import g
    letter = view_args.get('kind') or g.get('bw_nav_type') or 'S'
    return _NAV_KINDS.get(letter.upper(), 'Sets')


_NAV_DYNAMIC = {'web.bw_admin': _admin_current, 'web.bw_planning': _planning_current,
                'web.bw_collection': _collection_current, 'web.bw_collection_item': _collection_current,
                'web.bw_model_full_view': _collection_current}


def _current(endpoint, view_args):
    """The rail title of the page: a handler for the dynamic endpoints, the exact table, the prefix rules, then Tools & Admin."""
    handler = _NAV_DYNAMIC.get(endpoint)
    title = handler(view_args) if handler else None
    if title:
        return title
    if endpoint in _NAV_EXACT:
        return _NAV_EXACT[endpoint]
    for prefix, title in _NAV_PREFIXES:
        if endpoint.startswith(prefix):
            return title
    return 'Tools & Admin'


def navigation():
    # new branches go into the _current helpers above, not back into this body
    groups = [
        ('Collection', [
            ('Sets', 'web.bw_sets', 'sets', ('HIDE_ALL_SETS',), {}),
            ('Minifigures', 'web.bw_collection', 'minifig', ('HIDE_ALL_MINIFIGURES',), {'kind':'M'}),
            ('Parts', 'web.bw_collection', 'parts', ('HIDE_ALL_PARTS',), {'kind':'P'}),
            ('Instructions', 'web.bw_collection', 'instr', (), {'kind':'I'}),
            ('Boxes', 'web.bw_collection', 'box', (), {'kind':'O'})]),
        ('Workbench', [
            ('Sync', 'web.bw_sync_hub', 'match', (), {}),
            ('Part Spotter', 'web.bw_inventory', 'scan', (), {}),
            ('3D parts', 'web.bw_parts3d', 'box', (), {}),
            ('Lot Sorter', 'web.bw_lot_sorter', 'lot-sorter', (), {}),
            ('Part Runner', 'web.bw_picker', 'pick', (), {}),
            ('Matchmaker', 'web.bw_matcher', 'match', (), {}),
            ('Build Scout', 'web.bw_build_scout', 'scout', (), {}),
            ('Orders', 'web.bw_orders', 'orders', (), {}),
            ('Storage', 'web.bw_storages', 'storage', ('HIDE_ALL_STORAGES',), {})]),
        ('Planning', [
            ('Wishlist', 'web.bw_planning', 'wish', ('HIDE_WISHES',), {'screen':'wishlist'}),
            ('Prices', 'web.bw_planning', 'price', (), {'screen':'prices'}),
            ('Complete sets', 'web.bw_planning', 'done', ('HIDE_ALL_PROBLEMS_PARTS',), {'screen':'complete-sets'}),
            ('Order missing parts', 'web.bw_planning_order', 'cart', (), {})]),
        ('Manage', [
            ('Add', 'web.bw_add', 'add', ('HIDE_ADD_SET',), {}),
            ('Tools & Admin', 'web.bw_tools', 'tools', (), {}),
            ('Appearance', 'web.bw_admin', 'sun', (), {'page': 'appearance'})])]   # the theme switch is a page of Manage (#492; it was a button in the rail)
    current = _current(request.endpoint or '', request.view_args or {})
    from .auth import LoginManager
    # Nothing about the collection shows before login (#66).
    counts = navigation_counts() if LoginManager.is_authenticated() else {}
    from flask import current_app
    # Gear, Books and Catalogs show once the collection holds one, and on their own page while it is open even when empty (#171, Q3 a),
    # each with its own icon (#153).
    for title,kind,icon in [('Gear','G','gear'),('Books','B','book'),('Catalogs','C','catalog')]:
        if counts.get(title) or current == title:
            groups[0][1].append((title,'web.bw_collection',icon,(),{'kind':kind}))
    result = []
    for group, definitions in groups:
        links = _links(definitions)
        if group == 'Workbench' and not current_app.config.get('HIDE_ALL_SETS'):
            # after Sync and before Part Spotter (design R-01, #731)
            at = 1 if links and links[0]['title'] == 'Sync' else 0
            links.insert(at, dict(title='Set Inspector', endpoint='web.bw_check_parts',
                                url=url_for('web.bw_check_parts'), icon='check'))
        for link in links:
            link['count'] = counts.get(link['title'])
            link['active'] = link['title'] == current
        if links:
            result.append((group, links))
    return result


def navigation_counts():
    """One read-only query, no BrickSQL setup, migration, fetch or cache writer.

    Missing/unavailable databases are normal on system-error pages. Keep the
    shell renderable there and omit counts rather than inventing zeroes.
    """
    from flask import g
    if hasattr(g, '_toni_nav_counts'):
        return g._toni_nav_counts
    counts = {}
    from .admin_ops import brickwork_path
    from .admin_ops import open_collection
    path = brickwork_path()
    if path.is_file():
        try:
            with open_collection(read_only=True) as db:
                counts = dict(db.execute("""SELECT 'Sets',count(DISTINCT item_id) FROM copy WHERE archived_at IS NULL
                    UNION ALL SELECT CASE kind WHEN 'minifigure' THEN 'Minifigures' WHEN 'part' THEN 'Parts'
                    WHEN 'instructions' THEN 'Instructions' WHEN 'box' THEN 'Boxes' END,sum(quantity)
                    FROM stock WHERE archived_at IS NULL AND kind IN ('minifigure','part','instructions','box') GROUP BY kind
                    UNION ALL SELECT CASE kind WHEN 'gear' THEN 'Gear' WHEN 'book' THEN 'Books' WHEN 'catalog' THEN 'Catalogs' END,count(DISTINCT item_id)
                    FROM stock WHERE archived_at IS NULL AND kind IN ('gear','book','catalog') GROUP BY kind
                    UNION ALL SELECT 'Wishlist',count(*) FROM wish WHERE archived_at IS NULL"""))
        except (sqlite3.Error, OSError, ValueError):
            pass
    g._toni_nav_counts = counts
    return counts
