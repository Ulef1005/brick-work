# 0051. Stand-ins on a copy's line

- **Status:** accepted
- **Date:** 2026-12-14
- **Decided by:** brick-work session, #1508

## Context

A copy's part line can be short of pieces, and the same part in another colour often sits loose in stock; the user wants to use it now and give it back later.

## Decision

- **One table `copy_part_substitute`.** Kept in `brickwork.db` (schema 4.10) with `id INTEGER PRIMARY KEY AUTOINCREMENT`, `copy_part_id INTEGER NOT NULL REFERENCES copy_part(id)`, `item_id INTEGER NOT NULL REFERENCES item(id)`, `color_id INTEGER NOT NULL REFERENCES color(id)`, `quantity INTEGER NOT NULL CHECK(quantity>0)`, and `UNIQUE(copy_part_id, item_id, color_id)`. A row reaching quantity `0` is deleted, never kept at `0`.
- **Coverage of `missing` only.** Stand-ins cover `missing` only, never `damaged`. For every reader, `covered = min(missing, sum of the line's stand-in quantities)` and `surplus = sum - missing`.
- **`copy_part.missing` stays unchanged.** A stand-in does not alter `copy_part.missing`, so completeness, the Matchmaker, orders, and the missing lists are unchanged, and the exact part is still offered. The copy stays incomplete while only stand-ins fill its gaps, and its value is unchanged.
- **Take, give back, and `reduce_gap`.** Take writes a `stock_transfer` row of kind `part` (as a fill of that line in another colour; `copy_part_substitute` is the record of the stand-in). Give back uses `stock.add_loose` and writes no `stock_transfer` row. When a gap drops below the stand-ins (Take, Found, or an order allocation), the surplus stand-ins return to loose stock in the same receipt (`reduce_gap`).
- **Merge, kind change, and list switch.** On item merge, `copy_part_substitute` moves with its item (`merge.MOVES`); two items standing in on one line in one colour are refused just as `copy_part` already is. `item_kind_guard` refuses a kind change while a stand-in names the item. A list switch that retires a line makes its stand-ins surplus for give-back.
- **Export and import.** The own export nests `substitutes: [{item, color, quantity}]` on each part line. Import reads a missing key as none; a stand-in that matches no item or colour counts as an unmatched line.
- **Candidate alternatives in Take.** Take offers loose stock of the same part in another colour first. Alternate parts and mould variants come later from catalogue `part_relationship` types `A` and `M` (slice 4), not in this ADR.

## Rejected

- **A `substituted` state on the line.** Rejected because it would change the meaning of `missing` for every reader.
- **A database check that the sum stays at or under `missing`.** Rejected because the sum moves with the gap; application code keeps it, the table does not.

## Consequences

- An upgrade from schema 4.9 adds `copy_part_substitute`, its indexes and item guards, and recreates `item_merge_guard` and `item_kind_guard`.
- A 4.10 file made before this step (an unreleased development file) does not get the table, so such a file is rebuilt from a 4.9 file or an export (precedent: #1336).
- **Rollback:** no released file holds a row, so a later step may drop the table.
