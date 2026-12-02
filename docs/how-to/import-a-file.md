---
audience: user
verified: 1.2
---

# Import a file

*Since 1.2.1.*

Do this to bring a collection or order file into Brick Work from **Workbench → Sync → Import** (`/workbench/sync/import`, linked from the Import card on the Sync hub). Brick Work reads these formats:

- **BrickLink XML**: a wanted list or an inventory. An `<INVENTORY>` file is a wanted list when an item carries `NOTIFY` or `WANTEDLISTID` (Brick Work's own BrickLink wishlist export writes `NOTIFY` on every item). Without those two, a file with `MINQTY` is a wanted list too, unless every item has `QTYFILLED` at or above `MINQTY`: that file is loose stock, as Brick Work's collection export writes it. So a fully filled BrickLink wanted list without `NOTIFY` or `WANTEDLISTID` imports as loose stock. A file with `QTY` alone is loose stock
- **Brick Work complete export (zip)**: the zip from Export · Complete export. Each section you tick comes in, and rows that differ from Brick Work are kept as they are.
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

Every row an import creates says **Added via** and its source: **Added via BrickLink file**, **Added via Rebrickable file**, **Added via Brickset file**, **Added via BrickTracker import** or **Added via Brick Work export**. An order import adds no **Added via**: it makes orders, not copies or loose stock.

A row for something you already have reads **already here** and is skipped. A wanted-list row is already here when the item is wished; any other row when it is owned. A file can list the same item and colour twice, for example a BrickLink wanted list with one part in two conditions. The second row then adds another copy or adds to the wished quantity. When the two rows ask for different conditions, the wish's condition becomes any.

## Undo

**Undo this import** on the result takes back everything the import changed, in one step. Undo is offered for 30 days after an import.

Undo is refused, and takes back nothing, when something this import wrote has changed since; the page still offers Undo. The change can be a set, loose-stock pile or wish that was edited or moved, or that has something new since (marks, flags, a part check, a photo, a Take or Give, an order), or a storage, place, flag, lot or wishlist that was edited. The page then says so, for a Brick Work complete export or a BrickTracker import with **Something from this import has changed since · undo the later change first**, for the other files with **Item changed · undo the later save first**. Undo that later change, then Undo this import again. Undo is also refused while the import is still running, when it is already undone, or when it has nothing to undo.

A Brick Work complete export that was already imported writes nothing more. Choose the file again to bring in other sections.
