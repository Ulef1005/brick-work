"""One Brick Work admin CLI; services live in admin_ops."""
import argparse
from contextlib import contextmanager
import json
import logging
import sys

from flask import Flask

from .. import settings
from ..store4 import use_lock
from . import admin_ops

READ_OPERATIONS = set()
SETTING_KEYS = ('bricklink_region', 'bricklink_currency', 'incomplete_discount_pct', 'retail_country')


def build_parser():
    def parser(parent, name, operation=None, **kwargs):
        sub = parent.add_parser(name, **kwargs)
        sub.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                         help='print the service result as JSON')
        if operation:
            sub.set_defaults(operation=operation)
        return sub

    root = argparse.ArgumentParser(prog='brickwork', description=__doc__)
    root.add_argument('--json', action='store_true')
    commands = root.add_subparsers(required=True)
    mcp = parser(commands, 'mcp', 'mcp')
    mcp.add_argument('--transport', choices=('stdio', 'http'), default='stdio')
    mcp.add_argument('--in-process', action='store_true')
    mcp.add_argument('--api-url', default='http://127.0.0.1:3333/api/v2')
    mcp.add_argument('--token-file')
    mcp.add_argument('--allow-write', action='store_true')
    mcp.add_argument('--host', default='127.0.0.1')
    mcp.add_argument('--port', type=int, default=5000)
    token = parser(commands, 'token').add_subparsers(required=True)
    sub = parser(token, 'create', 'token_create')
    sub.add_argument('--name', required=True)
    sub.add_argument('--scope', default='read')
    sub.add_argument('--expires')
    parser(token, 'list', 'token_list')
    parser(token, 'revoke', 'token_revoke').add_argument('id')
    parser(commands, 'setup', 'setup').add_argument(
        '--if-missing', action='store_true', default=argparse.SUPPRESS,
        help='skip setup when the collection path already exists')
    parser(commands, 'check', 'brickwork_check')
    parser(commands, 'worker', 'jobs_worker')
    parser(commands, 'trim-prices', 'trim_prices', help='make stored BrickLink price replies smaller, after a backup (stop the app first)')
    move = parser(commands, 'move', help='make or check a move file: the whole collection in one zip').add_subparsers(required=True)
    sub = parser(move, 'export', 'move_export', help='write a move file, without API tokens and stored keys')
    sub.add_argument('--output', help='the file to write (must not exist)')
    parser(move, 'check', 'move_check', help='check a move file or a database; nothing is changed').add_argument('file')
    parser(move, 'take-in', 'move_take_in', help='take in the file in the folder restore (stop Brick Work first)')
    # The 3.3 -> 4.0 migration is store4's; this is the name the design gives it (`brickwork migrate4`, data-model-design 8.2).
    migrate4 = parser(commands, 'migrate4', 'migrate4')
    migrate4.add_argument('--in', dest='src', required=True, help='the 3.3 collection file (read-only; stop the 3.3 app or give a copy)')
    migrate4.add_argument('--catalogue', required=True, help='the catalogue.db the mint resolves against')
    migrate4.add_argument('--mappings', required=True, help='the mappings directory the catalogue was built with')
    migrate4.add_argument('--out', required=True, help='the 4.0 file to create (must not exist)')
    migrate4.add_argument('--report', required=True, help='the report folder (new or empty)')
    migrate4.add_argument('--pin', help='proof.json or summary.md of an earlier run to pin the catalogue and mappings to')
    catalogue = parser(commands, 'catalogue').add_subparsers(required=True)
    parser(catalogue, 'status', 'catalogue_status')
    sources = parser(catalogue, 'import').add_subparsers(required=True)
    bl = parser(sources, 'bricklink', 'catalogue_import_bricklink')
    bl.add_argument('--from', dest='directory', required=True)
    source_commands = parser(commands, 'sources').add_subparsers(required=True)
    parser(source_commands, 'status', 'sources_status')
    brickset_commands = parser(commands, 'brickset').add_subparsers(required=True)
    parser(brickset_commands, 'refresh', 'brickset_refresh').add_argument('sets', nargs='*')
    sub = parser(commands, 'import', 'import_item')
    sub.add_argument('item_type', choices=tuple('SPMGBCIO'))
    sub.add_argument('item_no')
    sub = parser(commands, 'import-bricktracker', 'import_bricktracker')
    sub.add_argument('source', nargs='?', help='BrickTracker app.db (opened read-only)')
    sub.add_argument('--plan-only', action='store_true', help='make the plan and stop')
    sub.add_argument('--apply', dest='plan_id', help='apply a stored plan')
    sub.add_argument('--decisions', help='JSON file mapping row keys to add or skip')
    sub = parser(commands, 'sync', 'sync_command')
    sub.add_argument('source', choices=('rebrickable', 'brickset'))
    sub.add_argument('action', choices=('status', 'lists', 'link', 'pull', 'send', 'connect', 'paste', 'remove', 'test'))
    sub.add_argument('--apply', dest='plan_id', help='apply a stored pull or send plan')
    sub.add_argument('--tick', action='append', help='a row key to tick (repeat); default: the suggested rows')
    sub.add_argument('--owned', type=int, action='append', help='link: an owned Rebrickable set list id (repeat)')
    sub.add_argument('--wishlist', type=int, help='link: the Rebrickable wishlist set list id')
    sub.add_argument('--send-to', type=int, help='link: the owned list that receives sends')
    sub.add_argument('--lost-parts', choices=('on', 'off'), help='link or pull: bring in the Rebrickable Lost Parts (remembered; on when never set)')
    sub.add_argument('--pick', action='append', help='pull --apply: SET_NUMBER=COPY_ID, the copy that takes the Lost Parts of a set with several copies (repeat)')
    sub.add_argument('--wish-list', help='link: the Brick Work wishlist id (default: default)')
    sub.add_argument('--username', help='connect: your username on the site (the password is asked for)')
    jobs = parser(commands, 'jobs', 'jobs_list')
    jobs.add_argument('--failed', action='store_true')
    job_commands = jobs.add_subparsers()
    sub = parser(job_commands, 'retry', 'jobs_retry')
    sub.add_argument('job', type=int)
    sub.add_argument('step', nargs='?')
    prices = parser(commands, 'prices').add_subparsers(required=True)
    parser(prices, 'refresh', 'prices_refresh').add_argument('set_num')
    settings = parser(commands, 'settings').add_subparsers(required=True)
    parser(settings, 'show', 'settings_show')
    sub = parser(settings, 'set', 'settings_set')
    from ..core.items import KINDS
    sub.add_argument('key', choices=SETTING_KEYS + ('source_priority', 'part_list_grouping', 'language', 'part_group_overrides', 'rebrickable_lost_parts_rule') + tuple('import_order:' + kind for kind in KINDS))
    sub.add_argument('value')
    wishes = parser(commands, 'wishlist').add_subparsers(required=True)
    parser(wishes, 'list', 'wishlist_list').add_argument('--archived', action='store_true')
    parser(wishes, 'create', 'wishlist_create').add_argument('name')
    sub = parser(wishes, 'rename', 'wishlist_rename'); sub.add_argument('list'); sub.add_argument('name')
    for action in ('archive','restore'):
        parser(wishes, action, 'wishlist_'+action).add_argument('list')
    for action in ('move','copy'):
        sub = parser(wishes, action, 'wishlist_'+action)
        sub.add_argument('list'); sub.add_argument('ids', nargs='+', help='wish ids (see the item page or `wishlist list`)')
    sub = parser(wishes, 'export', 'wishlist_export')
    sub.add_argument('list', help='Wishlist id, exact name, or all')
    sub.add_argument('--format', choices=('bricklink','rebrickable'), required=True)
    sub.add_argument('--kind', choices=('sets','parts'), default='parts')
    parser(wishes, 'undo', 'wishlist_undo').add_argument('event_id', type=int)
    custom = parser(commands, 'custom-set').add_subparsers(required=True)
    sub = parser(custom, 'add', 'custom_set_add', help='create a custom set with its first copy')
    sub.add_argument('name')
    sub.add_argument('--number', help='the number of the design')
    sub.add_argument('--own', dest='own_design', action='store_true', help='your own design: without --number it gets the next BW- number')
    for option in ('--designer', '--link', '--licence'):
        sub.add_argument(option)
    sub.add_argument('--condition', choices=('new', 'used'))
    sub.add_argument('--note')
    sub.add_argument('--parts', metavar='FILE', help='a parts list: BrickLink XML, Rebrickable CSV, .ldr, .mpd or .io')
    sub.add_argument('--photo', metavar='FILE', help='a photo of the set, up to 15 MB')
    sub.add_argument('--instructions', metavar='FILE', help='a PDF of its building instructions, up to 20 MB')
    sub = parser(custom, 'change', 'custom_set_change', help="change a custom set; '' clears designer, link or licence")
    sub.add_argument('current', metavar='NUMBER', help='the number the set has now')
    for option in ('--name', '--number', '--designer', '--link', '--licence'):
        sub.add_argument(option)
    parser(custom, 'undo', 'custom_set_undo').add_argument('event_id', type=int)
    trivia = parser(commands, 'trivia', help='researched facts about sets, from a file of your own').add_subparsers(required=True)
    parser(trivia, 'import', 'trivia_import', help='take in a file of facts (there must be none yet)').add_argument('file', metavar='FILE')
    parser(trivia, 'replace', 'trivia_replace', help="put this file in the place of the facts there are").add_argument('file', metavar='FILE')
    parser(trivia, 'remove', 'trivia_remove', help='remove the researched facts')
    sub = parser(commands, 'export', 'collection_export')
    sub.add_argument('kind', choices=('set', 'part', 'minifigure'))
    sub.add_argument('--format', choices=('csv', 'bricklink', 'rebrickable'), default='csv')
    sub.add_argument('--id', action='append', dest='ids', help='export only this copy or stock row id (repeat for more)')
    sub = parser(commands, 'export-all', 'collection_export_all')
    sub.add_argument('--sections', help='comma-separated sections: places, flags, collection, wishes, views')
    sub.add_argument('--output', help='output zip file path')
    sub = parser(commands, 'import-file', 'collection_import_file',
                 help='Shows what an import would do; with --apply it adds the new rows.',
                 description='Shows what an import would do and writes nothing. With --apply it adds the rows that are new; Undo takes them back.')
    sub.add_argument('file', help='Brick Work export zip file')
    sub.add_argument('--apply', action='store_true', help='add the new rows (as one undoable event)')
    sub.add_argument('--sections', help='comma-separated sections: places, flags, collection, wishes, views')
    return root


