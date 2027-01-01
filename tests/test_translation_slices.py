"""#2060: every template, script and Python module stands exactly once in scripts/translation-slices.toml (ADR 0069)."""
from collections import Counter
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[1]
CONFIG = 'scripts/translation-slices.toml'
SCRIPT_SUFFIXES = {'.js', '.html', '.webmanifest'}


def collect(root):
    """The files that need an entry, as paths from `root`. Vendored scripts are not ours to translate."""
    found = [*root.glob('templates/**/*.html'), *root.glob('brickwork/**/*.py')]
    found += [p for p in root.glob('static/**/*') if p.suffix in SCRIPT_SUFFIXES and 'vendor' not in p.relative_to(root).parts[:-1]]
    return {p.relative_to(root).as_posix() for p in found if p.is_file() and '__pycache__' not in p.parts}


def problems(root, config):
    """What is wrong with the file list `config` for the tree at `root`: one message each, naming the file and what to do."""
    files = collect(root)
    slices = config.get('slice', [])
    entries = [(f'slice {entry["id"]}', entry, True) for entry in slices]
    entries += [(f'[[english]] "{entry["reason"]}"', entry, False) for entry in config.get('english', [])]
    found, owners = [], {}
    for name, entry, is_slice in entries:
        for pattern in entry['files']:
            if pattern.endswith('/**'):
                if is_slice:
                    found.append(f'{pattern}: a folder entry in {name}; list its files one by one, only [[english]] may name a folder')
                matched = {file for file in files if file.startswith(pattern[:-2])}
            else:
                matched = {pattern} & files
            if not matched:
                found.append(f'{pattern}: listed in {name}, but there is no such file; remove the entry or correct the path')
            for file in matched:
                owners.setdefault(file, []).append(name)
    for file in sorted(files):
        if file not in owners:
            found.append(f'{file}: not in {CONFIG}; add it to the slice that converts it, or to [[english]] with the reason')
        elif len(owners[file]) > 1:
            found.append(f'{file}: listed more than once, in {" and ".join(owners[file])}; keep one entry')
    for key in ('id', 'issue'):
        for value, count in Counter(entry[key] for entry in slices).items():
            if count > 1:
                found.append(f'{CONFIG}: {count} slices have the {key} {value}; give each slice its own')
    for entry in slices:
        if not entry.get('done') or entry.get('pages'):
            continue
        templates = [file for file in entry['files'] if file.startswith('templates/')]
        reason = entry.get('no_page')
        if templates:
            found.append(f'{templates[0]}: slice {entry["id"]} is done but names no pages; add the converted pages to `pages`')
        elif not (isinstance(reason, str) and reason.strip()):
            name = entry['files'][0] if entry['files'] else f'slice {entry["id"]}'
            found.append(f'{name}: slice {entry["id"]} is done but names no pages; add the converted pages to `pages`, '
                         'or say in `no_page = "reason"` why there is none')
    return found


def test_the_repository_is_clean():
    found = problems(ROOT, tomllib.loads((ROOT / CONFIG).read_text(encoding='utf-8')))
    assert not found, '\n'.join(found)


def tree(root, *files):
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('', encoding='utf-8')
    return root


def one_slice(*files, **changes):
    return dict(dict(id='one', issue=1, done=False, pages=[], files=list(files)), **changes)


def test_unlisted_files_are_named(tmp_path):
    root = tree(tmp_path, 'templates/web/new.html', 'static/web/new.js', 'brickwork/core/new.py', 'static/web/vendor/other.js',
                'brickwork/__pycache__/old.py', 'static/web/style.css')
    found = problems(root, {})
    assert [message.split(':')[0] for message in found] == ['brickwork/core/new.py', 'static/web/new.js', 'templates/web/new.html']
    assert all('add it to the slice that converts it, or to [[english]] with the reason' in message for message in found)


def test_a_file_listed_twice_is_named_with_both_entries(tmp_path):
    root = tree(tmp_path, 'brickwork/core/a.py')
    config = {'slice': [one_slice('brickwork/core/a.py')], 'english': [{'reason': 'plumbing', 'files': ['brickwork/core/**']}]}
    [message] = problems(root, config)
    assert message.startswith('brickwork/core/a.py:') and 'slice one and [[english]] "plumbing"' in message


def test_a_stale_entry_is_named(tmp_path):
    [message] = problems(tmp_path, {'slice': [one_slice('templates/gone.html')]})
    assert message.startswith('templates/gone.html:') and 'no such file' in message


def test_a_folder_entry_in_a_slice_is_refused(tmp_path):
    root = tree(tmp_path, 'brickwork/core/a.py')
    [message] = problems(root, {'slice': [one_slice('brickwork/core/**')]})
    assert message.startswith('brickwork/core/**:') and 'only [[english]]' in message


def test_ids_and_issues_are_unique(tmp_path):
    root = tree(tmp_path, 'brickwork/a.py', 'brickwork/b.py')
    found = problems(root, {'slice': [one_slice('brickwork/a.py'), one_slice('brickwork/b.py')]})
    assert len(found) == 2 and 'the id one' in found[0] and 'the issue 1' in found[1]


def test_a_done_slice_with_a_template_needs_pages(tmp_path):
    root = tree(tmp_path, 'templates/a.html')
    [message] = problems(root, {'slice': [one_slice('templates/a.html', done=True)]})
    assert message.startswith('templates/a.html:') and 'add the converted pages' in message
    assert problems(root, {'slice': [one_slice('templates/a.html', done=True, pages=['/'])]}) == []


def test_a_done_slice_without_templates_needs_pages_or_a_reason(tmp_path):
    root = tree(tmp_path, 'brickwork/a.py', 'brickwork/b.py')
    files = ('brickwork/a.py', 'brickwork/b.py')
    for changes in ({}, {'no_page': ''}, {'no_page': '  '}, {'no_page': True}):
        [message] = problems(root, {'slice': [one_slice(*files, done=True, **changes)]})
        assert message.startswith('brickwork/a.py:') and 'add the converted pages' in message and 'no_page = "reason"' in message
    assert problems(root, {'slice': [one_slice(*files, done=True, no_page='only messages of the log')]}) == []
    assert problems(root, {'slice': [one_slice(*files, done=True, pages=['/'])]}) == []
    assert problems(root, {'slice': [one_slice(*files)]}) == []


def test_a_done_slice_without_files_is_named_by_its_id(tmp_path):
    [message] = problems(tmp_path, {'slice': [one_slice(done=True)]})
    assert message.startswith('slice one:') and 'no_page = "reason"' in message
    assert problems(tmp_path, {'slice': [one_slice(done=True, no_page='cleans up')]}) == []


def test_a_reason_does_not_help_a_slice_with_templates(tmp_path):
    root = tree(tmp_path, 'templates/a.html')
    [message] = problems(root, {'slice': [one_slice('templates/a.html', done=True, no_page='no page')]})
    assert message.startswith('templates/a.html:') and 'add the converted pages' in message
