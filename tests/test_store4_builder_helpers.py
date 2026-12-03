"""Characterisation of the catalogue builders' small shared helpers (#953): the evidence digests, the name key and the build
stamps, as literal values captured before the duplicates were merged."""
from brickwork.store4.builder import build
from brickwork.store4.bricklink_list import import_bricklink
from brickwork.store4.reconcile import reconcile
from tests.store4_dump import SETS, write_dump, write_mappings
from tests.test_store4_bricklink import ITEMS, LINKS, Pair, write_xml
from tests.test_store4_reconcile import COLORS, q, tables

ODD = ('7777-1', 'Mixed  CASE   Name  Set', '1999', '186', '3', '')


def _ticks():
    n = iter(range(100))
    return lambda: f'2026-11-0{next(n) + 1}T00:00:00.000Z'


def test_digests_name_keys_and_stamps_are_unchanged(tmp_path):
    maps = write_mappings(tmp_path / 'maps', colors=COLORS, parts=LINKS)
    dump = write_dump(tmp_path / 'd1', **{**tables(), 'sets': SETS + [ODD]})
    target = tmp_path / 'catalogue.db'
    build(dump, target, app_version='t', now=_ticks(), mappings_dir=maps)
    import_bricklink(target, write_xml(tmp_path / 'bl', ITEMS + [('S', '7777-1', 'Mixed  CASE   Name  Set')]), app_version='t', now=_ticks())

    def rows(sql):
        return [tuple(r.values()) for r in q(target, sql)]

    assert rows('SELECT provider_kind, provider_key, origin, evidence_digest FROM item_link ORDER BY 1, 2, 3') == [('B', '5001', 'bricklink_list', '96a9677029772ca3ed0214734a5ef300c84ccae538a923a500c280ca0bff8080'),
 ('G', '5002', 'bricklink_list', 'fd333099e6072591113a2742d9c9d1aa8e7755869e9a1ce7a2aa6c2e4028ffe9'),
 ('P', '3001', 'bricklink_list', '3acbb963db273b6559db4b4d015240933e8ddc0fa8aafb40912ad7b449dec5d5'),
 ('P', '3023', 'shipped', '7ba7db5985cdc97f104d9de8d23538c46064429d5da71543c456af1ce18c54f7'),
 ('P', '970c00', 'rule', '5f2e958249c6ef8b5df6e5e75cc14a2a3acab43b447e6b1ae9d5e43230dcb3d3'),
 ('P', '970c11', 'rule', '68be29a8cd55be9c23d0d53146221cacdf03d6c387155235498956b3ef87d1be'),
 ('S', '5003-1', 'rule', 'cb23b2771a6be647409181bc544500e2b4411fe7dc544373007ffba7cccbf707'),
 ('S', '6081-1', 'bricklink_list', 'a46910f3f9616f1f0e04097b2d5cc852c72675b1772d582fde98e83de9fcbf07'),
 ('S', '7777-1', 'bricklink_list', 'c02b572229b2241486e31c498c7554567905dadeefdc5c692e05a0d067e710fc'),
 ('S', '9999-1', 'rule', '50e2cfbd6545cac2486268b0ea04e8d98d6b232fd31ea178fd63ca478a529c4b')]
    assert rows('SELECT color_id, provider, provider_key, status, inverse_preferred, build_id FROM color_link ORDER BY 1, 2, 3') == [(3, 'bricklink', '11', 'matched', 0, 1), (4, 'bricklink', '5', 'matched', 0, 1), (5, 'bricklink', '1', 'matched', 0, 1)]
    assert rows("SELECT born_key, name_key FROM item WHERE born_key='7777-1'") == [('7777-1', 'mixed case name set')]
    assert rows("SELECT item_no, name_key FROM bricklink_item WHERE item_no='7777-1'") == [('7777-1', 'mixed case name set')]
    assert rows('SELECT id, kind, started_at, finished_at FROM build ORDER BY id') == [(1, 'rebrickable_dump', '2026-11-01T00:00:00.000Z', '2026-11-02T00:00:00.000Z'),
 (2, 'bricklink_list', '2026-11-01T00:00:00.000Z', '2026-11-02T00:00:00.000Z')]


def test_same_number_candidate_evidence(tmp_path):
    p = Pair(tmp_path)
    try:
        reconcile(p.db)
        rows = p.sql("SELECT provider_kind, provider_key, evidence_digest FROM item_link WHERE method='same_number' ORDER BY 1, 2")
    finally:
        p.db.close()
    assert [tuple(r.values()) for r in rows] == [('B', '5001', '96a9677029772ca3ed0214734a5ef300c84ccae538a923a500c280ca0bff8080'),
 ('B', '5005', 'ec0931619d5ba995f314b91dd7a8d79cad8939d26f2d0f80dc79432083035f9f'),
 ('P', '3001', '3acbb963db273b6559db4b4d015240933e8ddc0fa8aafb40912ad7b449dec5d5')]
