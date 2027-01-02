"""Researched facts about a set from a local file (#2115). Invented sets and texts on the 4.0 fixtures, `example.org` addresses only."""
import codecs
from contextlib import closing
import io
import json
import os
import selectors
import shutil
import socket
import subprocess
import sys
import threading
import zipfile

from bs4 import BeautifulSoup
import pytest

from brickwork.core import auto_backup, move, own_export, trivia_file
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from brickwork.store4 import merge
from brickwork.store4.connect import connect
from brickwork.web import cli
from tests.api2 import BOOTSTRAP, v2  # noqa: F401 (fixtures)
from tests.app4 import Coll, app4, client, coll, make_pair  # noqa: F401 (fixtures)
from tests.test_set_facts_api import DUMP, detail, item
from tests.test_store4_cli import World
from tests.test_store4_reconcile import ids

SOURCE = 'https://example.org/page'


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, extra_dump=DUMP)


def fact(text='Syn fact one', number='8801-1', **changes):
    return {'set': number, 'text': text, 'source': SOURCE, 'date': '2026-11-30', 'confidence': 'high', **changes}


def line(**changes):
    return json.dumps(fact('Syn second fact', **changes))


def without(key):
    return json.dumps({k: v for k, v in fact('Syn second fact').items() if k != key})


def given(tmp_path, *facts):
    """A file to import: facts, or lines as they are."""
    target = tmp_path / 'given.jsonl'
    target.write_text(''.join((f if isinstance(f, str) else json.dumps(f)) + '\n' for f in facts), encoding='utf-8')
    return str(target)


@pytest.fixture
def run(pair, monkeypatch, capsys):
    """`brickwork trivia ...` on the pair: `(exit code, answer or None, standard error)`."""
    def command(*args):
        monkeypatch.setenv('BW_DB_PATH', str(pair))
        capsys.readouterr()
        code = cli.main(['trivia', *args, '--json'])
        out, err = capsys.readouterr()
        return code, json.loads(out) if code == 0 else None, err
    return command


def kept(pair):
    return pair.parent / 'trivia' / 'facts.jsonl'


def page(client, item_id):
    response = client.get(f'/collection/item/{item_id}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def researched(soup):
    return [li.strong.get_text() for li in soup.select('[data-module=trivia] li[data-fact=researched]')]


def body(*texts):
    return [{'text': text, 'source': SOURCE, 'date': '2026-11-30'} for text in texts]


def test_import_shows_the_facts_in_the_order_of_the_file(tmp_path, run, app4, client, v2, coll):
    texts = ['Syn fact d', 'Syn fact a', 'Syn fact c', 'Syn fact b']
    code, answer, err = run('import', given(tmp_path, *[fact(t) for t in texts], fact('Syn elsewhere', '1234-1')))
    assert code == 0, err
    assert answer == {'facts': 5, 'sets': 2, 'unknown_sets': ['1234-1'], 'ambiguous': []}
    set_id = coll.item('sets', '8801-1')
    assert researched(page(client, set_id)) == texts[:3]
    assert item(v2, set_id)['researched'] == body(*texts)
    assert detail(v2, set_id)['researched'] == body(*texts)
    result = Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True).call_tool('get_item', {'kind': 'set', 'no': '8801-1'})
    assert not result.is_error, result.content[0].text
    payload = json.loads(result.content[0].text)
    assert payload.get('data', payload)['researched'] == body(*texts)


def test_a_bricklink_number_of_the_set_counts_and_the_order_of_the_file_stays(tmp_path, run, v2, coll):
    set_id = coll.item('sets', '8801-1')
    coll.link(set_id, '7777-1', kind='S')
    assert run('import', given(tmp_path, fact('Syn a', '7777-1'), fact('Syn b'), fact('Syn c', '7777-1'), fact('Syn d', '7777-2')))[0] == 0
    assert item(v2, set_id)['researched'] == body('Syn a', 'Syn b', 'Syn c')


