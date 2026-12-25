"""#1471 slice 1 (of #1346): the official alternate models of a set, and what a copy lacks for each."""
from contextlib import closing
import dataclasses
import json
from pathlib import Path

import pytest

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.store4 import copies
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_api2_reads import full  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_match import _set_inventory_lines, _setup_figures, _writable, ties_env  # noqa: F401

BOX4 = 0        # fixture positions: a box in colour 4, a box in colour 2, and the piece the set's list does not have (untied)
BOX2 = 3
COMBO = 7
KEYS = {
    'model_id', 'title', 'author', 'licence', 'omr_url', 'origin', 'link', 'flags', 'result', 'missing', 'damaged', 'missing_figures',
    'figure_parts_missing', 'figure_parts_damaged', 'not_matched', 'file_lacks_parts', 'copy_checked',
}


def _alternate(env, picks, *, flags=('alternate',), position=1, keep_places=False):
    """Add a ready alternate whose sidecar holds the fixture's instances at `picks` (a hand-made `inst`); returns its id."""
    db = env['db']
    model = add_model(db, env['set_id'], state='ready', fixture='model3d_ties', flags=list(flags), position=position)
    models_dir = Path(media_root(db)) / 'data' / 'models'
    path = models_dir / f"{model['id']}.bw.json"
    sc = json.loads(path.read_text(encoding='utf-8'))
    base = sc['inst']
    sc['inst'] = [list(base[pos]) for pos in picks]
    if not keep_places:
        sc['places'] = []
    path.write_text(json.dumps(sc), encoding='utf-8')
    (models_dir / f"{model['id']}.place.json").unlink(missing_ok=True)      # read the placements again
    db.commit()
    return model['id']


def _line(env, quantity):
    """The set's list: `quantity` boxes in colour 4, the other lines as the fixture has them."""
    with closing(_writable(env['pair'])) as cat:
        _set_inventory_lines(cat, env['inv_id'], [(env['box_id'], env['c4'], 0, quantity)] + env['base_lines'][1:])


def _copy(env, *, checked=True):
    """A copy of the set; `checked` stores completeness 'complete'."""
    env['db'].commit()
    receipt = copies.create_copy(env['db'], env['set_id'], {'source': 'rebrickable'}, via='cli', completeness='complete' if checked else None)
    return receipt['copy']['id']


def _mark(env, copy_id, missing=0, damaged=0):
    env['db'].execute(
        'UPDATE main.copy_part SET missing=?, damaged=? WHERE copy_id=? AND item_id=? AND color_id=? AND copy_figure_id IS NULL AND is_spare=0',
        (missing, damaged, copy_id, env['box_id'], env['c4']),
    )
    env['db'].commit()


def _entry(env, copy_id=None):
    entries = models3d.other_models(env['db'], env['set_id'], copy_id=copy_id)
    assert len(entries) == 1
    return entries[0]


def test_1_a_set_with_only_a_main_model_has_no_others(ties_env):
    assert models3d.other_models(ties_env['db'], ties_env['set_id']) == []


def test_2_a_pending_alternate_is_not_listed(ties_env):
    db = ties_env['db']
    add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', flags=['alternate'], position=1)
    db.commit()
    assert models3d.other_models(db, ties_env['set_id']) == []


def test_3_shown_is_left_out_and_the_rest_keep_position_order(ties_env):
    db, set_id = ties_env['db'], ties_env['set_id']
    late = _alternate(ties_env, [BOX4] * 2, position=2)
    early = _alternate(ties_env, [BOX4] * 2, position=1)
    assert [e['model_id'] for e in models3d.other_models(db, set_id)] == [early, late]
    assert [e['model_id'] for e in models3d.other_models(db, set_id, shown=early)] == [late]


def test_4_without_a_copy_the_result_and_counts_are_none(ties_env):
    _alternate(ties_env, [BOX4] * 4, flags=('alternate', 'missing_parts'))
    entry = _entry(ties_env)
    assert set(entry) == KEYS
    assert entry['flags'] == ['alternate', 'missing_parts']
    assert entry['file_lacks_parts'] is True
    for key in ('result', 'missing', 'damaged', 'missing_figures', 'figure_parts_missing', 'figure_parts_damaged', 'not_matched', 'copy_checked'):
        assert entry[key] is None
    assert models3d.other_model_text(entry) == (None, [])


def test_5_a_gap_the_unused_pieces_cover_is_no_gap(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4)
    copy_id = _copy(ties_env)
    _mark(ties_env, copy_id, missing=2)
    entry = _entry(ties_env, copy_id)
    assert (entry['missing'], entry['not_matched']) == (0, 0)
    assert entry['result'] == 'complete'


