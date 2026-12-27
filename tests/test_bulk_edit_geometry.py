"""Geometry and round-trip checks for the collection bulk edit bar and Edit sheet (#1957)."""
import json
import re
import subprocess

from scripts import screen_gate
from tests import rendered

TARGET_TOL = 0.5
EDGE_TOL = 1.0
EXPECTED_FIELDS = {
    '/collection/sets': ['storage_id', 'condition', 'completeness', 'build_state', 'tags', 'statuses', 'place_id'],
    '/collection/P': ['storage_id', 'condition', 'lot_id', 'tags', 'place_id'],
    '/collection/M': ['storage_id', 'condition', 'lot_id', 'tags', 'place_id'],
}


def overlaps(a, b, tol=TARGET_TOL):
    return (
        a['left'] < b['right'] - tol
        and a['right'] > b['left'] + tol
        and a['top'] < b['bottom'] - tol
        and a['bottom'] > b['top'] + tol
    )


def run_harness(*args):
    node, chrome = rendered.need_node(), rendered.chrome()
    result = subprocess.run(
        [node, 'tests/toni_bulk_edit_geometry.cjs', str(chrome), *args],
        capture_output=True, text=True, timeout=180, cwd=screen_gate.ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.splitlines()[0])


@rendered.group
def test_bulk_edit_bar_and_sheet_geometry():
    """#1957: the selection bar, Edit sheet and field sets hold their geometry at 375, 390 and 1440 px."""
    with screen_gate.world('demo') as base:
        shown = run_harness('measure', base)

    for path, expected in EXPECTED_FIELDS.items():
        assert shown[path]['fields'] == expected, (
            f"{path}: Edit sheet fields were {shown[path]['fields']!r}, expected {expected!r}"
        )

    for path in ('/collection/sets', '/collection/P'):
        for width in ('375', '390', '1440'):
            page = shown[path][width]
            bar = page['bar']
            bar_rect = bar['barRect']
            list_rect = bar['listRect']

            assert bar['scrollWidth'] <= bar['innerWidth'], (
                f"{path} {width}px: page scrolls sideways with selection bar open ({bar['scrollWidth']}px > {bar['innerWidth']}px)"
            )
            assert bar['buttons'], f"{path} {width}px: selection bar shows no visible buttons"
            for button in bar['buttons']:
                rect = button['rect']
                name = button['text'] or 'button'
                assert rect['height'] >= 44 - TARGET_TOL, (
                    f"{path} {width}px: bar button {name!r} height is {rect['height']:.1f}px (< {44 - TARGET_TOL}px)"
                )
                assert rect['width'] >= 44 - TARGET_TOL, (
                    f"{path} {width}px: bar button {name!r} width is {rect['width']:.1f}px (< {44 - TARGET_TOL}px)"
                )
                assert (
                    rect['left'] >= bar_rect['left'] - TARGET_TOL
                    and rect['right'] <= bar_rect['right'] + TARGET_TOL
                    and rect['top'] >= bar_rect['top'] - TARGET_TOL
                    and rect['bottom'] <= bar_rect['bottom'] + TARGET_TOL
                ), (
                    f"{path} {width}px: bar button {name!r} ({rect}) leaves selection bar ({bar_rect})"
                )

            action_labels = [b['text'] for b in bar['buttons'] if b['inActions']]
            if width in ('375', '390'):
                expected_actions = ['Edit', 'More', 'Cancel']
            elif path == '/collection/P':
                expected_actions = ['Edit', 'New lot', 'Archive', 'Cancel']
            else:
                expected_actions = ['Edit', 'Archive', 'Cancel']
            assert action_labels == expected_actions, (
                f"{path} {width}px: bar action buttons were {action_labels!r}, expected {expected_actions!r}"
            )
            if width == '1440':
                assert bar_rect['width'] <= list_rect['width'] + TARGET_TOL, (
                    f"{path} {width}px: selection bar width ({bar_rect['width']:.1f}px) exceeds list width ({list_rect['width']:.1f}px)"
                )

            bottom = page['bottom']
            bottom_bar = bottom['barRect']
            last_row = bottom['lastRowRect']
            assert last_row is not None, f"{path} {width}px: no visible row found at bottom scroll"
            assert last_row['bottom'] <= bottom_bar['top'] + TARGET_TOL or not overlaps(last_row, bottom_bar), (
                f"{path} {width}px: last visible row ({last_row}) overlaps selection bar ({bottom_bar})"
            )
            nav = bottom['bottomNav']
            if nav is not None:
                assert bottom_bar['bottom'] <= nav['rect']['top'] + TARGET_TOL or not overlaps(bottom_bar, nav['rect']), (
                    f"{path} {width}px: selection bar ({bottom_bar}) overlaps bottom navigation {nav['label']!r} ({nav['rect']})"
                )

            sheet = page['sheet']
            dialog = sheet['dialogRect']
            assert sheet['pageScrollWidth'] <= sheet['innerWidth'], (
                f"{path} {width}px: page scrolls sideways with Edit sheet open ({sheet['pageScrollWidth']}px > {sheet['innerWidth']}px)"
            )
            assert sheet['dialogScrollWidth'] <= sheet['dialogClientWidth'], (
                f"{path} {width}px: Edit sheet scrolls sideways ({sheet['dialogScrollWidth']}px > {sheet['dialogClientWidth']}px)"
            )
            assert (
                dialog['left'] >= -TARGET_TOL
                and dialog['top'] >= -TARGET_TOL
                and dialog['right'] <= sheet['innerWidth'] + TARGET_TOL
                and dialog['bottom'] <= sheet['innerHeight'] + TARGET_TOL
            ), (
                f"{path} {width}px: Edit sheet ({dialog}) extends outside viewport ({sheet['innerWidth']}x{sheet['innerHeight']})"
            )
            assert sheet['chipCount'] >= 1, (
                f"{path} {width}px: expected at least one tag chip in Edit sheet ({sheet['tagOptions']} tag options)"
            )
            for target in sheet['targets']:
                assert target['rect']['height'] >= 44 - TARGET_TOL, (
                    f"{path} {width}px: Edit sheet {target['kind']} {target['label']!r} height is "
                    f"{target['rect']['height']:.1f}px (< {44 - TARGET_TOL}px)"
                )

            if width == '1440':
                assert abs(dialog['right'] - sheet['innerWidth']) <= EDGE_TOL, (
                    f"{path} {width}px: Edit sheet right edge ({dialog['right']:.1f}px) does not touch window right edge ({sheet['innerWidth']}px)"
                )
                assert dialog['width'] <= 480 + TARGET_TOL, (
                    f"{path} {width}px: Edit sheet width ({dialog['width']:.1f}px) exceeds 480px"
                )
            elif width == '390':
                assert abs(dialog['bottom'] - sheet['innerHeight']) <= EDGE_TOL, (
                    f"{path} {width}px: Edit sheet bottom edge ({dialog['bottom']:.1f}px) does not touch window bottom edge ({sheet['innerHeight']}px)"
                )
                assert abs(dialog['width'] - sheet['innerWidth']) <= EDGE_TOL, (
                    f"{path} {width}px: Edit sheet width ({dialog['width']:.1f}px) does not span full width ({sheet['innerWidth']}px)"
                )

            if path == '/collection/sets':
                assert page['conditionPreview'] and page['conditionPreview'].startswith('Changes '), (
                    f"{path} {width}px: Condition=Used preview did not start with 'Changes ': {page['conditionPreview']!r}"
                )


@rendered.group
def test_bulk_edit_sets_save_and_undo():
    """#1957: editing Condition on two Sets copies at 1440 px matches the preview count and Undo restores them."""
    with screen_gate.world('demo') as base:
        seen = run_harness('flow', base)

    preview_match = re.search(r'^Changes\s+(\d+)\b', seen['preview'])
    assert preview_match, f"1440px: preview did not start with 'Changes <count>': {seen['preview']!r}"
    preview_count = int(preview_match.group(1))
    assert preview_count >= 1, f"1440px: preview changed 0 copies: {seen['preview']!r}"

    result_match = re.search(r'\b(\d+)\b', seen['resultText'])
    assert result_match, f"1440px: result line has no count: {seen['resultText']!r}"
    result_count = int(result_match.group(1))
    assert result_count == preview_count, (
        f"1440px: result line count ({result_count} in {seen['resultText']!r}) != preview count ({preview_count} in {seen['preview']!r})"
    )
    assert seen['undoText'].endswith(('as they were.', 'as it was.')), (
        f"1440px: Undo result line did not end with 'as they were.' or 'as it was.': {seen['undoText']!r}"
    )
