---
audience: user
verified: 1.2
---

# Import a file

*Since 1.2.1.*

Do this to bring a collection or order file into Brick Work from **Workbench → Sync → Import** (`/workbench/sync/import`, linked from the Import card on the Sync hub). Brick Work reads these formats:

- **BrickLink XML**: a wanted list or inventory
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

## Undo

**Undo this import** on the result takes back everything the import changed. Undo is offered for 30 days after an import.
