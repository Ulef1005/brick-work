"""The task entries belong under the changelog and unreleased title."""
from pathlib import Path


def test_task_entries_follow_unreleased_title_newest_first():
    lines = (Path(__file__).parents[1] / 'CHANGELOG.md').read_text().splitlines()
    headings = [line for line in lines if line.startswith('#')]
    assert headings[:18] == [
        '# Changelog',
        '## Unreleased',
        '## Brick Work 1.4.0 (schema 4.17) · 2027-01-01',
        '## Brick Work 1.3.1 (schema 4.12) · 2026-12-24',
        '## Brick Work 1.3.0 (schema 4.12) · 2026-12-23',
        '## Brick Work 1.2.2 (schema 4.9) · 2026-12-04',
        '## Brick Work 1.2.1 (schema 4.9) · 2026-12-02',
        '## Brick Work 1.2.0 (schema 4.7) · 2026-11-23',
        '## Brick Work 1.1.1 (schema 4.6) · 2026-11-19',
        '## Brick Work 1.1.0 (schema 4.6) · 2026-11-16',
        '## Brick Work 1.0.1 (schema 4.2) · 2026-11-10',
        '## Brick Work 1.0.0 (schema 4.2) · 2026-11-09',
        '## Brick Work 0.9.0 (schema 4.2) · 2026-11-05',
        '## Brick Work 0.8.1 (schema 4.1) · 2026-11-04',
        '## Brick Work 0.8.0 (schema 4.1) · 2026-11-03',
        '## Brick Work 0.7.0 (schema 4.1) · 2026-11-03',
        '## Brick Work 0.6.0 (schema 4.0, API v2) · 2026-10-28',
        '## Brick Work 0.5.0 (first public release) · 2026-10-18',
    ]
    assert lines[0] == '# Changelog'
    assert headings.count('# Changelog') == 1