def test_a_shared_bricklink_number_shows_on_neither_set(tmp_path, run, client, v2, coll):
    first, second = coll.item('sets', '8801-1'), coll.item('sets', '8802-1')
    coll.link(first, '7777-1', kind='S')
    coll.link(second, '7777-1', kind='S')
    file = given(tmp_path, fact('Syn shared one', '7777-1'), fact('Syn own', '8801-1'), fact('Syn shared two', '7777-1'))
    for action in ('import', 'replace'):
        code, answer, err = run(action, file)
        assert code == 0, err
        assert answer['unknown_sets'] == []
        assert answer['ambiguous'] == [{'set': '7777-1', 'lines': [1, 3]}]
    assert researched(page(client, first)) == ['Syn own']
    assert researched(page(client, second)) == []
    assert item(v2, first)['researched'] == body('Syn own')
    assert item(v2, second)['researched'] == []


def test_the_own_number_wins_over_a_bricklink_link(tmp_path, run, client, v2, coll):
    first, second = coll.item('sets', '8802-1'), coll.item('sets', '8801-1')
    coll.link(second, '8802-1', kind='S')
    code, answer, err = run('import', given(tmp_path, fact('Syn winner', '8802-1')))
    assert code == 0, err
    assert answer == {'facts': 1, 'sets': 1, 'unknown_sets': [], 'ambiguous': []}
    assert researched(page(client, first)) == ['Syn winner']
    assert researched(page(client, second)) == []
    assert item(v2, first)['researched'] == body('Syn winner')
    assert item(v2, second)['researched'] == []


def test_the_same_text_under_two_numbers_shows_once_at_the_first_place(tmp_path, run, client, v2, coll):
    set_id = coll.item('sets', '8801-1')
    coll.link(set_id, '7777-1', kind='S')
    code, answer, err = run('import', given(
        tmp_path,
        fact('Syn same', '7777-1'),
        fact('Syn middle', '8801-1'),
        fact('Syn same', '8801-1', source='https://example.org/other'),
    ))
    assert code == 0, err
    assert answer == {'facts': 3, 'sets': 2, 'unknown_sets': [], 'ambiguous': []}
    assert researched(page(client, set_id)) == ['Syn same', 'Syn middle']
    assert item(v2, set_id)['researched'] == body('Syn same', 'Syn middle')


def test_temporary_files_are_cleared_and_neighbours_stay(tmp_path, pair, run):
    folder = kept(pair).parent
    folder.mkdir(exist_ok=True)
    leftover = folder / '.facts.jsonl.123.0a1b2c3d'
    stay = {'.facts.jsonl.123.0a1b2c3dd', '.facts.jsonl.x.0a1b2c3d', 'facts.jsonl.bak', 'notes.txt'}
    for name in stay:
        (folder / name).write_text('keep')
    directory = folder / '.facts.jsonl.9.0a1b2c3d'
    directory.mkdir()
    stay.add(directory.name)

    leftover.write_text('old')
    assert run('replace', given(tmp_path, fact()))[0] == 0
    assert not leftover.exists()
    assert set(os.listdir(folder)) == stay | {'facts.jsonl'}

    leftover.write_text('old')
    assert run('remove')[:2] == (0, {'removed': True})
    assert not leftover.exists()
    assert set(os.listdir(folder)) == stay

    leftover.write_text('old')
    assert run('remove')[:2] == (0, {'removed': False})
    assert not leftover.exists()
    assert set(os.listdir(folder)) == stay


def test_import_works_without_a_catalogue(tmp_path, monkeypatch, capsys):
    col = make_pair(tmp_path, extra_dump=DUMP)
    with closing(connect(col, col.parent / 'catalogue.db')) as db:
        c = Coll(db)
        c.link(c.item('sets', '8801-1'), '7777-1', kind='S')
    (col.parent / 'catalogue.db').unlink()
    monkeypatch.setenv('BW_DB_PATH', str(col))
    capsys.readouterr()
    code = cli.main(['trivia', 'import', given(tmp_path, fact('Syn own', '8801-1'), fact('Syn link', '7777-1'), fact('Syn missing', '1234-1')), '--json'])
    out, err = capsys.readouterr()
    assert code == 0, err
    assert json.loads(out) == {'facts': 3, 'sets': 3, 'unknown_sets': ['1234-1'], 'ambiguous': []}