def test_6_seven_missing_of_ten_leave_one_the_alternate_needs(ties_env):
    # rule 3a: 10 - 4 used = 6 pieces the model does not need take the gaps first, so 7 - 6 = 1 is left
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4)
    copy_id = _copy(ties_env)
    _mark(ties_env, copy_id, missing=7)
    entry = _entry(ties_env, copy_id)
    assert (entry['missing'], entry['damaged'], entry['not_matched']) == (1, 0, 0)
    assert entry['result'] == 'missing'


def test_7_missing_and_damaged_are_counted_apart(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4)
    copy_id = _copy(ties_env)
    _mark(ties_env, copy_id, missing=7, damaged=3)
    entry = _entry(ties_env, copy_id)
    assert (entry['missing'], entry['damaged']) == (1, 3)
    assert models3d.other_model_text(entry)[0] == '1 part missing · 3 damaged'
    _mark(ties_env, copy_id, damaged=7)
    entry = _entry(ties_env, copy_id)
    assert (entry['missing'], entry['damaged']) == (0, 1)
    assert entry['result'] == 'missing'
    assert models3d.other_model_text(entry)[0] == '1 damaged'


def test_8_an_untied_piece_makes_it_uncertain(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4 + [COMBO])
    copy_id = _copy(ties_env)
    entry = _entry(ties_env, copy_id)
    assert (entry['not_matched'], entry['result']) == (1, 'uncertain')
    _mark(ties_env, copy_id, missing=7)
    entry = _entry(ties_env, copy_id)
    assert (entry['not_matched'], entry['missing'], entry['result']) == (1, 1, 'missing_uncertain')


def test_9_instances_over_the_quantity_add_the_excess_to_not_matched(ties_env):
    _line(ties_env, 3)
    _alternate(ties_env, [BOX4] * 5)
    copy_id = _copy(ties_env)
    entry = _entry(ties_env, copy_id)
    assert entry['not_matched'] == 2
    assert entry['result'] == 'uncertain'


def test_10_a_model_file_that_lacks_parts_never_reads_complete(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4, flags=('alternate', 'missing_parts'))
    copy_id = _copy(ties_env)
    entry = _entry(ties_env, copy_id)
    assert entry['result'] == 'none_found'
    assert models3d.other_model_text(entry) == ('No missing parts found', ['The model file itself lacks parts.'])
    _mark(ties_env, copy_id, missing=7)
    entry = _entry(ties_env, copy_id)
    assert entry['result'] == 'missing'
    assert models3d.other_model_text(entry) == ('1 part missing', ['The model file itself lacks parts.'])


def test_11_an_unchecked_copy_is_never_complete(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4)
    copy_id = _copy(ties_env, checked=False)
    entry = _entry(ties_env, copy_id)
    assert (entry['result'], entry['copy_checked']) == ('none_found', False)
    assert models3d.other_model_text(entry) == ('No missing parts found', ['This copy is not checked to the end.'])

    ties_env['db'].execute('UPDATE main.copy SET checked_by=? WHERE id=?', ('rebrickable', copy_id))
    ties_env['db'].commit()
    entry = _entry(ties_env, copy_id)
    assert (entry['result'], entry['copy_checked']) == ('complete', True)


def test_11_an_unchecked_copy_with_an_untied_piece_gets_both_notes(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4 + [COMBO])
    copy_id = _copy(ties_env, checked=False)
    entry = _entry(ties_env, copy_id)
    assert entry['result'] == 'uncertain'
    assert models3d.other_model_text(entry) == (
        'Not certain',
        ["1 piece could not be matched to the set's part list.", 'This copy is not checked to the end.'],
    )


def test_12_a_checked_incomplete_copy_whose_gap_the_alternate_does_not_need_is_complete(ties_env):
    _line(ties_env, 10)
    _alternate(ties_env, [BOX4] * 4)
    db = ties_env['db']
    db.commit()
    copy_id = copies.create_copy(db, ties_env['set_id'], {'source': 'rebrickable'}, via='cli', completeness='incomplete')['copy']['id']
    db.execute('UPDATE main.copy SET checked_by=? WHERE id=?', ('rebrickable', copy_id))
    db.commit()
    _mark(ties_env, copy_id, missing=2)
    entry = _entry(ties_env, copy_id)
    assert (entry['missing'], entry['copy_checked'], entry['result']) == (0, True, 'complete')


