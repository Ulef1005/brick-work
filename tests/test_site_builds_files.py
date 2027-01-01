"""Repository checks for Back of the Box Builds assets, notices and docs (#1343, #1974)."""
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parent.parent
LOGO = 'static/brickwork/backoftheboxbuilds.png'
HOW_TO = 'docs/how-to/load-a-build-from-back-of-the-box-builds.md'
SCAN_DIRS = ('static', 'templates', 'brickwork', 'docs')
ALLOWED_PDFS = {
    'docs/milestones/0-planning-on-github.pdf',
    'docs/milestones/1.0-stability-release.pdf',
    'docs/milestones/4.0-data-model.pdf',
    'docs/milestones/a-onboarding.pdf',
    'docs/milestones/b-set-up-and-test.pdf',
    'docs/milestones/c-new-functionality.pdf',
    'docs/milestones/m-first-install-first-hour.pdf',
    'docs/milestones/n-sync-and-files.pdf',
    'docs/milestones/o-faster-at-the-table.pdf',
    'docs/milestones/p-build-state-and-custom-sets.pdf',
    'docs/milestones/u-brand-and-redesign.pdf',
    'docs/milestones/v-question-pages.pdf',
    'docs/milestones/y-code-refactor.pdf',
    'docs/pitch/brick-work-pitch.pdf',
}
ALLOWED_SITE_NAMES = {LOGO, HOW_TO}


def _tracked(*paths):
    result = subprocess.run(
        ['git', 'ls-files', '--', *paths],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line and (ROOT / line).exists()]


def test_no_site_build_files_in_app_or_docs():
    files = _tracked(*SCAN_DIRS)
    assert files, 'expected tracked files under app and docs folders'
    bad_io = []
    bad_pdf = []
    bad_name = []
    for rel in files:
        lower = rel.lower()
        name = Path(rel).name.lower()
        if lower.endswith('.io'):
            bad_io.append(rel)
        if lower.endswith('.pdf') and rel not in ALLOWED_PDFS:
            bad_pdf.append(rel)
        if ('backoftheboxbuilds' in name or 'back-of-the-box' in name) and rel not in ALLOWED_SITE_NAMES:
            bad_name.append(rel)
    assert not bad_io, f'unexpected .io files: {bad_io}'
    assert not bad_pdf, f'unexpected .pdf files: {bad_pdf}'
    assert not bad_name, f'unexpected Back of the Box Builds files: {bad_name}'


def test_logo_is_325x100_png():
    path = ROOT / LOGO
    assert path.is_file(), f'missing logo at {LOGO}'
    raw = path.read_bytes()
    assert raw[:8] == b'\x89PNG\r\n\x1a\n', f'{LOGO} is not a PNG file'
    assert raw[12:16] == b'IHDR', f'{LOGO} is missing a PNG IHDR chunk'
    width, height = struct.unpack('>II', raw[16:24])
    assert (width, height) == (325, 100), f'{LOGO} is {width}x{height} instead of 325x100'


def test_notices_name_logo_and_old_folder_is_empty():
    notice = (ROOT / 'not-mit' / 'NOTICE.md').read_text(encoding='utf-8')
    third_party = (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
    assert LOGO in notice, 'not-mit/NOTICE.md must name the logo path'
    assert LOGO in third_party, 'THIRD_PARTY_NOTICES.md must name the logo path'
    old = ROOT / 'not-mit' / 'backoftheboxbuilds'
    assert not old.exists() or not any(p.is_file() for p in old.rglob('*')), (
        'not-mit/backoftheboxbuilds/ must have no files'
    )


def test_how_to_is_in_navigation():
    assert (ROOT / HOW_TO).is_file(), f'missing {HOW_TO}'
    mkdocs = (ROOT / 'mkdocs.yml').read_text(encoding='utf-8')
    index = (ROOT / 'docs' / 'how-to' / 'index.md').read_text(encoding='utf-8')
    assert 'how-to/load-a-build-from-back-of-the-box-builds.md' in mkdocs
    assert 'load-a-build-from-back-of-the-box-builds.md' in index


def test_docs_index_and_llms_name_site():
    docs_index = (ROOT / 'docs' / 'index.md').read_text(encoding='utf-8')
    llms = (ROOT / 'scripts' / 'site' / 'llms.md').read_text(encoding='utf-8')
    assert 'www.backoftheboxbuilds.com' in docs_index
    assert llms.count('www.backoftheboxbuilds.com') == 2
