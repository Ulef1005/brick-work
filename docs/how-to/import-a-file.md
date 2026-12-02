---
audience: user
verified: 1.2
---

# Import a file

*Since 1.2.1.*

Do this to bring a collection or order file into Brick Work from **Workbench → Sync → Import** (`/workbench/sync/import`, linked from the Import card on the Sync hub). Brick Work reads these formats:

- **BrickLink XML**: a wanted list or inventory. An `<INVENTORY>` file is a wanted list when an item carries `NOTIFY` or `WANTEDLISTID`. Brick Work's own BrickLink wishlist export writes `NOTIFY` on every item. Without those two, a file with `MINQTY` is a wanted list too, unless every item has `QTYFILLED` at or above `MINQTY`: that file is loose stock, as Brick Work's collection export writes it. So a fully filled BrickLink wanted list that carries neither `NOTIFY` nor `WANTEDLISTID` imports as your items. A file with `QTY` alone is loose stock
- **BrickLink order XML** (or paste an order e-mail for BrickLink orders)
- **Rebrickable CSV**
<!-- vale Microsoft.FirstPerson = NO -->
- **Brickset My Sets CSV**
<!-- vale Microsoft.FirstPerson = YES -->
- **BrickTracker `app.db`**

In read-only mode the page shows no form.

## Steps

1. Choose a file, or paste an order e-mail for BrickLink orders.
2. Choose what the file carries with the ticks.
3. Read the **Preview** of what the import will add or change.
4. Run the import to see the result, with **Undo this import**.

## What an import makes

Every row an import creates says **Added via File import** (BrickTracker rows say **Added via BrickTracker**).

A row for something you already have reads **already here** and is skipped. A wanted-list row is already here when the item is wished; any other row when it is owned. A file can list the same item and colour twice, for example a BrickLink wanted list with one part in two conditions. The second row then adds another copy or adds to the wished quantity. When the two rows ask for different conditions, the wish's condition becomes any.

## Undo

**Undo this import** on the result takes back everything the import changed. It is one step: if Undo is refused because a row changed since, nothing is taken back and the page still offers Undo. Undo is offered for 30 days after an import.