def test_import_replace_and_remove_change_the_running_app(tmp_path, pair, run, client, coll):
    set_id = coll.item('sets', '8804-1')                                  # no catalogue facts
    assert run('import', given(tmp_path, fact('Syn old', '8804-1')))[0] == 0
    assert researched(page(client, set_id)) == ['Syn old']
    before = kept(pair).read_bytes()
    code, _, err = run('import', given(tmp_path, fact('Syn new', '8804-1')))
    assert code == 1 and 'There are researched facts already' in err and "brickwork trivia replace" in err
    assert kept(pair).read_bytes() == before
    assert run('replace', given(tmp_path, fact('Syn new', '8804-1')))[0] == 0
    assert researched(page(client, set_id)) == ['Syn new']
    assert run('remove')[1] == {'removed': True}
    assert not page(client, set_id).select('[data-module=trivia]')
    assert kept(pair).parent.is_dir()
    assert run('remove')[:2] == (0, {'removed': False})


def test_import_refuses_a_damaged_file_that_is_there(tmp_path, pair, run):
    kept(pair).parent.mkdir()
    kept(pair).write_text('not a fact')
    code, _, err = run('import', given(tmp_path, fact()))
    assert code == 1 and 'There are researched facts already' in err
    assert kept(pair).read_text() == 'not a fact'


BAD = {
    'no-text': without('text'), 'no-source': without('source'), 'no-date': without('date'), 'no-set': without('set'),
    'empty-text': json.dumps(fact('   ')),
    'http': line(source='http://example.org/'), 'capitals': line(source='HTTPS://example.org/'),
    'user': line(source='https://user@example.org/'), 'port': line(source='https://example.org:x/'),
    'no-host': line(source='https:///a'), 'one-label': line(source='https://localhost/a'), 'address': line(source='https://192.0.2.1/'),
    'script': line(source='javascript:alert(1)'), 'space': line(source='https://example.org/a b'),
    'backslash': line(source='https://example.org\\a'), 'long-source': line(source=SOURCE + 'a' * 2000),
    'no-version': line(number='8801'), 'no-such-day': line(date='2026-02-30'), 'day-first': line(date='30.11.2026'),
    'control': json.dumps(fact('Syn\x07bell')), 'bidi': json.dumps(fact('Syn \u202e bell')), 'long': json.dumps(fact('x' * 501)),
    'not-json': '{"set": ', 'list': '[1]', 'deep': '[' * 100_000,
    'repeated-key': '{"set": "8801-1", ' + line()[1:], 'unknown-key': line(note='Syn'), 'twice': json.dumps(fact()),
    'confidence-bool': line(confidence=True), 'confidence-nan': line(confidence=float('nan')), 'confidence-long': line(confidence='x' * 41),
}


@pytest.mark.parametrize('bad', BAD.values(), ids=BAD.keys())
def test_a_bad_line_refuses_the_whole_file(tmp_path, pair, run, bad):
    assert run('import', given(tmp_path, fact('Syn kept')))[0] == 0
    before = kept(pair).read_bytes()
    code, _, err = run('replace', given(tmp_path, fact(), bad))
    assert code == 1
    assert err.strip().splitlines()[-1].startswith('Web error: Line 2: '), err
    assert kept(pair).read_bytes() == before
    assert os.listdir(kept(pair).parent) == ['facts.jsonl']