def _figure_env(ties_env, monkeypatch):
    """Two figures on the set's list (A twice, B once) and an alternate that is the fixture with its two untied pieces made boxes."""
    real = copies.build_target
    _setup_figures(ties_env, monkeypatch)
    patched = copies.build_target

    def build(db, item_id, choice):                     # the figures of `_setup_figures`, in the real Target `create_copy` needs
        base = real(db, item_id, choice)
        figures = []
        for fig in patched(db, item_id, choice).figures:
            version = db.execute(
                'SELECT version FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL', (fig.item_id,),
            ).fetchone()[0]
            figures.append(copies.FigureTarget(fig.item_id, fig.quantity, 'rebrickable', version=version, digest=fig.digest, parts=fig.parts))
        return dataclasses.replace(base, figures=figures)

    monkeypatch.setattr(copies, 'build_target', build)
    _line(ties_env, 5)
    _alternate(ties_env, [BOX4 if pos in (7, 13) else pos for pos in range(41)], keep_places=True)
    return _copy(ties_env)


def test_13_a_missing_figure_counts_as_a_figure_not_a_part(ties_env, monkeypatch):
    copy_id = _figure_env(ties_env, monkeypatch)
    ties_env['db'].execute('UPDATE main.copy_figure SET missing=1 WHERE copy_id=? AND item_id=?', (copy_id, ties_env['fig_id']))
    ties_env['db'].commit()
    entry = _entry(ties_env, copy_id)
    assert (entry['missing_figures'], entry['missing'], entry['damaged']) == (1, 0, 0)
    assert entry['not_matched'] == 0
    assert entry['result'] == 'missing'
    assert models3d.other_model_text(entry)[0] == '1 minifigure missing'


@pytest.mark.parametrize('column, key, line', [
    ('missing', 'figure_parts_missing', 'minifigure parts missing'),
    ('damaged', 'figure_parts_damaged', 'minifigure parts damaged'),
])
def test_14_a_figure_that_is_there_with_a_bad_part(ties_env, monkeypatch, column, key, line):
    copy_id = _figure_env(ties_env, monkeypatch)
    ties_env['db'].execute(
        f'UPDATE main.copy_part SET {column}=1 WHERE id=(SELECT min(id) FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NOT NULL AND is_spare=0)',
        (copy_id,),
    )
    ties_env['db'].commit()
    entry = _entry(ties_env, copy_id)
    assert entry[key] is True
    assert (entry['missing_figures'], entry['missing'], entry['damaged']) == (0, 0, 0)
    assert entry['result'] == 'missing'
    assert models3d.other_model_text(entry)[0] == line


def test_15_a_failed_main_model_leaves_the_alternates_listed(ties_env):
    db = ties_env['db']
    alt = _alternate(ties_env, [BOX4] * 4)
    db.execute("UPDATE set_model SET state='failed', glb_path=NULL WHERE id=?", (ties_env['model_id'],))
    db.commit()
    assert [e['model_id'] for e in models3d.other_models(db, ties_env['set_id'])] == [alt]


def test_17_a_ready_row_without_a_sidecar_is_left_out(ties_env):
    db = ties_env['db']
    alt = _alternate(ties_env, [BOX4] * 4)
    assert len(models3d.other_models(db, ties_env['set_id'])) == 1
    (Path(media_root(db)) / 'data' / 'models' / f'{alt}.bw.json').unlink()
    assert models3d.other_models(db, ties_env['set_id']) == []


def test_main_is_the_lowest_position_ready_row_even_when_it_is_the_alternate(ties_env):
    db, set_id = ties_env['db'], ties_env['set_id']
    alt = _alternate(ties_env, [BOX4] * 4, position=0)
    db.execute('UPDATE set_model SET position=1 WHERE id=?', (ties_env['model_id'],))
    db.commit()
    assert models3d.main(db, set_id)['id'] == alt
    assert [e['model_id'] for e in models3d.other_models(db, set_id)] == [alt]                  # by flag: the unflagged row is not listed
    assert models3d.other_models(db, set_id, shown=alt) == []


def test_16_the_api_answer_is_the_core_entries_plus_their_text(v2, full, coll):
    copy = full.copy_a
    set_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy,)).fetchone()[0]
    coll.sql('UPDATE copy SET checked_by=? WHERE id=?', ('rebrickable', copy))
    add_model(coll.db, set_id, state='ready', fixture='model3d_ties', position=0)                 # the main model: never listed
    add_model(coll.db, set_id, state='ready', fixture='model3d_ties', flags=['alternate'], position=1)
    coll.db.commit()
    expected = []
    shown = models3d.main(coll.db, set_id)['id']
    for entry in models3d.other_models(coll.db, set_id, copy_id=copy, shown=shown):
        line, notes = models3d.other_model_text(entry)
        expected.append(dict(entry, line=line, notes=notes))
    response = call(v2, f'/copies/{copy}/other-models')
    assert response.status_code == 200, response.get_data(as_text=True)
    assert len(expected) == 1
    assert response.json['data'] == {'models': expected}


