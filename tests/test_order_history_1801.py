"""#1801: the history of an order says in plain words what each save did."""
import ast
from contextlib import closing
import json
from pathlib import Path

from bs4 import BeautifulSoup
import pytest

from brickwork.core import admin, items, ledger, order_words, orders
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4 import fetched
from brickwork.web.formatting import short_stamp
from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401 (fixtures)
from tests.test_bw_orders_storage import saved
from tests.test_next_steps_1782 import capture
from tests.test_storage_moves_1798 import Browser

ROOT = Path(__file__).resolve().parents[1]
STAMP = '2026-12-26T10:00:00Z'
IMPORT, LINES, COUNTED, ALLOCATED, RECONCILED, CHANGED = 'Imported', 'Lines', 'Counted', 'Allocated', 'Reconciled', 'Order changed'      # the filter of frame 234; `CHANGED` only for an unknown action


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'brickwork.db'
    admin.ensure_collection(path)
    with closing(connect(path, require_catalogue=False)) as opened:
        yield opened


def item(db, letter, number):
    """A local BrickLink-born item: an order line with its number is placed on it."""
    with transaction(db):
        identifier = fetched.create_local_item(db, kind=items.kind_of_type(letter), born_provider='bricklink', born_namespace=letter, born_key=number,
                                               name='Name of ' + number, kind_source='bricklink')
        fetched.add_item_link(db, identifier, provider='bricklink', provider_kind=letter, provider_key=number, status='matched', method='bricklink_list',
                              origin='bricklink_list')
    return identifier


def xml(*lines):
    return '<INVENTORY>' + ''.join(f'<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>{number}</ITEMID><CONDITION>N</CONDITION><QTY>{qty}</QTY></ITEM>'
                                   for number, qty in lines) + '</INVENTORY>'


def event(db, action, old, new, order=1):
    """An event with a receipt written by hand."""
    with transaction(db):
        return admin.audit_returning_id(db, f'orders:{order}', action, old, new)


def receipt(db, action, context=None, created=True, **tables):
    """A receipt whose rows were created (or, with `created=False`, only changed)."""
    new = [dict(table=t, rows=rows) for t, rows in tables.items()]
    old = [dict(table=t, rows=[] if created else rows) for t, rows in tables.items()]
    tail = [dict(table='context', rows=[context])] if context is not None else []
    return event(db, action, old + tail, new + tail)


def said(db, identifier):
    return order_words.sentences(db, [identifier])[identifier]


def journal_actions():
    """Every action name `orders.py` writes a receipt under, and the fields it registers for Undo."""
    tree = ast.parse((ROOT / 'brickwork/core/orders.py').read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    transitions = next(n.value for n in ast.walk(functions['phase']) if isinstance(n, ast.Assign) and n.targets[0].id == 'transitions')

    def names(node):
        if isinstance(node, ast.Constant):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return names(node.body) | names(node.orelse)
        assert isinstance(node, ast.Name) and node.id == 'action', ast.dump(node)
        return {k.value for k in transitions.keys}

    written = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'write' and isinstance(n.func.value, ast.Name) and n.func.value.id == 'journal':
            written |= names(n.args[0])
    registered = set()
    for loop in (n for n in tree.body if isinstance(n, ast.For)):
        if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'register' and n.args[0].id == 'ENTITY' for n in ast.walk(loop)):
            registered |= {e.value for e in loop.iter.elts}
    return written, registered


def test_every_order_action_has_a_sentence():
    written, registered = journal_actions()
    assert written == set(order_words.ACTIONS)
    assert registered == set(order_words.ACTIONS)