@pytest.mark.parametrize('bad', [
    line(zzmarker='zzmarker'), line(source='http://zzmarker.example.org/'), line(number='zzmarker'), line(date='zzmarker'),
    json.dumps(fact('zzmarker\x07')), 'zzmarker{', '{"zzmarker": 1, "zzmarker": 2}',
])
def test_a_refusal_never_repeats_the_content(tmp_path, run, bad):
    code, _, err = run('import', given(tmp_path, fact(), bad))
    assert code == 1 and 'Line 2: ' in err
    assert 'zzmarker' not in err


@pytest.mark.parametrize('content, message', [
    (b'\xff\xfe', 'The file is not UTF-8 text'), (b'', 'The file holds no facts'), (b'\n \r\n', 'The file holds no facts'),
])
def test_a_file_without_facts_or_text_is_refused(content, message):
    with pytest.raises(ValueError, match=message):
        trivia_file.parse(content)


def test_the_limits_of_a_file(monkeypatch):
    two = (json.dumps(fact('Syn a')) + '\n' + json.dumps(fact('Syn b')) + '\n').encode()
    monkeypatch.setattr(trivia_file, 'MAX_LINES', 1)
    with pytest.raises(ValueError, match='The file holds more than 1 facts'):
        trivia_file.parse(two)
    monkeypatch.setattr(trivia_file, 'MAX_BYTES', 10)
    with pytest.raises(ValueError, match='The file is larger than'):
        trivia_file.parse(two)


@pytest.mark.parametrize('host', [
    '127.0x1', '0x7f.0.0.1', '0x7f000001', '2130706433', '0177.0.0.1', '127.1',
    'example.0x7f', 'example.1', 'example.org.', '127.0.0.1.', 'example.a1', 'example.c', 'example.xn--',
])
def test_non_name_hosts_are_refused(host):
    assert not trivia_file.is_plain_https(f'https://{host}/')


@pytest.mark.parametrize('host', ['example.org', 'a.example.org:8443', 'example.xn--p1ai', '1.example.org'])
def test_plain_name_hosts_are_accepted(host):
    assert trivia_file.is_plain_https(f'https://{host}/')


def test_a_bom_windows_lines_and_blank_lines_are_read():
    content = codecs.BOM_UTF8 + ('\r\n' + json.dumps(fact('  Syn a ', confidence=0.5)) + '\r\n\r\n').encode()
    assert trivia_file.parse(content) == [fact('Syn a', confidence=0.5, line=2)]
    with pytest.raises(ValueError, match='^Line 3: '):
        trivia_file.parse(('\n' + json.dumps(fact()) + '\nnope\n').encode())


def test_a_damaged_file_is_left_out_and_logged_once(pair, client, v2, coll, monkeypatch):
    set_id = coll.item('sets', '8801-1')
    assert item(v2, set_id)['researched'] is None                          # no file
    warnings = []
    monkeypatch.setattr(trivia_file.log, 'warning', lambda message, *args: warnings.append(message % args))
    kept(pair).parent.mkdir()
    kept(pair).write_text('zzmarker is no fact\n')
    for _ in range(2):
        assert not researched(page(client, set_id))
    assert item(v2, set_id)['researched'] is None and detail(v2, set_id)['researched'] is None
    assert warnings == [trivia_file.DAMAGED]


def test_a_set_without_researched_facts_and_a_part_answer_an_empty_list(tmp_path, run, v2, coll):
    assert run('import', given(tmp_path, fact()))[0] == 0
    for item_id in (coll.item('sets', '8802-1'), coll.item('parts', '990001')):
        assert item(v2, item_id)['researched'] == []
        assert detail(v2, item_id)['researched'] == []


def test_the_heading_stands_once_and_the_catalogue_comes_first(tmp_path, run, client, coll):
    assert run('import', given(tmp_path, fact('Syn alone', '8804-1'), fact('Syn after')))[0] == 0
    for number, text in (('8804-1', 'Syn alone'), ('8801-1', 'Syn after')):
        soup = page(client, coll.item('sets', number))
        assert [h.get_text(strip=True) for h in soup.select('h2')].count('Trivia') == 1
        assert researched(soup) == [text]
        assert soup.select('link[href*="bw-set-trivia"]')
    kinds = [li['data-fact'] for li in soup.select('[data-module=trivia] li')]
    assert len(kinds) == 5 and kinds[-1] == 'researched' and 'researched' not in kinds[:-1]