@contextmanager
def application_context(operation):
    """The app context of a command, holding the in-use lock: no take-in replaces the database under a running command (#2044).

    Every command that uses the database comes through here, `worker` included. Not through here: `migrate4` takes the lock of the
    configured database in `main`, and those of the folders it works in in store4's `do_migrate`. `mcp` takes the lock in `setup_app`
    (its plain client mode opens no database). `move take-in` needs the database alone, and `move check` does not use it."""
    app = Flask(__name__)
    settings.apply(app)
    with app.app_context():
        if operation not in ('move_take_in', 'move_check'):
            use_lock.hold(admin_ops.brickwork_path())
        yield


@contextmanager
def _silent(logger):
    """Keep `logger` quiet for a command that prints the same messages itself, so that each one appears once."""
    handler, propagate = logging.NullHandler(), logger.propagate
    logger.addHandler(handler)
    logger.propagate = False
    try:
        yield
    finally:
        logger.removeHandler(handler)
        logger.propagate = propagate


def _move_take_in(as_json):
    """`brickwork move take-in`. Exit 0 for every status: the old database is whole and the app may start.

    Exit 1 when a stopped move cannot be finished, also because the instance is read only."""
    from ..core import take_in
    from ..core.read_only import read_only
    try:
        with application_context('move_take_in'), _silent(logging.getLogger(take_in.__name__)):
            path = admin_ops.brickwork_path()
            if not read_only():
                result = take_in.take_in(path)
            elif use_lock.pending(path):
                raise use_lock.TakeInPending('a move was stopped half way, and this is a read only instance. Nothing was changed. Turn '
                                             'BW_READ_ONLY off and start Brick Work once: it finishes the move. Do not delete the folder '
                                             f'{use_lock.WORK}.')
            elif take_in._offered(path):
                result = dict(status='read_only', message='This is a read only instance: nothing is taken in.', file=None, replaced=None)
            else:
                result = dict(status='nothing', message='There is no file to take in.', file=None, replaced=None)
        if as_json:
            print(json.dumps(result, indent=2))
        elif result['status'] != 'nothing':
            print(result['message'], file=sys.stdout if result['status'] in ('taken_in', 'finished') else sys.stderr)
        return 0
    except Exception as error:                                 # `take_in.Stuck` too
        print('Move error: ' + _safe_error(error), file=sys.stderr)
        return 1


