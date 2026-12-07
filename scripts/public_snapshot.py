"""Build the public snapshot of a commit and check it before anything is published.

    python3 scripts/public_snapshot.py OUT_DIR [--ref REF]

Exports the tracked files of REF (default HEAD) into OUT_DIR, which must not exist, leaving out the
paths in scripts/public-snapshot.txt. Then it scans the exported tree for private material (host names,
LAN addresses, home paths, vault references) and, with gitleaks (required: without it the run fails), for secrets. Exit 0 means
the tree is clean; exit 1 lists every hit and the snapshot must not be published.
"""
import argparse
import fnmatch
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / 'scripts' / 'public-snapshot.txt'
sys.path.insert(0, str(ROOT))
from brickwork.demo.privacy import pattern  # noqa: E402
from scripts.db_text import DB_NAME, DbTextError, dump_lines, file_texts, is_db, private_hits  # noqa: E402

# Private material that must never reach the public tree (generic patterns plus the maintainer's own,
# from BW_PRIVATE_PATTERNS_FILE). The scan skips this file and its rules.
PRIVATE = pattern()
SKIP_SCAN = {'scripts/public_snapshot.py', 'tests/test_public_snapshot.py', 'brickwork/demo/privacy.py'}


def rules(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            out.append((line.startswith('!'), line.lstrip('!')))
    return out


def included(path, patterns):
    keep = True
    for negate, pattern in patterns:
        if fnmatch.fnmatchcase(path, pattern):
            keep = negate
    return keep


def scan(root, paths):
    hits = []
    for relative in paths:
        if relative in SKIP_SCAN:
            continue
        target = root / relative
        try:
            info = target.stat()
            if not stat.S_ISREG(info.st_mode):
                hits.append(f'{relative}: not a regular file')
                continue
            raw = target.read_bytes()
        except FileNotFoundError:
            if not target.is_symlink():
                continue      # deleted in the working tree: nothing to publish, as db_text.tracked() sees it
            hits.append(f'{relative}: cannot read: a link that points nowhere')
            continue
        except OSError as error:
            hits.append(f'{relative}: cannot read: {error}')
            continue
        if is_db(raw) or DB_NAME.search(relative):  # a database is scanned as its text dump; one that cannot be read is a hit
            try:
                hits += [f'{hit}: private name in the database dump' for hit in private_hits(dump_lines(target, relative), relative, PRIVATE)]
            except DbTextError as error:
                hits.append(f'{error}')
            continue
        matched = {number for text in file_texts(raw, relative)
                   for number, line in enumerate(text.splitlines(), 1) if PRIVATE.search(line)}
        hits += [f'{relative}:{number}' for number in sorted(matched)]
    return hits


def tree_modes(listing):
    """Map each path of `git ls-tree -r -z` output to its mode; symbolic links and submodules are refused."""
    modes = {}
    for entry in listing.decode().split('\0'):
        if not entry:
            continue
        meta, path = entry.split('\t', 1)
        mode = meta.split(' ', 1)[0]
        if mode not in ('100644', '100755'):
            raise SystemExit(f'{path}: mode {mode} is not a regular file; export it by hand')
        modes[path] = mode
    return modes


def git(*args):
    return subprocess.run(['git', '-C', str(ROOT), '-c', 'core.fsmonitor=false', *args],
                          check=True, capture_output=True).stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('out')
    parser.add_argument('--ref', default='HEAD')
    options = parser.parse_args(argv)
    out = Path(options.out).resolve()
    if out.exists():
        parser.error(f'{out} exists; give a new directory')
    patterns = rules(RULES.read_text())
    modes = tree_modes(git('ls-tree', '-r', '-z', options.ref))
    paths = list(modes)
    kept = [p for p in paths if included(p, patterns)]
    out.mkdir(parents=True)
    for relative in kept:
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git('show', f'{options.ref}:{relative}'))
        if modes[relative] == '100755':
            target.chmod(0o755)  # the gate script, the CLI and the entrypoint stay executable
    print(f'{len(kept)} of {len(paths)} tracked files exported to {out} ({len(paths) - len(kept)} left out)')
    hits = scan(out, kept)
    for hit in hits:
        print('PRIVATE', hit)
    leaks = 0
    if shutil.which('gitleaks'):
        # .gitleaksignore holds history fingerprints (commit:path:rule:line); a directory scan uses path:rule:line.
        ignore = out.parent / (out.name + '.gitleaksignore')
        ignore.write_text(''.join(line.split(':', 1)[1] + '\n' if line.count(':') >= 3 else line + '\n'
                                  for line in (ROOT / '.gitleaksignore').read_text().splitlines()
                                  if line.strip() and not line.startswith('#')))
        # Scanned from inside the tree, so fingerprints carry repository-relative paths.
        result = subprocess.run(['gitleaks', 'dir', '--no-banner', '--redact', '--gitleaks-ignore-path', str(ignore), '.'],
                                cwd=out, capture_output=True, text=True)
        leaks = result.returncode
        if leaks:
            print(result.stdout + result.stderr)
        # gitleaks reads a database as nothing: scan the text dumps of the exported databases too (scripts/db_text.py).
        with tempfile.TemporaryDirectory() as dumps:
            for relative in kept:
                if is_db(out / relative):
                    try:
                        text = '\n'.join(dump_lines(out / relative, relative)) + '\n'
                    except DbTextError:
                        continue  # already reported as a hit by scan()
                    target = Path(dumps) / (relative + '.sql')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(text, encoding='utf-8')
            dump_result = subprocess.run(['gitleaks', 'dir', '--no-banner', '--redact', '--gitleaks-ignore-path', str(ignore), '.'],
                                         cwd=dumps, capture_output=True, text=True)
        if dump_result.returncode:
            leaks = leaks or dump_result.returncode
            print(dump_result.stdout + dump_result.stderr)
    else:
        print('FAILED: gitleaks is not installed; secrets were not scanned, so the snapshot is NOT CLEAN.')
        return 1
    if hits or leaks:
        print(f'NOT CLEAN: {len(hits)} private line(s), gitleaks exit {leaks}')
        return 1
    print('clean')
    return 0


if __name__ == '__main__':
    sys.exit(main())
