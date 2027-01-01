"""Duplicate sets (#2053): the list of sets with two or more live copies, and "keep both".

The rules are `core/duplicates.py`'s, so the API, the MCP and the screens agree on what a duplicate is and when a kept set comes back."""
from ..core import duplicates as core_duplicates
from . import route
from .items import for_write
from .read import arguments, bodies, flag, page, reading, record
from .writes import Done, write


def copy_body(copy):
    """Every field is named, so that a field the core adds (the raw `kept_copies` mark) never reaches an answer by itself."""
    return {'id': copy['id'], 'label': copy['label'], 'build_state': copy['build_state'], 'parts_check': copy['parts_check'],
            'condition': copy['condition'], 'storage_id': copy['storage_id'], 'storage_name': copy['storage_name'],
            'purchase_location_id': copy['place_id'], 'purchase_location_name': copy['place_name'],       # the names of the Copy body
            'purchase_price': copy['purchase_price'], 'purchase_currency': copy['purchase_currency'], 'purchase_date': copy['purchase_date'],
            'note': copy['note'], 'created_at': copy['created_at']}


@route('/duplicates')
@reading
def get_duplicates(db):
    """The sets by name, then number; item bodies are built for the page only. The cursor holds the name, never a place in the list: a set
    kept between two pages leaves the list, and a place would then skip the next one."""
    args = arguments()
    include_kept = flag(args, 'include_kept')
    found = core_duplicates.find(db, include_kept=include_kept)
    records = [record(s['item_id'], s['number'] or '', name=s['name'] or '', row=s) for s in found]

    def build(chosen):
        rows = [r['row'] for r in chosen]
        book = bodies(db, items=[s['item_id'] for s in rows])
        return [{'item': book.item(s['item_id']), 'live_copies': s['live_copies'], 'kept': s['kept'],
                 'copies': [copy_body(c) for c in s['copies']]} for s in rows]
    return page(records, args, default_sort='name', build=build)


@route('/duplicates/<id>/keep', 'POST')
@write
def post_duplicates_by_id_keep(db, body, id):
    """Keep every live copy. A set that is kept already and a dry run write nothing, so they name no event."""
    item_id = for_write(db, id)
    preview = body.get('dry_run') is True
    done = core_duplicates.keep(db, item_id, dry_run=preview)
    return Done({'item': bodies(db, items=[item_id]).item(item_id), 'live_copies': done['live_copies'], 'changed': done['changed'],
                 'dry_run': preview}, event=done['event_id'])