def _safe_error(error):
    # Fetcher exceptions may contain credential-bearing URLs. Never echo keys.
    from flask import current_app, has_app_context
    from ..core.secrets import secret_values
    message = str(error)
    # The wishlist commands report after their application context has closed: the environment's secrets still apply.
    secrets = (secret_values(current_app.config) if has_app_context() else []) + secret_values()
    for secret in sorted(secrets, key=len, reverse=True):
        message = message.replace(secret, '[set]')
    return message


def _human(result, indent=0):
    if isinstance(result, dict):
        for key, value in result.items():
            if isinstance(value, (dict, list)):
                print(' ' * indent + str(key) + ':')
                _human(value, indent + 2)
            else:
                print(' ' * indent + str(key) + ': ' + str(value))
    elif isinstance(result, list):
        if not result:
            print(' ' * indent + '(none)')
        for value in result:
            if isinstance(value, (dict, list)):
                _human(value, indent + 2)
            else:
                print(' ' * indent + str(value))


def _print_check(result):
    """`brickwork check`: the SQLite results as before, then one line per cross-file check, a failure with its message and fix."""
    for name, db in result.items():
        cross = db.get('cross_checks', [])
        print(name + ':')
        _human({k: v for k, v in db.items() if k != 'cross_checks'}, 2)
        if cross:
            print('  cross_checks:')
        for c in cross:
            print(f"    {'ok  ' if c['ok'] else 'FAIL'} {c['name']} · {c['title']}")
            print(f"         {c['message']}")


