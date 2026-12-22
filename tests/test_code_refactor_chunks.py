from collections import Counter
import glob
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'scripts' / 'code-refactor.toml'


def _expand(patterns):
    hits = set()
    for pattern in patterns:
        for match in glob.glob(pattern, recursive=True, root_dir=ROOT):
            if (ROOT / match).is_file():
                hits.add(Path(match).as_posix())
    return hits


def test_every_in_scope_file_in_exactly_one_chunk():
    cfg = tomllib.loads(CONFIG.read_text(encoding='utf-8'))
    in_scope = _expand(cfg['scope']) - _expand(cfg.get('exclude', ()))

    counts = Counter()
    for chunk in cfg['chunk']:
        for rel in _expand(chunk['files']):
            counts[rel] += 1

    missing = sorted(in_scope - counts.keys())
    doubled = sorted(rel for rel, n in counts.items() if n > 1)
    assert not missing and not doubled, f'missing from chunks: {missing}; in multiple chunks: {doubled}'
