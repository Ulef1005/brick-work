# 0045. A BrickLink `<INVENTORY>` file is read as a wanted list or as items

- **Status:** accepted (PR #905 for #898 merged)
- **Date:** 2026-12-02
- **Decided by:** product, 2026-12-02, on #898 (reversible, no schema change), refined the same day after the brick-work review found that the wishlist export writes `QTYFILLED`.

## Context

BrickLink uses the `<INVENTORY>` root for both a wanted list and a store or parts inventory. The Import page read every `<INVENTORY>` as loose stock. So a BrickLink wanted list, including Brick Work's own BrickLink wishlist export, came back as owned parts (#898).

## Decision

The file decides; the page does not ask. In `brickwork/core/add.py`:

- A `<WANTEDLIST>` root is a wanted list.
- An `<INVENTORY>` in which any `ITEM` carries `NOTIFY` or `WANTEDLISTID` is a wanted list. Brick Work's own wishlist export writes `NOTIFY` on every item, so it round-trips.
- Without those two tags, a file with `MINQTY` is a wanted list too, unless every item has `QTYFILLED` at or above `MINQTY`. Such a file is your items (loose stock), as Brick Work's collection export writes it. A `MINQTY` of -1 or 0 counts as 1.
- A file with `QTY` alone is loose stock. An empty element counts as absent.

## Alternatives

- **Ask on the page which kind the file is.** Rejected: one more step for every import, and the file already tells.
- **`MINQTY` alone means a wanted list.** The first option, rejected after the review: the wishlist export writes `QTYFILLED`, and the collection export writes `MINQTY` too.

## Consequences

- A fully filled BrickLink wanted list without `NOTIFY` or `WANTEDLISTID` imports as loose stock. The how-to `import-a-file.md` names it.
- The collection, gaps and short-order exports write neither tag, so they still import as items.
- Tests: `tests/test_import_wanted_inventory_898.py`, including a round trip of the own export with its `<INVENTORY>` root.
