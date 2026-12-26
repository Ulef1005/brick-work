"""Instruction files (M.11b, issue #113): the PDFs attached to sets and the coverage of the booklet identities.

A PDF belongs to a set (the store allows no other item); a booklet shares the files of the set with its number (`collection.instruction_files`,
`admin.instruction_overview`). The list serves every file record; `coverage` counts the booklet identities and how many have a file."""
from flask import g, send_file

from ..core import admin, errors
from ..core.custom_items import readable_sql
from ..core.media import media_root
from . import route
from .items import known_kind, live
from .read import (also, arguments, bodies, flag, identity_filter, integer_id, narrow, page, reading, record, respond)

SELECT = '''SELECT f.*, i.name, i.kind FROM main.instruction_file f JOIN main.item i ON i.id=f.item_id'''


def on_disk(root, row):
    target = (root / row['path']).resolve()
    return target.is_relative_to(root / 'data/instructions') and target.is_file()


def file_body(book, root, r):
    present = not r['archived_at'] and on_disk(root, r)
    return {'archived_at': r['archived_at'], 'id': r['id'], 'item': book.item(r['item_id']), 'name': r['name'], 'label': r['label'], 'added_at': r['added_at'],
            'content_url': f"/api/v2/instruction-files/{r['id']}/content" if present else None}


@route('/instruction-files')
@reading
def get_instruction_files(db):
    args = arguments()
    wanted = flag(args, 'has_file')
    kind = args.get('kind') or None
    known_kind(kind)
    items, color = identity_filter(db, args)
    root = media_root(db)
    files = db.execute(f"{SELECT} WHERE {readable_sql('instruction_file', 'f', g.api_identity)} ORDER BY f.id").fetchall()
    book = bodies(db, items=[r['item_id'] for r in files])
    records = []
    for r in files:
        body = book.item(r['item_id'])
        records.append(record(r['id'], (body['rebrickable'] or {}).get('key') or '', also=also(body), name=r['name'], kind=r['kind'], archived_at=r['archived_at'],
                              has_file=on_disk(root, r), item_id=r['item_id'], color_id=None, _body=file_body(book, root, r)))
    records = narrow(records, items, color)
    if wanted is not None:
        records = [r for r in records if r['has_file'] == wanted]
    if kind:
        records = [r for r in records if r['kind'] == kind]
    overview = admin.instruction_overview(db)['coverage']
    return page(records, args, applied=('has_file', 'kind'), default_sort='index', coverage={'total': overview['total'], 'covered': overview['covered']})


def one(db, identifier):
    row = db.execute(f"{SELECT} WHERE f.id=? AND {readable_sql('instruction_file', 'f', g.api_identity)}",
                     (integer_id(identifier, 'instruction file'),)).fetchone()
    if row is None:
        raise errors.NotFound('No such instruction file')
    return row


@route('/instruction-files/<id>')
@reading
def get_instruction_files_by_id(db, id):
    arguments()
    row = one(db, id)
    return respond(file_body(bodies(db, items=[row['item_id']]), media_root(db), row))


@route('/instruction-files/<id>/content')
@reading
def get_instruction_files_by_id_content(db, id):
    arguments()
    row = one(db, id)
    root = media_root(db)
    if row['archived_at'] or not on_disk(root, row):
        raise errors.NotFound('No such instruction file')
    return send_file((root / row['path']).resolve(), mimetype='application/pdf', as_attachment=True, download_name='instructions.pdf')


from .writes import Done, item_of, write
from .jobs import job_list, queued
from ..core import instructions as discovery


@route('/instruction-files/fetch', 'POST')
@write
def post_instruction_files_fetch(db, body):
    via, actor = admin.origin()
    ids = [item_of(db, item) for item in body['items']]
    jobs = discovery.queue_find(db, ids, region=body.get('region'), via=via, actor=actor)
    return Done(job_list(db, jobs), status=202)


@route('/instruction-files/download', 'POST')
@write
def post_instruction_files_download(db, body):
    via, actor = admin.origin()
    return queued(db, discovery.queue_download(db, body['candidate_ids'], via=via, actor=actor))


@route('/items/<id>/instruction-links')
@reading
def get_items_by_id_instruction_links(db, id):
    """Where to download the set's instructions (#465, ADR 0035): links only, nothing is fetched. A booklet names its set."""
    args = arguments()
    item_id = live(db, id)
    try:
        found = discovery.links_for(db, item_id, args.get('region'))
    except errors.BrickWorkError:
        raise
    except ValueError as error:
        raise errors.ValidationFailed(str(error)) from None
    return respond(found)
