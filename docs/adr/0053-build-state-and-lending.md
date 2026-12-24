# 0053. Build state and lending

- **Status:** accepted
- **Date:** 2026-12-24
- **Decided by:** the maintainer, in [#14](https://github.com/Ulef1005/brick-work/issues/14)

## Context

A copy knows whether its parts are complete, but not whether it is built, in progress or taken apart. People also take parts from one set to finish another, and want to know where those parts went.

Two facts are needed. One is the state of the copy. The other is which of its parts are lent, to which copy or to loose stock. A part must never count twice.

## Options considered

1. **A status flag for the state, and lent parts marked as missing.** It needs no schema step. But a lent part then looks lost, nothing says where it went, and a return cannot be checked.
2. **A stored count of lent parts on each line.** Reading is fast. But the count can drift from the rows it sums, and every write has to keep it right.
3. **One column for the state and one table for the lendings, with every count derived.** It needs one schema step and guard triggers. Each number has one source.

Recommendation: option 3, because a derived count cannot drift and the table can say where each part is.

## Decision

- **The state is `copy.build_state`:** `built`, `in_progress`, `disassembled` or `parted_out`. `NULL` means "Not set". It is nullable because Undo reads a column added later as `NULL` in older receipts.
- **Sealed is never stored as a state.** It comes from `copy.completeness`. Setting a copy to sealed clears `build_state` in the same transaction, and one Undo puts both back. A sealed copy refuses a state.
- **Parted out is not set by hand.** Its own action sets it, which comes in a later step.
- **One `copy_lending` row per take.** It names the donor's line, the quantity and exactly one target: a line of another copy or a row of loose stock. An ended row says `returned` or `not_coming_back`.
- **Ids are never used again.** The table has `AUTOINCREMENT`, because Undo deletes the row that a lend created. It is not in `AUTOINCREMENT_TABLES`: that check runs before the upgrade, when an older file has no such table.
- **Counts are derived.** `lent` is the sum of the open lendings of a line. `missing` stays as stored, and a lend does not change it. `found` is quantity minus missing minus lent.
- **Four triggers guard the table.**
  - `copy_lending_open_insert` and `copy_lending_open_update` allow an open lending only on a live line of a live, parted-out copy that is not sealed, and never for more than the line has. A line they fill must be live and in another copy.
  - `copy_lending_donor_guard` keeps the donor live, parted out and not sealed while parts are lent.
  - `copy_lending_line_guard` keeps a line's lent pieces and stops both lines of an open lending from being retired.
- **A lending row is written before `missing`.** Undo runs in the reverse order, so the triggers let it through.

## Consequences

- The triggers also stop an Undo that would reopen or break a lending. A lend leaves the donor's rows unchanged, so a comparison of rows does not see it.
- A copy whose only mark is its build state counts as touched. A sync removal and the Undo of Add leave it alone.
- The app's own export carries the state. Older exports without the field still import, and their copies read "Not set".
- The backlog is derived: a set belongs to it while at least one of its copies is sealed or disassembled.
- The 4.12 to 4.13 step (#1819) is additive. Every copy already there reads "Not set".
- **Rollback:** the step has no downgrade code, and an older version refuses the newer file. To go back, restore the backup made before the upgrade.

## Links

- Issues: [#14](https://github.com/Ulef1005/brick-work/issues/14), [#1819](https://github.com/Ulef1005/brick-work/issues/1819)
- Code: `brickwork/core/build_state.py`, `brickwork/store4/brickwork.sql`
- Related: [0051](0051-stand-ins-on-a-copys-line.md), stand-ins on a copy's line