def test_the_saves_of_an_order_read_as_sentences(db):
    item(db, 'M', 'sw0001')
    second = item(db, 'M', 'sw0002')
    done = orders.import_document(db, 'xml', xml(('sw0001', 60), ('zz999', 2)))
    order, document = done['order_id'], done['document_id']
    first_line, second_line = (r['id'] for r in orders.lines(db, order))
    orders.match(db, order, second_line, item_id=second)
    orders.phase(db, order, document, 'review')
    orders.phase(db, order, document, 'reopen')
    orders.phase(db, order, document, 'review')
    orders.phase(db, order, document, 'save')
    orders.received(db, order, {first_line: 56})
    orders.received(db, order, {first_line: 53})
    orders.allocate(db, order, [dict(line_id=first_line, quantity=40, target_type='stock')])
    orders.hold(db, order, second_line, True)
    orders.hold(db, order, second_line, False)
    orders.received(db, order, {first_line: 40})
    last = orders.reconcile(db, order)

    def history():
        return [(r['sentence'], r['group']) for r in reversed(order_words.worded(db, orders.history(db, order)))]
    expected = [('BrickLink XML imported · 2 lines · 1 to match', IMPORT), ('Line 2 matched to minifigure sw0002', LINES), ('Line review finished', LINES),
                ('Line review opened again', LINES), ('Line review finished', LINES), ('2 lines saved', LINES), ('56 pieces counted', COUNTED),
                ('Count lowered by 3 pieces', COUNTED), ('40 pieces allocated · 40 to loose stock', ALLOCATED), ('Line 2 put on hold · minifigure sw0002', LINES),
                ('Line 2 released · minifigure sw0002', LINES), ('Count lowered by 13 pieces', COUNTED), ('Order marked reconciled', RECONCILED)]
    assert history() == expected
    orders.undo(db, last)
    assert history()[-1] == ('Order marked reconciled', 'Undone')


@pytest.mark.parametrize('source, lines, unplaced, words', [
    ('email', 5, 1, 'Email imported · 5 lines · 1 to match'), ('email', 1, 0, 'Email imported · 1 line'),
    ('xml', 5, 0, 'BrickLink XML imported · 5 lines'), ('xml', 1, 1, 'BrickLink XML imported · 1 line · 1 to match'),
    ('api', 5, 0, 'Order imported · 5 lines'), ('api', 5, 2, 'Order imported · 5 lines · 2 to match')])
def test_an_import_by_source(db, source, lines, unplaced, words):
    identifier = receipt(db, 'import', dict(lines=lines, unplaced=unplaced), order_document=[dict(id=1, source=source)])
    assert said(db, identifier) == dict(group=IMPORT, sentence=words)


def test_counts_in_singular_and_plural(db):
    counted = [said(db, receipt(db, 'received', dict(quantity=n)))['sentence'] for n in (1, 56, -1, -3, 0)]
    assert counted == ['1 piece counted', '56 pieces counted', 'Count lowered by 1 piece', 'Count lowered by 3 pieces', 'Count saved']


def test_an_allocation_to_two_sets_and_loose_stock(db):
    rows = [dict(id=1, qty=20, target_kind='copy', copy_id='a'), dict(id=2, qty=3, target_kind='copy', copy_id='b'), dict(id=3, qty=1, target_kind='copy', copy_id='a'),
            dict(id=4, qty=16, target_kind='stock', copy_id=None)]
    assert said(db, receipt(db, 'allocate', dict(quantity=40), allocation=rows)) == dict(group=ALLOCATED, sentence='40 pieces allocated · 24 to 2 sets · 16 to loose stock')
    assert said(db, receipt(db, 'allocate', allocation=rows[1:2]))['sentence'] == '3 pieces allocated · 3 to 1 set'
    assert said(db, receipt(db, 'allocate', allocation=[dict(rows[3], qty=1)]))['sentence'] == '1 piece allocated · 1 to loose stock'


def test_lines_name_their_item_and_a_gone_one_is_left_out(db):
    part = item(db, 'P', '3004')
    row = dict(id=1, line_no=3, item_id=part, color_id=None)
    gone = dict(row, item_id=999999)
    words = lambda action, line: said(db, receipt(db, action, created=False, order_line=[line]))['sentence']
    assert words('match', row) == 'Line 3 matched to part 3004'
    assert [words(a, row) for a in ('hold', 'release')] == ['Line 3 put on hold · part 3004', 'Line 3 released · part 3004']
    assert [words(a, gone) for a in ('match', 'hold', 'release')] == ['Line 3 matched', 'Line 3 put on hold', 'Line 3 released']


def test_a_currency(db):
    identifier = receipt(db, 'currency', dict(order_id=1), created=False, purchase_order=[dict(id=1, currency='EUR')])
    assert said(db, identifier) == dict(group=IMPORT, sentence='Currency set to EUR')


PLAIN = dict(import_='Order imported', match='Line matched', save='Lines saved', received='Count saved', allocate='Pieces allocated', hold='Line put on hold',
             release='Line released', currency='Currency set')


