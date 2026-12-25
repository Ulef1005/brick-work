# 0054. Own models are rows of `set_model`

- **Status:** accepted; amends [0049](0049-set-model-table-and-files.md)
- **Date:** 2026-12-25
- **Decided by:** brick-work session, in [#1554](https://github.com/Ulef1005/brick-work/issues/1554)

## Context

A set's 3D models come from the LDraw OMR ([0049](0049-set-model-table-and-files.md)). People also have model files of their own and want to keep them with a set. The set_model reads, the merge, the undo and the conversion queue already handle a set's models.

## Options considered

1. **A second table for own models.** It keeps repository rows and own rows apart. But it would copy every rule of the reads, the merge, the undo and the conversion queue.
2. **A column in `set_model` that says where a model comes from.** It needs one schema step. A set keeps one list of its models, and the repository reads leave own rows out by a filter on the column.

Recommendation: option 2, because each rule for a set's models stays in one place.

## Decision

- **A model from the user's own files is a row of `set_model` with `origin` set to `own`.** Models from the repository have `omr`, the default.
- **The key is `own/` plus the sha256 of the uploaded bytes, in `omr_file`.** The same file is found again per set. The file name is kept beside the row, in `file_name`.
- **Three more columns are for own rows only.** `link` is the web address the user typed, `file_name` the name of the user's file and `removed_at` the time the model was removed.
- **The file itself is kept under `data/models/own/` by its checksum.** This comes in slice 2 and later. This slice only stores the rows and the rules.
- **The database guards the rows.** It refuses an own row without the `own/` and sha256 key or without a file name, and an own row with an `omr_url`. It refuses a repository row with a link, a file name or a removal date, and a repository row whose `omr_file` starts with `own/`.

## Consequences

- A merge moves own rows. When both sets hold the same own file, the survivor's row stays, and it is live if either was live.
- A set with an own model, a removed one too, cannot change its kind.
- The 4.13 to 4.14 step adds the four columns. Every row already there reads `omr`.
- **Rollback:** an older version refuses this file's schema. To go back, restore the backup taken before the upgrade, as for any schema step. The rows cannot be made older in place.

## Links

- Issues: [#1554](https://github.com/Ulef1005/brick-work/issues/1554)
- Code: `brickwork/core/models3d.py`, `brickwork/store4/brickwork.sql`
- Related: [0049](0049-set-model-table-and-files.md), the `set_model` table and its files
