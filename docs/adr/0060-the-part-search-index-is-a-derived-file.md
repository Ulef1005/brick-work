# 0060. The part search index is a derived file

- **Status:** accepted
- **Date:** 2026-12-28
- **Decided by:** brick-work session, in [#1969](https://github.com/Ulef1005/brick-work/issues/1969)

## Context

People look for a part they have in the hand with rough words. The catalogue's search compares whole words with names only, and Rebrickable's names use other words.

## Decision

- **The words live in a derived file `part_search.db` beside `brickwork.db`,** not in either database, so there is no schema change and a new catalogue or library needs no migration.
- **The background worker builds it,** under a file lock, beside the old file, and swaps it in with one rename, never a page request.
- **Its stamp is a hash of the part names and categories, the LDraw release, the synonym file and the version of the index,** so loading a BrickLink list does not cause a rebuild.
- **The search keeps for each word the set of parts as a bitmap in order of popularity** instead of an FTS5 table, because the full count, the narrowing word by word and the pages must be exact and fast on a Raspberry Pi.
- **A further letter or word never raises the count,** except where no part has every word or a typing error is corrected.

## Consequences

- The file can be deleted at any time and is made again.
- It is not in the backup.
- Until the first build is done the search says that it is being prepared.
- A read-only installation uses the file that is there and never makes one.
- The BrickLink numbers in it are those of the day it was built.

## Links

- Issues: [#1969](https://github.com/Ulef1005/brick-work/issues/1969), [#1982](https://github.com/Ulef1005/brick-work/issues/1982)
- Code: `brickwork/core/part_search.py`
