# 0056. Custom sets are local items with versions of their parts list

- **Status:** accepted
- **Date:** 2026-12-26
- **Decided by:** Ulf (scope and rules) and the brick-work session (tables), in [#13](https://github.com/Ulef1005/brick-work/issues/13)

## Context

People build models that no catalogue knows: their own designs, and published ones from a file. They want to check, plan and count them like any other set. Such a model has a number the user chose, and its parts list can change when the designer publishes a new version.

## Options considered

1. **A new item type.** Every check, plan and search that asks for a set would have to learn the new type.
2. **A made-up catalogue row.** The catalogue is rebuilt from provider data, so the row would be lost or would need its own rescue.
3. **A normal local item of kind `set`, with its own tables beside it.** Copies, checks and planning work unchanged. The number, the versions and the lines get tables of their own.

Recommendation: option 3, because it adds tables and changes none.

## Decision

- **A custom set is a local item of kind `set` without a provider number.** Its number, designer, link and licence are a row of `custom_item`. The number is the user's own; two live custom sets never share one.
- **The parts list lives in versions.** `custom_item_version` numbers them, and at most one is the latest. A corrected file is a new version. A version and its lines are never edited; only the match of a line and which version is the latest change.
- **A line keeps what the file said and what the app made of it.** `matched` counts, `inferred` was found but not confirmed and does not count, `unmatched` has no part.
- **A match reaches every live copy of that version** in one event with one Undo. A copy with a raised line needs a new check, and its whole-copy mark is lifted.
- **A new version moves every live copy in one event with one Undo.** The comparison and the import use one plan. The import is refused when the latest version differs from the one compared.
- **The same file as the latest list is refused, unless a live copy still has an older version**, such as a removed copy that was restored. Then the import makes a new version with the same lines, brings that copy up to date and leaves the marks of the current copies alone.
- **An unchanged line keeps its marks.** A new line or another quantity needs a check. A part that comes back in a later version has no marks. The whole-copy mark becomes marks on the unchanged lines.
- **When a list has fewer pieces, missing ones leave first, then damaged ones, then usable ones.** What is not missing goes to loose stock in the storage of the copy. Stand-ins go back once. A spare line no longer in the list moves to loose stock too and counts as never checked when it is not checked.
- **Earlier answers hold for a line with the same number, colour, provider and type.** The database does not say why a line is not matched. So a line that was not matched stays so when only a similar part is found, whether you refused it or nothing was found. An exact find counts.
- **A version row stays after Undo and the next import gets a higher number.** Undo is refused when the moved pieces have been used.
- **A copy names the version it was built from**, in `copy.custom_version_id`. Its parts are in `copy_part`, as for every set. Without a version it has no parts list yet. `inventory_source` stays `none`.
- **The database guards this.** It refuses a merge, another kind or a provider number for a custom set, a version of another set on a copy, a copy with another parts list, and a changed version or line.
- **Lines follow a merge of parts.** When two parts are merged, the lines that name the merged part name the other one afterwards. Two lines of one list may then name the same part, and readers add them up.
- **2026-12-27 (#1878):** a copy of a custom set is worth the sum of the pieces it has, because there is no set price. No incomplete discount applies, since missing pieces are not in the sum, and the share of priced pieces is told. Export and import of custom sets are in [0040](0040-own-export-and-import.md).
- **2026-12-27 (#1879): custom sets have a small set-scoring index of their own beside the catalogue's.** A match or a new version must count at once, and rebuilding the catalogue index for it would be slow. Its key is the catalogue's key plus the matched lines of the latest versions. One place decides which index a set belongs to. Ranking, needs and takes are the same code for both.
- **2026-12-27 (#1880): set scoring ranks custom sets with the catalogue's weights.** The engine ranks them from an index of their own in the same cache entry, so no catalogue set's number changes. A line no catalogue set holds counts as held by one set.

## Consequences

- The 4.14 to 4.15 step adds three tables, one column, indexes and triggers. No table is rebuilt and no older trigger is replaced.
- The rows of the new tables can be part of an Undo receipt. A copy change recorded before the upgrade can still be undone.
- The three tables are not in `AUTOINCREMENT_TABLES`: that check runs before the upgrade and would refuse every older file.
- **Rollback:** an older version refuses this file's schema. To go back, restore the backup taken before the upgrade, as for any schema step.

## Links

- Issues: [#13](https://github.com/Ulef1005/brick-work/issues/13), [#1868](https://github.com/Ulef1005/brick-work/issues/1868)
- Code: `brickwork/store4/custom_items.sql`, `brickwork/store4/connect.py`, `brickwork/store4/merge.py`
- Related: [0016](0016-data-model-4.md), the data model; [0040](0040-own-export-and-import.md), export and import; [0054](0054-own-models-in-the-set-model-table.md), models from the user's own files
