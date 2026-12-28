"""The sync pages of the static demo: the real world exported with and without the second pass."""
import base64
import copy
import json
import os
import random
import re
import socket
import subprocess
from types import SimpleNamespace

import pytest

from brickwork.demo import export, frames_rebrickable, showcase
from tests import rendered

BASE = '/brick-work/demo/'
# Each fixture is an export of the real world (about 45 s): one group, so one worker builds each once
pytestmark = pytest.mark.xdist_group('demo_sync')
HUB = '/workbench/sync'
RUNS = [frames_rebrickable.DEMO_PATHS[name] for name in ('preview', 'result')]
LINKS = re.compile(r'<a\s[^>]*href="([^"]*)"[^>]*>\s*(Preview|Result)\s*</a>')
# The person's own settings, set for both exports so that they compare like with like; the secret is a valid key the app could read
OWN = {'BW_REBRICKABLE_API_KEY': 'own-recognisable-api-key', 'BW_SECRET_KEY': base64.urlsafe_b64encode(b'recognisable-secret-key-32bytes!').decode(),
       'BW_REBRICKABLE_USER_TOKEN': 'ownrecognisableusertoken9876543210'}


def fake_state():
    fake = frames_rebrickable.FAKE
    return copy.deepcopy((fake.calls, fake.lists, fake.lost))


def build(out, second_pass):
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(repr((args, kwargs)))   # recorded, so an attempt whose error is swallowed still fails the test
        raise OSError('the network is blocked in this test')

    with pytest.MonkeyPatch.context() as patch:
        for name, value in OWN.items():
            patch.setenv(name, value)
        if not second_pass:
            patch.setattr(export, 'sync_pages', lambda client, base, store: {})
        for target, name in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'), (socket, 'create_connection'), (socket, 'getaddrinfo')):
            patch.setattr(target, name, refuse)
        before = fake_state()
        with showcase.seeded_uuids(random.Random(1962)):       # random row ids change the order of rows: both exports draw the same
            manifest = export.export(out, BASE, world='real')
        return SimpleNamespace(out=out, manifest=manifest, attempts=attempts, fake_before=before, fake_after=fake_state(),
                               env={name: os.environ.get(name) for name in OWN})


@pytest.fixture(scope='module')
def full(tmp_path_factory):
    return build(tmp_path_factory.mktemp('demo-sync') / 'site', True)


@pytest.fixture(scope='module')
def plain(tmp_path_factory):
    return build(tmp_path_factory.mktemp('demo-sync-plain') / 'site', False)


def page(site, key):
    return (site.out / site.manifest['pages'][key] / 'index.html').read_text(encoding='utf-8')


def files(out):
    return {p.relative_to(out).as_posix(): p for p in out.rglob('*') if p.is_file()}


def steady(path):
    """A file's bytes without the values that differ in every render: the CSRF token, the footer's request time and the time a copy got its parts."""
    data = re.sub(rb'\b[0-9a-f]{64}\b', b'CSRF', path.read_bytes())
    data = re.sub('(Rebrickable · )[0-9.]+ ?m?s'.encode(), rb'\1TIME', data)
    return re.sub(rb'("materialised_at": ")[^"]+', rb'\1T', data)


def differences(names, one, other):
    """{name: the two sides around the first differing byte} of the files whose steady bytes differ, so a failure says what differs."""
    found = {}
    for name in sorted(names):
        a, b = steady(one[name]), steady(other[name])
        if a != b:
            at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            found[name] = (a[max(at - 120, 0):at + 80], b[max(at - 120, 0):at + 80])
    return found


def test_the_hub_the_preview_and_the_result_are_exported(full):
    pages = full.manifest['pages']
    assert {k for k in pages if k.startswith(HUB)} == {HUB, *RUNS, *export.FILE_PAGES}
    for key in (HUB, *RUNS, *export.FILE_PAGES):
        assert (full.out / pages[key] / 'index.html').is_file(), key


def test_the_hub_links_to_both_runs(full):
    links = LINKS.findall(page(full, HUB))
    assert sorted(label for _, label in links) == ['Preview', 'Result']
    for href, label in links:
        assert href != '#demo-not-included' and href.startswith(BASE)
        assert href == BASE + full.manifest['pages'][frames_rebrickable.DEMO_PATHS[label.lower()]]
        assert (full.out / href.removeprefix(BASE) / 'index.html').is_file()
    template = (export.ROOT / 'templates/web/toni/web/bw_sync_hub.html').read_text(encoding='utf-8')
    assert not LINKS.search(template)
    assert frames_rebrickable.RUN_PREVIEW not in template and frames_rebrickable.RUN_RESULT not in template


def test_without_the_second_pass_there_are_no_runs(plain):
    assert {k for k in plain.manifest['pages'] if k.startswith(HUB)} == {HUB}
    assert not LINKS.search(page(plain, HUB))
    assert [n for n in files(plain.out) if n.startswith('workbench/sync/')] == ['workbench/sync/index.html']


