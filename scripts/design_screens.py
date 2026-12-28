"""Brick Work's screen list (SCREEN_NAMES) and state drift check (#743).

    python3 scripts/design_screens.py check      the drift check (scripts/check.sh); exit 1 on drift

Keeps the list of the 57 screen names (SCREEN_NAMES). design/screens/states.json (hand-kept) says how each screen is reached in the built
app and whether it is built and approved; `check` keeps that file consistent with design/screens/approval/baselines/: an approved state has
all its baselines (1440 / 1024 / 390, light and dark: six, or fewer where the state names its own `sizes`), while a built state that is not
approved needs none. A state may instead name a design/screens-b frame as `b` + the name of a numbered folder of design/screens-b/ (e.g.
`b17-sync-hub`). Standard library only."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCREENS = ROOT / 'design' / 'screens'
STATES = SCREENS / 'states.json'
BASELINES = SCREENS / 'approval' / 'baselines'
SCREENS_B = ROOT / 'design' / 'screens-b'

SCREEN_NAMES = (
    '01-Principles', '02-Colour-guidance', '03-Tokens-and-type', '04-Navigation-and-workflow-pages', '05-Data-type-language',
    '06-App-shell', '07-New-navigation-icons', '08-Devices', '09-Collection', '10-Set-detail', '11-Edit-sheet',
    '12-Minifigure-detail', '13-Part-detail', '14-Instruction-and-box-detail', '15-Part-lot', '16-Module-states',
    '17-Item-lists', '18-Copy-chooser', '19-Item-lists', '20-Add-into-a-lot', '21-Collection-capabilities',
    '22-Minifigure-detail', '23-Minifigures-in-a-set', '24-Pager', '25-Sets-filters-where-select-and-group-go',
    '26-First-run-without-keys', '27-Matcher', '28-Check-set-parts', '29-Part-picker', '30-Set-parts-checker',
    '31-Part-to-inventory', '32-Orders', '33-Orders', '34-Storage', '35-Orders-capabilities', '36-Check-this-copy',
    '37-Orders-at-macbook-and-ipad-size', '38-Storage-at-macbook-and-ipad-size', '39-Include-spare-parts',
    '40-Check-figure-parts', '41-Wishlist', '42-Prices', '43-Complete-sets', '44-Complete-sets',
    '45-Wanted-watch-and-alert', '46-Your-max-price-with-a-currency', '47-Add', '48-Tools-and-admin', '49-Statistics',
    '50-Tools-and-admin-pages', '51-System-pages', '52-Place', '53-Jobs-and-maintenance', '54-Catalogues-and-keys',
    '55-Api-tokens', '56-Collection-sync', '57-Scan-a-set-barcode',
)


def problems() -> list[str]:
    return state_problems(set(SCREEN_NAMES))


def screens_b_frame(screen: str) -> bool:
    """Whether `screen` is `b` + an existing lowercase numbered frame folder of design/screens-b/ (not a 00-* component sheet)."""
    if not isinstance(screen, str) or not screen.startswith('b'):
        return False
    name = screen[1:]
    return bool(re.fullmatch(r'\d{2,3}-[a-z0-9-]+', name)) and not name.startswith('00-') and (SCREENS_B / name).is_dir()


def state_problems(folders: set) -> list[str]:
    """design/screens/states.json (the screenshot gate's list, hand-kept) against the screen names, the screens-b frames and the baseline files."""
    if not STATES.is_file():
        return ['design/screens/states.json is missing']
    found, listed, expected = [], set(), set()
    states = json.loads(STATES.read_text(encoding='utf-8'))
    for entry in states['states']:
        name = f'{entry["screen"]}{" [" + entry["state"] + "]" if entry["state"] else ""}'
        listed.add(entry['screen'])
        if entry['screen'] not in folders and not screens_b_frame(entry['screen']):
            found.append(f'states.json: {name} is neither in SCREEN_NAMES of scripts/design_screens.py nor a frame folder of design/screens-b/')
        if entry['approved'] and not entry['built']:
            found.append(f'states.json: {name} is approved but not built')
        if entry['built'] and not (entry.get('world') and entry.get('path', '').startswith('/')):
            found.append(f'states.json: {name} is built but names no world and path')
        if not entry['built'] and not entry.get('reason'):
            found.append(f'states.json: {name} is not built and gives no reason')
        covered = entry.get('covered_by')
        if covered and entry['built']:
            found.append(f'states.json: {name} is built, so it is not covered by another state')
        elif covered and not any(e['built'] and covered in (e['screen'], f'{e["screen"]} [{e["state"]}]') for e in states['states'] if e is not entry):
            found.append(f'states.json: {name} is covered by {covered}, which is not a built state')
        if 'sizes' in entry:
            sizes = entry['sizes']
            if not isinstance(sizes, list) or not sizes or any(width not in states['sizes'] for width in sizes) or len(set(sizes)) != len(sizes):
                found.append(f'states.json: {name} has sizes {sizes!r}, which must be a non-empty list of distinct widths from the file\'s "sizes"')
        if entry['built']:
            stem = entry['screen'] + (f'-{entry["state"]}' if entry['state'] else '')
            for width in [w for w in states['sizes'] if w in (entry['sizes'] if isinstance(entry.get('sizes'), list) else states['sizes'])]:
                for theme in states['themes']:
                    file = f'{stem}-{width}-{theme}.png'
                    expected.add((entry['screen'], file))
                    if entry['approved'] and not (BASELINES / entry['screen'] / file).is_file():
                        found.append(f'states.json: {name} is approved but has no baseline approval/baselines/{entry["screen"]}/{file}')
    found += [f'states.json lists no state of {folder}' for folder in sorted(folders - listed)]   # screen names only: unlisted screens-b frames are fine
    if BASELINES.is_dir():
        for folder in sorted(p for p in BASELINES.iterdir() if p.is_dir()):
            for file in sorted(p.name for p in folder.iterdir() if p.is_file()):
                if (folder.name, file) not in expected:
                    found.append(f'approval/baselines/{folder.name}/{file} belongs to no built state of states.json')
    return found


def check() -> int:
    found = problems()
    for line in found:
        print('SCREENS: ' + line)
    if found:
        return 1
    print(f'Design screens OK: {len(SCREEN_NAMES)} screen names, each with a state; states.json consistent with the baselines.')
    return 0


if __name__ == '__main__':
    sys.exit({'check': check}[sys.argv[1]]())
