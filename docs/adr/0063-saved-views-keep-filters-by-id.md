# 0063. Saved views keep filters by id

- **Status:** accepted
- **Date:** 2026-12-29
- **Decided by:** brick-work session, in [#2016](https://github.com/Ulef1005/brick-work/issues/2016)

## Context

People filter the collection lists again and again by the same search text, storage, place, lot, flag, tag and sort order. Saving those filters lets them return to the same list in one step, even after a storage, place, lot, flag or tag is renamed or removed.

## Decision

- **A new table `saved_view` (schema 4.17) stores each saved view:** `id`, `name`, `query`, `filters` (a JSON object), `sort`, `direction` (`asc` or `desc`), `created_at`, `updated_at` and `archived_at`.
- **A saved view stores storage, place, lot, flag and tag by id.** Renaming any of them keeps the view working and showing the new name.
- **A deleted target makes the view empty and is shown as a chip, never widened.** Brick Work never drops a missing filter target to silently broaden the results.
- **The count is never stored.** Counts are computed live from the collection when the view is shown.
- **Live names are unique without regard to case, including non-ASCII letters.** Because SQLite `NOCASE` folds ASCII only, the core compares `casefold()` inside the write transaction; a unique partial index on the exact `name` of live rows (`WHERE archived_at IS NULL`) is the backstop.

## Consequences

- The 4.16 to 4.17 step is additive: it adds one empty `STRICT` table and one partial unique index. No existing row changes. The core and the API write the table; the screens and the CLI come in later steps of #2016.
- A view name is trimmed and 1 to 60 characters long; `filters` must be valid JSON representing an object; `direction` is `asc` or `desc`.
- An archived view frees its name for a new live view and stays recoverable.
- The table uses text ids and is not in `AUTOINCREMENT_TABLES`.

## Links

- Issues: [#2016](https://github.com/Ulef1005/brick-work/issues/2016)
- Code: `brickwork/store4/saved_view.sql`
