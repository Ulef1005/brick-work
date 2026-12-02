# 0044. Sync-run Undo is kept but frozen

- **Status:** accepted
- **Date:** 2026-12-02
- **Decided by:** Ulf, in the product session, 2026-12-02, asked whether the sync area should offer Undo at all because it costs too much to build: "Keep, but freeze it (Recommended)".

## Context

A sync run can be undone from its result ([0042](0042-sync-run-as-a-job.md)). Each new kind of sync write (a send, a wishlist pull, a split count) needs its own Undo path: a baseline, a guard against later edits and tests. The #886 review round found several Undo bugs in N (#890, #894), and every new write planned for T would need more of this machinery.

## Decision

- Sync-run Undo ships in v1.2.1 as it is, with the #890 and #894 fixes, and gets no new scope.
- No new sync write gets an Undo: #862 (the Brickset count send) loses its Undo; the #872 send and the wishlist pull get none; #837 item 1 is narrowed to an honest message, with no search across a whole run.
- A fix that needs new Undo machinery goes to product first.
- Import Undo and the edit path's Saved · Undo are not affected.

## Alternatives

- **Remove sync-run Undo before v1.2.1.** Rejected: it would take away something that works, and sync runs make no backup beforehand.
- **Remove it after v1.2.1.** Rejected for the same reason; a bulk remove waits for #58.
- **Keep building Undo for every new write.** Rejected: it costs too much for the value.

## Consequences

- A sync write added after v1.2.1 cannot be taken back from its run. Its preview has to be clear before the send, and the release notes say so.
- Undo of a run covers only the writes that existed in v1.2.1.