def test_the_link_and_the_text_are_escaped(tmp_path, run, client, coll):
    text, source = '<b>x</b> & "y"', 'https://Example.org/a"onmouseover="x'
    assert run('import', given(tmp_path, fact(text, source=source)))[0] == 0
    entry = page(client, coll.item('sets', '8801-1')).select_one('li[data-fact=researched]')
    assert entry.strong.get_text() == text and not entry.select('b')
    link = entry.a
    assert link['href'] == source and not link.has_attr('onmouseover')
    assert link.get_text().strip().startswith('Source: example.org')
    assert link['rel'] == ['noreferrer', 'noopener'] and link['target'] == '_blank'
    assert link.select_one('[aria-hidden=true]').get_text() == '↗'


def test_the_file_is_read_again_only_when_it_changed(tmp_path, run, client, coll, monkeypatch):
    set_id = coll.item('sets', '8801-1')
    assert run('import', given(tmp_path, fact('Syn old')))[0] == 0
    calls, real = [], trivia_file.parse
    monkeypatch.setattr(trivia_file, 'parse', lambda content: calls.append(1) or real(content))
    assert researched(page(client, set_id)) == ['Syn old']
    assert researched(page(client, set_id)) == ['Syn old']
    assert len(calls) == 1
    assert run('replace', given(tmp_path, fact('Syn new')))[0] == 0
    calls.clear()
    assert researched(page(client, set_id)) == ['Syn new']
    assert len(calls) == 1


