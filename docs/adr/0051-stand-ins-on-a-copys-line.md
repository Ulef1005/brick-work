# 0051. Stand-ins on a copy's line

- **Status:** accepted
- **Date:** 2026-12-14
- **Decided by:** brick-work session, #1508

## Context

A copy's part line can be short of pieces, and the same part in another colour often sits loose in stock; the user wants to use it now and give it back later.

## Decision

- **One table `copy_part_substitute`.** Kept in `brickwork.db` (schema 4.12) with `id INTEGER PRIMARY KEY AUTOINCREMENT`, `copy_part_id INTEGER NOT NULL REFERENCES copy_part(id)`, `item_id INTEGER NOT NULL REFERENCES item(id)`, `color_id INTEGER NOT NULL REFERENCES color(id)`, `quantity INTEGER NOT NULL CHECK(quantity>0)`, `source_stock_id TEXT REFERENCES stock(id)` (nullable: the stock row the stand-in was taken from, schema 4.12, #1649), and `UNIQUE(copy_part_id, item_id, color_id)`. A row reaching quantity `0` is deleted, never kept at `0`.
- **Coverage of `missing` only.** Stand-ins cover `missing` only, never `damaged`. For every reader, `covered = min(missing, sum of the line's stand-in quantities)` and `surplus = sum - missing`.
- **`copy_part.missing` stays unchanged.** A stand-in does not alter `copy_part.missing`, so completeness, the Matchmaker, orders, and the missing lists are unchanged, and the exact part is still offered. The copy stays incomplete while only stand-ins fill its gaps, and its value is unchanged.
- **Take, give back, and `reduce_gap`.** Take writes a `stock_transfer` row of kind `part` (as a fill of that line in another colour; `copy_part_substitute` is the record of the stand-in). Give back writes no `stock_transfer` row. It adds the quantity to the source row when that row is live (same condition, storage and lot); an archived source comes back only at quantity `0` with no live row for its key; otherwise (no source, or a row taken before 4.12) it uses `stock.add_loose` as used. Take keeps the first source when two takes of one part and colour merge into one stand-in row (#1649). When a gap drops below the stand-ins (Take, Found, or an order allocation), the surplus stand-ins return to loose stock in the same receipt (`reduce_gap`). A saved missing count that lowers a gap does the same in its check's receipt (`checker`, #1649).
- **Merge, kind change, and list switch.** On item merge, `copy_part_substitute` moves with its item (`merge.MOVES`); two items standing in on one line in one colour are refused just as `copy_part` already is. `item_kind_guard` refuses a kind change while a stand-in names the item. A list switch that retires a line makes its stand-ins surplus for give-back.
- **Export and import.** The own export nests `substitutes: [{item, color, quantity}]` on each part line. Import reads a missing key as none; a stand-in that matches no item or colour counts as an unmatched line.
- **Candidate alternatives in Take.** Take offers loose stock of the same part in another colour first. Alternate parts and mould variants come later from catalogue `part_relationship` types `A` and `M` (slice 4), not in this ADR.

## Rejected

- **A `substituted` state on the line.** Rejected because it would change the meaning of `missing` for every reader.
- **A database check that the sum stays at or under `missing`.** Rejected because the sum moves with the gap; application code keeps it, the table does not.

## Consequences

- An upgrade from schema 4.9 adds `copy_part_substitute`, its indexes and item guards, and recreates `item_merge_guard` and `item_kind_guard`.
- The table comes with the 4.10 to 4.11 step (#1547); a 4.10 file made before #1530 (a development file) has no table, and that step creates it.
- The 4.11 to 4.12 step (#1649) adds the nullable `source_stock_id` column in place; rows from before it keep `NULL` and give back as before.
- **Rollback:** no released file holds a row, so a later step may drop the table.
- **Rollback of 4.12:** the step has no downgrade code. Stop the app first (no process may hold the file), then run this as one transaction in the sqlite3 CLI (or the same statements in one `BEGIN` ... `COMMIT`; the file is unchanged if it stops before `COMMIT`):
  ```sql
  BEGIN;
  DROP INDEX IF EXISTS copy_part_substitute_source;
  ALTER TABLE copy_part_substitute DROP COLUMN source_stock_id;
  UPDATE meta SET value='4.11' WHERE key='schema_version';
  COMMIT;
  ```
  The index goes first because SQLite refuses to drop an indexed column. Rows that hold a source keep their other columns. The 4.11 code then runs on the file. `tests/test_schema_412_1649.py` runs this block (`ROLLBACK_SQL`) and a rerun after an interrupted run.

**Limitation:** Undo of a stand-in receipt written under 4.12 is refused after this rollback, and stays refused after a re-upgrade to 4.12. The receipt keeps its `source_stock_id`, and the event log is append-only.

## Amendment of 2026-12-21 (#1655)

Slice 4 of #1511 has shipped: Take also offers alternate parts and mould variants. `get_part_alternatives` lists the other colours first, each entry marked `colour`, `alternate` or `mould`. This replaces "come later" in **Candidate alternatives in Take** above.