def test_16_the_api_refuses_an_unknown_copy_and_an_archived_one(v2, full, coll):
    refused = call(v2, '/copies/absent/other-models')
    assert refused.status_code == 404
    coll.sql("UPDATE copy SET archived_at='2026-12-07T12:00:00.000Z' WHERE id=?", (full.copy_a,))
    assert call(v2, f'/copies/{full.copy_a}/other-models').status_code == 409


def test_16_the_api_answers_an_empty_list_for_a_set_without_alternates(v2, full, coll):
    copy = coll.add_copy('2070-1', condition='used')
    response = call(v2, f'/copies/{copy}/other-models')
    assert response.status_code == 200
    assert response.json['data'] == {'models': []}


def _text_entry(result, **over):
    entry = {
        'model_id': 1, 'title': 'T', 'author': 'A', 'licence': 'L', 'omr_url': 'https://example.org/', 'flags': ['alternate'],
        'result': result, 'missing': 0, 'damaged': 0, 'missing_figures': 0, 'figure_parts_missing': False,
        'figure_parts_damaged': False, 'not_matched': 0, 'file_lacks_parts': False, 'copy_checked': True,
    }
    entry.update(over)
    return entry


def test_18_the_text_of_each_result():
    text = models3d.other_model_text
    assert text(_text_entry(None, missing=None, copy_checked=None)) == (None, [])
    assert text(_text_entry('complete')) == ('Every part is there', [])
    assert text(_text_entry('none_found', copy_checked=False)) == ('No missing parts found', ['This copy is not checked to the end.'])
    assert text(_text_entry('none_found', file_lacks_parts=True)) == ('No missing parts found', ['The model file itself lacks parts.'])
    assert text(_text_entry('uncertain', not_matched=3)) == ('Not certain', ["3 pieces could not be matched to the set's part list."])
    assert text(_text_entry('uncertain', not_matched=1)) == ('Not certain', ["1 piece could not be matched to the set's part list."])
    assert text(_text_entry('missing', missing=1)) == ('1 part missing', [])
    assert text(_text_entry('missing', missing=2)) == ('2 parts missing', [])
    assert text(_text_entry('missing', damaged=1)) == ('1 damaged', [])
    assert text(_text_entry('missing', missing_figures=1)) == ('1 minifigure missing', [])
    assert text(_text_entry('missing', missing_figures=2)) == ('2 minifigures missing', [])
    assert text(_text_entry('missing', figure_parts_missing=True)) == ('minifigure parts missing', [])
    assert text(_text_entry('missing', figure_parts_damaged=True)) == ('minifigure parts damaged', [])
    assert text(_text_entry(
        'missing', missing=3, damaged=2, missing_figures=2, figure_parts_missing=True, figure_parts_damaged=True, file_lacks_parts=True,
    )) == (
        '3 parts missing · 2 damaged · 2 minifigures missing · minifigure parts missing · minifigure parts damaged',
        ['The model file itself lacks parts.'],
    )
    assert text(_text_entry('missing_uncertain', missing=1, not_matched=2, copy_checked=False)) == (
        '1 part missing, not certain',
        ["2 pieces could not be matched to the set's part list."],
    )


def test_a_sidecar_of_the_wrong_shape_is_left_out_not_a_500(ties_env):
    """A JSON-valid sidecar that is not the expected shape drops that row; the others stay listed (review of #1471)."""
    db, set_id = ties_env['db'], ties_env['set_id']
    good = _alternate(ties_env, [BOX4] * 4, position=1)
    bad = _alternate(ties_env, [BOX4] * 4, position=2)
    models_dir = Path(media_root(db)) / 'data' / 'models'
    (models_dir / f'{bad}.bw.json').write_text('[]', encoding='utf-8')
    (models_dir / f'{bad}.place.json').unlink(missing_ok=True)
    assert [e['model_id'] for e in models3d.other_models(db, set_id)] == [good]


def test_the_api_never_lists_the_main_model(v2, full, coll):
    """The lowest-position ready row is the main model even when it carries the flag: the route leaves it out (review of #1471)."""
    copy = full.copy_a
    set_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy,)).fetchone()[0]
    coll.db.execute('UPDATE set_model SET position=position+1 WHERE item_id=?', (set_id,))
    only = add_model(coll.db, set_id, state='ready', fixture='model3d_ties', flags=['alternate'], position=0)
    coll.db.commit()
    assert models3d.main(coll.db, set_id)['id'] == only['id']
    response = call(v2, f'/copies/{copy}/other-models')
    assert response.status_code == 200
    assert response.json['data'] == {'models': []}
