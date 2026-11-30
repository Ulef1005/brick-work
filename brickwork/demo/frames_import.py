"""The world `frames-import` (#523, slice 1): the Import page states of the frames 74, 75 and 82 to 85 of design/screens-b.
The pages keep their state under plans_root/import-page/<id>/; each frame is written at a pinned id, so the pages have fixed paths;
the file is only a stub, because the page reads its figures from meta.json, written here as create() would have written it."""
from . import clock

IDS = {
    '74': '5230' + '74' * 14,
    '75': '5230' + '75' * 14,
    '82': '5230' + '82' * 14,
    '83': '5230' + '83' * 14,
    '84': '5230' + '84' * 14,
    '85': '5230' + '85' * 14,
}
STUB = b'Brick Work import demo\n'

BRICKSET = dict(
    format='brickset_csv', name='my-sets-2026-11-19.csv', size=14336,
    rows_found=83, columns_read='9 of 11', kind='sets',
    carries=[dict(key='sets_owned', label='Sets owned, with quantity', count=61, tickable=True),
             dict(key='sets_wanted', label='Sets wanted', count=22, tickable=True),
             dict(key='notes', label='Notes', count=9, tickable=True),
             dict(key='rating', label='Rating', count=0, tickable=False)],
)

BASE = {
    '74': BRICKSET,
    '75': BRICKSET,
    '82': dict(format='bricklink_xml', name='wanted-list.xml', size=2048,
               rows_found=14, columns_read=None, kind='wanted list',
               carries=[dict(key='items', label='Items and wanted quantity', count=14, tickable=False),
                        dict(key='condition', label='Condition', count='New', tickable=False),
                        dict(key='max_price', label='Maximum price', count='none in file', tickable=False),
                        dict(key='remarks', label='Remarks', count='none in file', tickable=True)]),
    '83': dict(format='bricklink_orders', name='order-6403217.xml', size=4096,
               rows_found=14, columns_read=None, kind='order',
               carries=[dict(key='seller', label='Seller, date and status', count='BrickLink · 2026-11-17 · Completed', tickable=False),
                        dict(key='lots', label='Lots, quantity and price', count=14, tickable=False),
                        dict(key='currency', label='Currency', count='EUR', tickable=False),
                        dict(key='fees', label='Shipping and fees', count=0, tickable=False)],
               order_source='xml'),
    '84': dict(format='rebrickable_csv', name='my-parts-lists.csv', size=32768,
               rows_found=412, columns_read='3 of 4', kind='parts',
               carries=[dict(key='parts', label='Parts and colours', count=412, tickable=True),
                        dict(key='quantity', label='Quantity', count=412, tickable=False),
                        dict(key='spares', label='Spare parts', count=0, tickable=False)]),
    '85': dict(format='bricktracker', name='bricktracker-export.zip', size=65536,
               rows_found=31, columns_read=None, kind='bricktracker',
               carries=[dict(key='sets', label='Sets and quantity', count=31, tickable=False),
                        dict(key='missing', label='Missing parts per set', count=118, tickable=False),
                        dict(key='places', label='Storage places', count=4, tickable=False)],
               plan_id='85' + '0' * 30,
               plan_summary=dict(copy={'demo': 31}, marks=118, storages={'demo': 4})),
}


def _meta(ident, now, frame):
    meta = dict(BASE[frame], id=ident, created=now, stage='file')
    if frame == '75':
        result = dict(stage='done', finished='2026-11-24T18:40:00Z',
                      counts=dict(read=83, new=78, changed=3, same=2, not_matched=0), event_id=1, undone=False,
                      summary=('83 rows read · 61 owned sets and 22 wanted sets · 9 notes. '
                               '78 rows were new, 3 changed and 2 were the same and skipped.'),
                      not_imported=['This file had no ratings. It has no purchase date or price either, '
                                    'so none were set.'])
        meta.update(result)
        meta['result'] = result
    return meta


def stage(store):
    """Write the six page states under their pinned ids, at the demo's own now."""
    from ..core import import_page
    from ..core.admin import database
    patched = clock.freeze_clock()
    try:
        with database(store) as db:
            root = import_page._work_root(db)
            now = import_page._clock()
            for frame, ident in IDS.items():
                work = root / ident
                work.mkdir(parents=True, exist_ok=True)
                (work / 'file').write_bytes(STUB)
                import_page._write_meta(work, _meta(ident, now, frame))
    finally:
        clock.thaw_clock(patched)