def test_every_other_file_is_the_same_with_and_without_the_second_pass(full, plain):
    with_runs, without = files(full.out), files(plain.out)
    outside = {n for n in with_runs if not n.startswith('workbench/sync/')}
    assert outside == {n for n in without if not n.startswith('workbench/sync/')}
    compared = outside - {'demo-shim.js', 'demo-manifest.json'}
    assert any(n.startswith('planning/order-missing-parts/') for n in compared)
    assert any(n.startswith('collection/item/') and re.search(rb'(?i)\bmissing\b', with_runs[n].read_bytes()) for n in compared)
    different = differences(compared, with_runs, without)
    assert not different, f'{len(different)} files differ, for example {list(different.items())[:3]}'
    manifest = json.loads(steady(with_runs['demo-manifest.json']))
    shim = steady(with_runs['demo-shim.js'])
    assert manifest.pop('sync_note') == export.SYNC_NOTE
    note = f', "sync_note": {json.dumps(export.SYNC_NOTE)}'.encode()
    assert note in shim
    shim = shim.replace(note, b'')
    for key in (*RUNS, *export.FILE_PAGES):
        folder = manifest['pages'].pop(key)
        entry = f', {json.dumps(key)}: {json.dumps(folder)}'.encode()
        assert entry in shim
        shim = shim.replace(entry, b'')
    assert manifest == json.loads(steady(without['demo-manifest.json']))
    assert shim == steady(without['demo-shim.js'])


def test_the_exports_never_touch_the_network(full, plain):
    assert full.attempts == [] and plain.attempts == []


def test_the_export_with_the_runs_is_clean(full):
    assert export.check(full.out) == []


def test_the_runs_show_the_invented_account_and_no_secret(full):
    preview, result = (re.sub(r'<[^>]+>', '', page(full, key)) for key in RUNS)
    assert '7938-1' in preview and '7213-1' in preview
    assert '1 sent' in result.lower()
    assert '12 Oct' in preview and '12 Oct' in result
    for name, path in files(full.out).items():
        if path.suffix not in export.TEXT:
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        for secret in frames_rebrickable.ENV.values():
            assert secret not in text, name
        if name.startswith('workbench/sync/'):
            assert '31109-1' not in text and '21318-1' not in text, name


def test_the_persons_own_settings_stay_out_and_come_back(full):
    for name, path in files(full.out).items():
        data = path.read_bytes()
        for value in OWN.values():
            assert value.encode() not in data, name
    assert full.env == OWN


def test_the_shared_fake_is_untouched(full):
    assert full.fake_after == full.fake_before


def test_every_image_of_the_runs_is_in_the_export(full):
    for key in RUNS:                                             # the app draws no set pictures there, only the logo
        sources = re.findall(r'<img[^>]*\ssrc="([^"]*)"', page(full, key))
        assert sources, key
        for source in sources:
            assert source.startswith(BASE) and (full.out / source.removeprefix(BASE).split('?')[0]).is_file(), source


def test_a_result_with_a_failed_row_stops_the_export(monkeypatch, tmp_path):
    from brickwork.core.sync import run as sync_run
    real = sync_run.apply

    def one_failed(*args, **kwargs):
        run = real(*args, **kwargs)
        run['stages']['send']['counts'] = {'sent': 0, 'failed': 1}
        return run
    monkeypatch.setattr(sync_run, 'apply', one_failed)
    with pytest.raises(RuntimeError, match='not the expected one'):
        export.export(tmp_path / 'site', BASE, world='real')
    assert not (tmp_path / 'site').exists()


def test_the_bricklink_card_leads_to_import_and_export(full, plain):
    card = page(full, HUB).split('data-sync-site="bricklink"', 1)[1].split('</section>', 1)[0]
    href = re.search(r'<a\s[^>]*href="([^"]*)"[^>]*>Import &amp; export</a>', card)[1]
    assert href == BASE + full.manifest['pages']['/workbench/sync/import']
    assert 'Import &amp; export</a>' not in page(plain, HUB)


def test_only_the_pages_of_the_invented_account_say_so():
    """The banner's sentence, chosen in shim.js (run in Node): the owner's words on the hub and the runs, today's note everywhere else."""
    node = rendered.need_node()
    shim = (export.ROOT / 'brickwork/demo/shim.js').read_text(encoding='utf-8')
    key_js = shim[shim.index('  const keyOf = href => {'):shim.index('  const isPage')]
    choice = shim[shim.index('    const onSync = '):shim.index("    const install = document")]
    shown = {}
    for key in (HUB, *RUNS, *export.FILE_PAGES, '/collection/sets'):
        for note in (export.SYNC_NOTE, None):
            program = (f"const base = '/demo/', demo = {json.dumps({'sync_note': note})}, said = [], bar = {{append: t => said.push(t)}};\n"
                       f"const location = {{href: 'https://demo.test/demo{key}/', origin: 'https://demo.test'}};\n{key_js}{choice}console.log(said.join());")
            shown[key, note] = subprocess.run([node, '-e', program], capture_output=True, text=True, check=True).stdout.strip()
    usual = 'Demo with sample data, changes are not saved.'
    assert export.SYNC_NOTE == 'Demo with an invented Rebrickable account: nothing is sent or saved.'
    assert all(text == (export.SYNC_NOTE if note and key in (HUB, *RUNS) else usual) for (key, note), text in shown.items()), shown