@pytest.mark.parametrize('action, words', [(k.rstrip('_'), v) for k, v in PLAIN.items()])
def test_a_missing_fact_or_a_broken_value_gets_the_plain_sentence(db, action, words):
    broken = dict(lines='five', unplaced=None, quantity='x', document_id=[], order_id=1)
    events = [event(db, action, None, None), event(db, action, {}, {}), event(db, action, [], []), event(db, action, 'broken', 'broken'), receipt(db, action, {}),
              receipt(db, action, broken, order_document=[dict(id=1, source='fax')], order_line=[dict(id=1, line_no='3', item_id='x', color_id=None)],
                      allocation=[dict(id=1, qty='4', target_kind='stock', copy_id=None)], purchase_order=[dict(id=1, currency=None)])]
    assert [said(db, e)['sentence'] for e in events] == [words] * len(events)


def test_every_word_of_the_filter_is_the_approved_one():
    groups = {group for group, _ in order_words.ACTIONS.values()}
    page = (ROOT / 'templates/web/toni/web/bw_orders.html').read_text()
    assert groups == {IMPORT, LINES, COUNTED, ALLOCATED, RECONCILED} and "'Imported|Lines|Counted|Allocated|Reconciled|Undone'" in page


def test_an_unknown_action_is_not_named(db):
    identifier = event(db, 'secret_internal_step', [], [])
    row = dict(id=identifier, at=STAMP, undone=False)
    found = order_words.worded(db, [row])[0]
    assert (found['sentence'], found['group']) == ('Order changed', CHANGED)
    assert 'secret_internal_step' not in found['sentence'] + found['group']


def test_the_history_does_not_run_a_query_per_row(db):
    made = [item(db, 'M', f'sw{n:04}') for n in range(30)]

    def pair(n):
        receipt(db, 'match', created=False, order_line=[dict(id=n, line_no=n, item_id=made[n], color_id=None)])
        receipt(db, 'save', dict(document_id=n))

    def queries(count):
        rows = orders.history(db, 1)
        assert len(rows) == count
        seen = []
        db.set_trace_callback(seen.append)
        try:
            order_words.worded(db, rows)
        finally:
            db.set_trace_callback(None)
        return len(seen)
    pair(0)
    few = queries(2)
    for n in range(1, 30):
        pair(n)
    assert queries(60) == few