def test_no_address_is_opened(tmp_path, run, client, coll, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('network forbidden')

    set_id = coll.item('sets', '8801-1')
    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    code, _, err = run('import', given(tmp_path, fact()))
    assert code == 0, err
    assert researched(page(client, set_id)) == ['Syn fact one']


def test_a_new_catalogue_file_keeps_the_facts(tmp_path, pair, run, client, coll):
    set_id = coll.item('sets', '8801-1')
    assert run('import', given(tmp_path, fact()))[0] == 0
    shutil.copy(pair.parent / 'catalogue.db', tmp_path / 'new-catalogue.db')
    os.replace(tmp_path / 'new-catalogue.db', pair.parent / 'catalogue.db')
    assert researched(page(client, set_id)) == ['Syn fact one']


def test_a_rebuild_leaves_the_facts_alone(tmp_path, monkeypatch, capsys):
    world = World(tmp_path)
    world.make_download('2026-10-23')
    world.run(capsys, 'import')
    monkeypatch.setenv('BW_DB_PATH', str(world.col))
    assert cli.main(['trivia', 'import', given(tmp_path, fact(number='6081-1')), '--json']) == 0
    before = kept(world.col).read_bytes()
    world.make_download('2026-10-24')
    world.run(capsys, 'rebuild')
    assert kept(world.col).read_bytes() == before
    with closing(connect(world.col, world.cat)) as db:
        assert trivia_file.facts_for(db, ids(world.cat)['6081-1']) == body('Syn fact one')


def members(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return [(name, archive.read(name)) for name in archive.namelist()]


def test_the_facts_are_in_no_export_backup_or_move_file(tmp_path, pair, run, client, coll):
    coll.add_copy('8801-1')
    secret = 'Syn invented lantern fact'
    assert run('import', given(tmp_path, fact(secret)))[0] == 0
    files = [own_export.build(coll.db)['content'], client.get('/workbench/sync/export/complete/file').data]
    assert auto_backup.run_once(pair, auto_backup.DAY) == 'written'
    backups = list((pair.parent / 'backup').glob('*.zip'))
    assert backups
    (tmp_path / 'moved').mkdir()
    files += [backup.read_bytes() for backup in backups] + [move.export(pair, tmp_path / 'moved').read_bytes()]
    for content in files:
        found = members(content)
        assert found
        for name, data in found:
            assert 'facts.jsonl' not in name
            assert secret.encode() not in data and b'facts.jsonl' not in data, name


def test_a_read_only_instance_refuses_all_three(tmp_path, pair, run, monkeypatch):
    assert run('import', given(tmp_path, fact()))[0] == 0
    before = kept(pair).read_bytes()
    monkeypatch.setenv('BW_READ_ONLY', '1')
    for args in (('import', given(tmp_path, fact('Syn other'))), ('replace', given(tmp_path, fact('Syn other'))), ('remove',)):
        code, _, err = run(*args)
        assert code == 1 and 'Read only instance' in err, args
    assert kept(pair).read_bytes() == before


LOCK_HOLDER = (
    'import fcntl, sys\n'
    'with open(sys.argv[1], "a+b") as stream:\n'
    '    fcntl.flock(stream, fcntl.LOCK_EX)\n'
    '    sys.stdout.write("held\\n")\n'
    '    sys.stdout.flush()\n'
    '    sys.stdin.readline()\n'
)


def lock_file(pair):
    return pair.with_name(pair.name + '.trivia.lock')


def start_holder(path):
    """A child process that holds an exclusive flock on `path` until it receives a line on stdin or is closed."""
    process = subprocess.Popen(
        [sys.executable, '-c', LOCK_HOLDER, str(path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        selector = selectors.DefaultSelector()
        try:
            selector.register(process.stdout, selectors.EVENT_READ)
            if not selector.select(timeout=5):
                raise AssertionError('lock holder did not signal in time')
        finally:
            selector.close()
        line = process.stdout.readline()
        assert line.strip() == 'held', f'lock holder failed: {line!r} {process.stderr.read()!r}'
    except BaseException:
        stop_holder(process)
        raise
    return process


def stop_holder(process):
    try:
        if process.poll() is None:
            try:
                process.stdin.write('\n')
                process.stdin.flush()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()


@pytest.mark.parametrize('action', ('import', 'replace', 'remove'))
def test_a_held_lock_refuses_all_three_commands(tmp_path, pair, run, monkeypatch, action):
    monkeypatch.setattr(trivia_file, 'LOCK_WAIT', 0.25)
    folder = kept(pair).parent
    if action != 'import':
        assert run('import', given(tmp_path, fact('Syn kept')))[0] == 0
    else:
        folder.mkdir(exist_ok=True)
    before = kept(pair).read_bytes() if kept(pair).exists() else None
    leftover = folder / '.facts.jsonl.123.0a1b2c3d'
    leftover.write_text('old')
    args = (action,) if action == 'remove' else (action, given(tmp_path, fact('Syn new')))
    message = 'Another trivia command is running. Nothing was changed. Try again when it has finished.'
    holder = start_holder(lock_file(pair))
    try:
        code, _, err = run(*args)
    finally:
        stop_holder(holder)
    assert code != 0 and message in err
    assert (kept(pair).read_bytes() if kept(pair).exists() else None) == before
    assert leftover.read_text() == 'old'
    assert lock_file(pair).is_file() and not (folder / lock_file(pair).name).exists()
    code, _, err = run(*args)
    assert code == 0, err
    assert not leftover.exists()
    assert lock_file(pair).is_file()


def test_a_command_waits_for_the_lock_and_succeeds_when_it_is_released(tmp_path, pair, run, monkeypatch):
    monkeypatch.setattr(trivia_file, 'LOCK_WAIT', 5)
    args = ('import', given(tmp_path, fact('Syn waited')))
    holder = start_holder(lock_file(pair))
    timer = threading.Timer(0.25, stop_holder, args=(holder,))
    timer.start()
    try:
        code, answer, err = run(*args)
    finally:
        timer.cancel()
        timer.join(timeout=5)
        stop_holder(holder)
    assert code == 0, err
    assert answer == {'facts': 1, 'sets': 1, 'unknown_sets': [], 'ambiguous': []}
    assert kept(pair).is_file()


def test_a_merged_rebrickable_set_shows_on_the_survivor_until_unmerged(tmp_path, run, client, v2, coll):
    survivor = coll.item('sets', '8804-1')
    loser = coll.local('set', 'Syn merged rebrickable', born_key='9001-1', namespace='sets', provider='rebrickable')
    merge_id = merge.merge(coll.db, loser, survivor, via='cli')['merge_id']
    coll.db.commit()
    code, answer, err = run('import', given(tmp_path, fact('Syn merged fact', '9001-1'), fact('Syn own fact', '8804-1')))
    assert code == 0, err
    assert answer == {'facts': 2, 'sets': 2, 'unknown_sets': [], 'ambiguous': []}
    assert researched(page(client, survivor)) == ['Syn merged fact', 'Syn own fact']
    assert item(v2, survivor)['researched'] == body('Syn merged fact', 'Syn own fact')
    merge.unmerge(coll.db, merge_id)
    coll.db.commit()
    assert researched(page(client, survivor)) == ['Syn own fact']
    assert item(v2, survivor)['researched'] == body('Syn own fact')


def test_a_chain_of_two_merges_shows_on_the_survivor(tmp_path, run, client, v2, coll):
    survivor = coll.item('sets', '8804-1')
    middle = coll.local('set', 'Syn middle', born_key='9002-1', namespace='sets', provider='rebrickable')
    third = coll.local('set', 'Syn third', born_key='9003-1', namespace='sets', provider='rebrickable')
    merge.merge(coll.db, third, middle, via='cli')
    second_merge = merge.merge(coll.db, middle, survivor, via='cli')['merge_id']
    coll.db.commit()
    code, answer, err = run('import', given(tmp_path, fact('Syn chain', '9003-1')))
    assert code == 0, err
    assert answer == {'facts': 1, 'sets': 1, 'unknown_sets': [], 'ambiguous': []}
    assert researched(page(client, survivor)) == ['Syn chain']
    assert item(v2, survivor)['researched'] == body('Syn chain')
    merge.unmerge(coll.db, second_merge)
    coll.db.commit()
    assert researched(page(client, survivor)) == []
    assert item(v2, survivor)['researched'] == []
    assert item(v2, middle)['researched'] == body('Syn chain')


def test_a_merged_bricklink_set_and_same_text_under_both_numbers(tmp_path, run, client, v2, coll):
    survivor = coll.item('sets', '8804-1')
    loser = coll.local('set', 'Syn merged bricklink', born_key='9004-1', namespace='S', provider='bricklink')
    merge_id = merge.merge(coll.db, loser, survivor, via='cli')['merge_id']
    coll.db.commit()
    other = 'https://example.org/other'
    code, answer, err = run('import', given(
        tmp_path,
        fact('Syn shared', '9004-1'),
        fact('Syn middle', '8804-1'),
        fact('Syn shared', '8804-1', source=other),
        fact('Syn only merged', '9004-1'),
    ))
    assert code == 0, err
    assert answer == {'facts': 4, 'sets': 2, 'unknown_sets': [], 'ambiguous': []}
    assert researched(page(client, survivor)) == ['Syn shared', 'Syn middle', 'Syn only merged']
    assert item(v2, survivor)['researched'] == body('Syn shared', 'Syn middle', 'Syn only merged')
    merge.unmerge(coll.db, merge_id)
    coll.db.commit()
    assert researched(page(client, survivor)) == ['Syn middle', 'Syn shared']
    assert item(v2, survivor)['researched'] == [
        {'text': 'Syn middle', 'source': SOURCE, 'date': '2026-11-30'},
        {'text': 'Syn shared', 'source': other, 'date': '2026-11-30'},
    ]