def _print_import_plan(result):
    for table, counts in result['counts'].items():
        parts = [f"{counts[k]} {k}" for k in ('new', 'here', 'difference', 'unresolved')]
        if counts.get('lines_unmatched'):
            parts.append(f"{counts['lines_unmatched']} lines_unmatched")
        print(f"{table}: {', '.join(parts)}")
    issues = [(table, row) for table, rows in result['rows'].items()
              for row in rows if row['status'] in ('unresolved', 'difference')]
    for table, row in issues[:20]:
        detail = row['reason'] if row['status'] == 'unresolved' else 'differs: ' + ', '.join(row['differs'])
        print(f"  {row['status']} {table} {row['name'] or row['id']}: {detail}")
    if len(issues) > 20:
        print(f'  and {len(issues) - 20} more')


def _print_move_check(result):
    """`brickwork move check`: one line per fact."""
    print(f"File: {result['file']}")
    print(f"Schema version: {result['schema_version']}")
    print(f"Catalogue: {result['catalogue']}")
    print(f"Collection size: {result['collection_bytes']} bytes")
    print(f"Catalogue size: {result['catalogue_bytes']} bytes")
    for name, count in result['facts'].items():
        print(f"{name.replace('_', ' ').capitalize()}: {count}")
    for warning in result['warnings']:
        print(f'Warning: {warning}')
    if result['needs_catalogue_rebuild']:
        print('This file has no catalogue. After taking it in, build the catalogue again.')


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    operation = args.pop('operation')
    as_json = args.pop('json')
    if operation == 'mcp':
        from ..core.errors import BrickWorkError
        from ..core.mcp.server import run
        from ..core.take_in import Stuck
        try:
            run(**args)
        except (BrickWorkError, use_lock.TakeInPending, Stuck) as error:
            print(f'MCP error: {error}', file=sys.stderr)
            return 1
        return 0
    if operation == 'move_take_in':
        return _move_take_in(as_json)
    if operation == 'trim_prices':
        from ..core.connect import catalogue_path
        from ..store4 import price_trim
        try:
            with application_context(operation):
                from ..api import read_only
                if read_only():
                    result = dict(status='read_only', message='Read only instance: nothing was changed.', backup=None, backup_bytes=None)
                else:
                    path = admin_ops.brickwork_path()
                    result = price_trim.run(path, catalogue_path(path))
            if as_json:
                print(json.dumps(result, indent=2))
            else:
                print(result['message'])
                if result['backup']:
                    print(f"Backup: {result['backup']} ({result['backup_bytes']} bytes)")
                    print('Brick Work never deletes this backup: delete it yourself after you have checked your collection.')
            return 0
        except Exception as error:
            print('Trim error: ' + _safe_error(error), file=sys.stderr)
            return 1
    if operation in ('move_export', 'move_check'):
        import os
        from pathlib import Path
        import tempfile
        from ..core import move
        try:
            with application_context(operation):
                path = admin_ops.brickwork_path()
                if operation == 'move_export':                    # only reads the collection: a read only instance may do it
                    if not path.is_file():
                        raise ValueError("Run 'brickwork setup' first")
                    target = move.export(path, Path.cwd(), output=args['output'])
                    result = dict(file=str(target), message='API tokens and stored keys are not in this file.')
                else:                                             # needs no collection
                    usable = path.parent.is_dir() and os.access(path.parent, os.W_OK)
                    result = move.inspect(args['file'], path.parent if usable else Path(tempfile.gettempdir()))
            if as_json:
                print(json.dumps(result, indent=2))
            elif operation == 'move_export':
                print(result['file'])
                print(result['message'])
            else:
                _print_move_check(result)
            return 0
        except Exception as error:
            print('Move error: ' + _safe_error(error), file=sys.stderr)
            return 1
    if operation == 'collection_export':
        from contextlib import closing
        from ..core import collection_export
        from ..core.connect import connect
        try:
            with application_context(operation):
                path = admin_ops.brickwork_path()
                if not path.is_file():
                    raise ValueError("Run 'brickwork setup' first")
                with closing(connect(path, read_only=True)) as db:
                    db.execute('BEGIN')
                    make = dict(csv=collection_export.to_csv, bricklink=collection_export.to_xml, rebrickable=collection_export.to_rebrickable_csv)[args['format']]
                    result = make(db, args['kind'], args['ids'])
            content = result['content']
            sys.stdout.write(content.decode('utf-8') if isinstance(content, bytes) else content)
            print(json.dumps(dict(exported=result['rows'], skipped=len(result['skipped']))), file=sys.stderr)
            return 0
        except Exception as error:
            print('Export error: ' + _safe_error(error), file=sys.stderr)
            return 1
    if operation == 'collection_export_all':
        from contextlib import closing
        from pathlib import Path
        from ..core import own_export
        from ..core.connect import connect
        if not args.get('output'):
            print('Export error: Give --output FILE', file=sys.stderr)
            return 1
        try:
            with application_context(operation):
                path = admin_ops.brickwork_path()
                if not path.is_file():
                    raise ValueError("Run 'brickwork setup' first")
                with closing(connect(path, read_only=True)) as db:
                    db.execute('BEGIN')
                    result = own_export.build(db, sections=args.get('sections'))
                Path(args['output']).write_bytes(result['content'])
                summary = {'counts': result['counts'], 'sections': result['sections'], 'total': sum(result['counts'].values())}
                print(json.dumps(summary, indent=2) if as_json else json.dumps(summary), file=sys.stdout if as_json else sys.stderr)
            return 0
        except Exception as error:
            print('Export error: ' + _safe_error(error), file=sys.stderr)
            return 1
    if operation == 'collection_import_file':
        from contextlib import closing
        from pathlib import Path
        from ..core import own_import
        from ..core.connect import connect
        try:
            with application_context(operation):
                path = admin_ops.brickwork_path()
                if not path.is_file():
                    raise ValueError("Run 'brickwork setup' first")
                source = Path(args['file'])
                if not source.is_file():
                    raise ValueError(f'File not found: {source}')
                if source.stat().st_size > own_import.MAX_ZIP_BYTES:
                    raise ValueError('Export file is larger than 50 MB')
                content = source.read_bytes()
                if args.get('apply'):
                    from ..api import read_only
                    from ..core.sources.base import audit_origin
                    if read_only():
                        raise ValueError('Read only instance')
                    with closing(connect(path)) as db, audit_origin('cli'):
                        planned = own_import.plan(db, content, sections=args.get('sections'))
                        done = own_import.apply(db, planned['id'])
                    summary = dict(event_id=done['event_id'], counts=done['counts'])
                    if as_json:
                        print(json.dumps(summary, indent=2))
                    else:
                        print(', '.join(f'{v} {k}' for k, v in done['counts'].items() if v) or 'nothing new')
                        print(f"Undo with POST /events/{done['event_id']}/undo or the Events page.", file=sys.stderr)
                    return 0
                with closing(connect(path, read_only=True)) as db:
                    db.execute('BEGIN')
                    result = own_import.plan(db, content, sections=args.get('sections'), store=False)
                if as_json:
                    print(json.dumps({k: v for k, v in result.items() if k != 'tables'}, indent=2))
                else:
                    _print_import_plan(result)
            return 0
        except Exception as error:
            print('Import error: ' + _safe_error(error), file=sys.stderr)
            return 1
    if operation.startswith('wishlist_'):
        from contextlib import closing
        from ..core import wishlists, collection
        from ..core.connect import connect
        from ..core.sources.base import audit_origin
        try:
            with application_context(operation):
                from ..api import read_only
                reading = operation in ('wishlist_list','wishlist_export')
                if not reading and read_only(): raise ValueError('Read only instance')
                path = admin_ops.brickwork_path()
                if not path.is_file(): raise ValueError("Run 'brickwork setup' first")
                with closing(connect(path, read_only=reading)) as db, audit_origin('cli'):
                    identifier = args.get('list')
                    if identifier and identifier != 'all':
                        matches = [r for r in wishlists.listing(db, archived=True) if r['id']==identifier or r['name']==identifier]
                        if len(matches)!=1: raise ValueError('Choose an unambiguous wishlist id or name')
                        identifier = matches[0]['id']
                    if operation=='wishlist_export':
                        result = wishlists.export(db,identifier,format=args['format'],kind=args['kind'])
                        if not as_json:
                            print(result['content'],end='')
                            print(json.dumps(result['summary']),file=sys.stderr)
                            return 0
                    elif operation=='wishlist_list': result=wishlists.listing(db,archived=args['archived'])
                    elif operation=='wishlist_undo':
                        done=collection.undo(db,args['event_id']); result=dict(message='Already undone' if (done or {}).get('already_undone') else 'Undone')
                    elif operation in ('wishlist_move','wishlist_copy'):
                        result=dict(event_id=wishlists.transfer(db,args['ids'],identifier,copy=operation=='wishlist_copy'))
                    else:
                        target,event=wishlists.save(db,identifier,dict(name=args['name']) if 'name' in args else {},action=operation.removeprefix('wishlist_') if operation in ('wishlist_archive','wishlist_restore') else 'save')
                        result=dict(id=target,event_id=event)
                    if as_json: print(json.dumps(result,indent=2))
                    else: _human(result)
            return 0
        except Exception as error:
            print('Wishlist error: '+_safe_error(error),file=sys.stderr)
            return 1
    if operation.startswith('token_'):

        from contextlib import closing
        from datetime import timedelta
        from ..core import tokens
        from ..core.connect import connect
        from ..core.sources.base import audit_origin, now, redact
        try:
            with application_context(operation):
                from ..api import read_only
                if operation != 'token_list' and read_only():
                    raise ValueError('Read only instance')
                path = admin_ops.brickwork_path()
                if not path.is_file():
                    raise ValueError("Run 'brickwork setup' first")
                with closing(connect(path)) as db, audit_origin('cli'):
                    if operation == 'token_create':
                        expires = args.get('expires')
                        if expires:
                            if not expires.endswith('d') or not expires[:-1].isdigit():
                                raise ValueError('Expiry must be a duration such as 90d')
                            expires = (now() + timedelta(days=int(expires[:-1]))).isoformat()
                        result, _ = tokens.create(db, args['name'], args['scope'].split(','), expires)
                    elif operation == 'token_revoke':
                        result, _ = tokens.revoke(db, args['id'])
                    else:
                        result = tokens.listing(db)
                    print(json.dumps(result, indent=2))
            return 0
        except Exception as error:
            print(f'Token error: {redact(error)}', file=sys.stderr)
            return 1
    if operation == 'migrate4':
        argv = ['--in', args['src'], '--catalogue', args['catalogue'], '--mappings', args['mappings'], '--out', args['out'], '--report', args['report']]
        argv += ['--pin', args['pin']] if args.get('pin') else []
        try:
            settings.load_env_file()                              # BW_DB_PATH may be in the env file
            use_lock.hold(admin_ops.brickwork_path())             # the configured database may have another name than `brickwork.db`
            return admin_ops.migrate4(argv + (['--json'] if as_json else []))
        except use_lock.TakeInPending as error:
            print(f'refused: {_safe_error(error)}', file=sys.stderr)
            return 11
        except (OSError, RuntimeError, ValueError) as error:      # such as a BW_DB_PATH that is a loop of links
            print(f'error: {_safe_error(error)}', file=sys.stderr)
            return 1
    if operation == 'import_bricktracker' and bool(args.get('source')) == bool(args.get('plan_id')):
        parser.error('give either an app.db or --apply PLAN')
    if args.get('limit') is not None and args['limit'] < 0:
        parser.error('--limit must be non-negative')
    try:
        with application_context(operation):
            try:
                service = getattr(admin_ops, operation)
                if operation in ('import_item', 'jobs_retry'):
                    args.pop('failed', None)
                    if not as_json:
                        args['progress'] = lambda event, payload: print(payload['message'], flush=True)
                result = service(**args)
                if as_json:
                    print(json.dumps(result, indent=2))
                elif operation == 'brickwork_check':
                    _print_check(result)
                elif operation in ('import_item', 'jobs_retry', 'jobs_list'):
                    rows = result if isinstance(result, list) else [result]
                    if not rows:
                        print('(none)')
                    for job in rows:
                        key = f"item {job['item_id']}" if job.get('item_id') else ''
                        state = job['state'].replace('_', ' ')
                        print(' · '.join(part for part in (f"Job {job.get('id', '?')}", key, state) if part))
                else:
                    _human(result)
                if operation in ('import_item', 'jobs_retry') and result['state'] == 'failed':
                    return 1
                if operation in ('check', 'brickwork_check') and any(
                        db['integrity_check'] != ['ok'] or db['foreign_key_check'] or db.get('catalogue_integrity_check', ['ok']) != ['ok']
                        or not all(c['ok'] for c in db.get('cross_checks', ()))
                        for db in result.values()):
                    return 1
                if (
                        (operation == 'prices_refresh' and result.get('ok') is False) or
                        (operation == 'prices_refresh_due' and any(value is False for value in result.values()))):
                    return 1
                return 0
            except Exception as error:
                print(f'Web error: {_safe_error(error)}', file=sys.stderr)
                return 1
    except use_lock.TakeInPending as error:
        print(f'Web error: {_safe_error(error)}', file=sys.stderr)
        return 1
    except Exception:
        print('Web error: could not initialize application context', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