def history_section(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser').select_one('.bw-history')


def test_the_order_page_shows_sentences_and_dates(world, client, coll):
    order_id = saved(coll.db)[0]
    path = f'/workbench/orders/{order_id}?view=history'
    rows = order_words.worded(coll.db, orders.history(coll.db, order_id))
    section = history_section(client, path)
    drawn = section.select('.bw-ledger-row')
    assert len(drawn) == len(rows)
    for row in rows:
        article = section.select_one(f'.bw-ledger-row[data-number="{row["id"]}"]')
        date = BeautifulSoup(str(short_stamp(row['at'], True)), 'html.parser').get_text()         # short_stamp gives a <time> element
        assert [s.get_text() for s in article.select('span')][:2] == [date, row['sentence']]
        assert article['data-name'] == row['sentence'] and article['data-filter-value'] == row['group']
        assert row['at'] not in article.get_text() and f'· {row["receipt"]["action"]}' not in article.get_text()
    newest = next(row['id'] for row in rows if row['undo_available'])
    assert section.select_one(f'button[data-undo-event="{newest}"]')
    orders.undo(coll.db, newest)
    article = history_section(client, path).select_one(f'.bw-ledger-row[data-number="{newest}"]')
    assert article.select_one('.tag').get_text() == 'Undone' and article.select_one('button') is None


def test_an_order_without_a_save_says_so(world, client, coll):
    order_id = saved(coll.db)[0]
    cursor = coll.db.execute('SELECT * FROM purchase_order WHERE id=?', (order_id,))
    values = dict(zip([c[0] for c in cursor.description], cursor.fetchone()))
    values['id'] = order_id + 1000                                              # a copy of the row, with no receipt of its own
    coll.sql(f'INSERT INTO purchase_order({",".join(values)}) VALUES({",".join("?" * len(values))})', tuple(values.values()))
    section = history_section(client, f'/workbench/orders/{values["id"]}?view=history')
    assert section.select_one('.bw-history-empty').get_text() == 'Nothing has changed in this order yet.'
    assert section.select_one('[data-search]') is None


def test_storage_without_a_change_says_so(world, client, coll):
    section = history_section(client, '/workbench/storage')
    assert section.select_one('.bw-history-empty').get_text() == 'Nothing moved, added or archived yet.'
    assert section.select_one('[data-search]') is None


def test_an_archived_storage_keeps_its_history(world, client, coll):
    drawer = ledger.storage_save(coll.db, None, 'Drawer 12')[0]
    ledger.storage_archive(coll.db, drawer)
    section = history_section(client, f'/workbench/storage/{drawer}')
    assert 'Nothing moved, added or archived yet.' not in section.get_text()
    assert 'Drawer 12 archived' in [e.get_text() for e in section.select('.st-said')]
    assert section.select_one('button[data-undo-event]')


ROWS = """
for(const d of document.querySelectorAll('details.st-history'))d.open=true;
await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
if(document.documentElement.scrollWidth>innerWidth)throw new Error('scrolls sideways: '+document.documentElement.scrollWidth+' > '+innerWidth);
const rows=[...document.querySelectorAll('.bw-history .bw-ledger-row')].filter(e=>e.checkVisibility());
if(!rows.length)throw new Error('no history row');
let buttons=0;
for(const row of rows){
  const box=e=>e.getBoundingClientRect(),date=box(row.querySelector(':scope>.mono')),said=box(row.querySelector(':scope>.st-said')),button=row.querySelector(':scope>button');
  const where=' · '+row.dataset.name+' '+JSON.stringify([date,said]);
  if(PHONE){
    if(date.bottom>said.top+2)throw new Error('date not above the sentence'+where);
    if(button){const b=box(button);buttons++;
      if(b.left<Math.max(date.right,said.right)-2||b.height<43.5)throw new Error('button: '+JSON.stringify(b)+where);}
  }else if(date.right>said.left+2||date.top>=said.bottom||said.top>=date.bottom)throw new Error('date not left of the sentence'+where);
}
if(PHONE&&!buttons)throw new Error('no Undo button');
"""


@rendered.group
@pytest.mark.parametrize('name, path', [('frames-orders', '/workbench/orders/2?view=history'), ('frames-storage', '/workbench/storage')])
def test_the_history_rows_on_a_phone_and_a_desktop(tmp_path, name, path):
    chrome = rendered.chrome()
    with screen_gate.world(name) as base:
        if name == 'frames-storage':
            web = Browser(base)
            for storage in ('History one', 'History two'):
                web.post('save', name=storage)
        jobs = [dict(url=base + path, width=width, theme='light', wait='#bw-ledger', out=str(tmp_path / f'{width}.png'),
                     script=f'const PHONE={json.dumps(width < 768)};' + ROWS) for width in (390, 320, 1440)]
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 120)
        assert code == 0, f'{code}: {output}'


ALLOCATED_ROWS = """
if(document.documentElement.scrollWidth>innerWidth)throw new Error('scrolls sideways');
const rows=[...document.querySelectorAll('.order-allocation-row')].filter(e=>e.checkVisibility());
if(!rows.length)throw new Error('no allocated row');
for(const row of rows){
  const seen=[...row.children].filter(e=>e.checkVisibility()&&e.textContent.trim()).map(e=>{const r=document.createRange();r.selectNodeContents(e);return [e.textContent.trim(),r.getBoundingClientRect()];});
  for(let i=0;i<seen.length;i++)for(let j=i+1;j<seen.length;j++){const [a,p]=seen[i],[b,q]=seen[j];
    if(p.left<q.right-1&&q.left<p.right-1&&p.top<q.bottom-1&&q.top<p.bottom-1)throw new Error(a+' runs into '+b);}
}
"""


@rendered.group
def test_an_allocated_row_keeps_its_texts_apart(tmp_path):
    chrome = rendered.chrome()
    with screen_gate.world('frames-orders') as base:
        jobs = [dict(url=base + '/workbench/orders/1?view=history', width=width, theme='light', wait='#bw-ledger', out=str(tmp_path / f'{width}.png'),
                     script=ALLOCATED_ROWS) for width in (390, 320, 1024, 1440)]
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 120)
        assert code == 0, f'{code}: {output}'
