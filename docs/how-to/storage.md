---
audience: user
verified: 0.9
---

# Know where things are

*Since 0.5.0.*

Do this when you put things away or reorganise: record which box, drawer or shelf holds each set, minifigure, part lot or box, so you can find it again.

A storage is any place you name: a box, a drawer, a shelf, a room. Storages can sit inside each other. Anything without a storage is **Not stored**.

## Add a storage

1. Open **Workbench → Storage**.
2. Press **Add storage**.
3. Enter a **Name**, for example *Drawer 14*. Choose a **Type** (Box, Shelf, Drawer, Bin, Bag, Case, Cabinet, Room or Other) and, if it sits in another storage, choose that under **Inside**. Add a **Note** if you like.
4. Press **Add storage**.

To change a storage later, select it in the list and press **Edit**, change the fields and press **Save**.

If another storage already has the name, a note under **Name** says so and gives its code. You can still save.

## Give one thing a place

1. Open the item's page from **Collection**: a set's [copy](../concepts/collection-model.md), a minifigure, a part, an instruction or a box.
2. Press **Edit**.
3. Choose its **Storage**, or **Not stored**.
4. Press **Save**.

The page's facts then show where it is. A part [lot](../concepts/collection-model.md) has its own page; editing its storage applies to the whole lot.

If the edit gives a loose item the same item, colour, condition, lot and storage as another line of loose stock, the two lines merge into one. The notice says **Merged into existing stock**. Press **Undo** to split them again.

## Give many things a place

On any **Collection** list:

1. Turn on **Select mode**. On **Sets** it is in the **Filter** sheet.
2. Tick the items.
3. Press **Edit** in the bar.
4. Switch on **Storage**, choose the storage, and press **Save changes**.

To change other fields at the same time, see [Edit many at once](edit-many-at-once.md).

When you put selected loose stock into a new lot, the **Put selected stock in a lot** sheet also asks for a **Storage**.

### Many changes at once, through the API or an assistant

`PATCH /api/v2/copies` and `PATCH /api/v2/stock` (the assistant tools `bulk_edit_copies` and `bulk_edit_stock`) change up to 500 rows in one save. Copies take storage, condition, purchase location, completeness, build state, tags and statuses. Loose stock takes storage, condition, lot, purchase location and tags. Tags and statuses can be added, removed or replaced; replace swaps only flags of that kind. Archive goes on its own. A build state edit is refused on a sealed copy. A copy with lent parts cannot be archived, sealed or given another build state. Send `dry_run: true` first to see, per field, how many rows it changes and how many already have the value. One **Undo** takes the whole change back. A copy whose completeness or **Set is checked** changes loses **Checked on Rebrickable**, as it does when you edit one copy.

## Move things between storages

1. Open **Workbench → Storage** and select the storage that holds them.
2. Press **Select** and tick the sets, minifigures, part lots or other items to move. A set tile with several copies has a box beside each copy's bar, so you move one copy or all.
3. Press **Move to another storage**.
4. Under **Move to**, choose the new storage, or **Not stored**.
5. Press **Move selected items**.

A lot takes its parts with it: loose parts filed in that lot and in the same storage move too. Up to 1,000 items move at a time.

A line at the top of the page then says what moved and where, for example *3 sets moved to Shelf A2.* Press **Undo** beside it to put everything back. The line stays when you reload the page. It goes with your next change or when you leave the page.

## See what's in a storage

The list on **Workbench → Storage** gives each storage its label code (S-0002), name and type, then how many sets, figures and part lots it holds. Select one. A violet bar shows its code and name. Under it the sets appear as tiles with the set number, price and name, and one bar for each copy. The bar is to scale: the parts you hold in violet, the missing ones hatched, the ones still to check dashed. The line under the bar counts the copy's parts and then says what is open: so many missing, missing figures or damaged, **complete**, or so many still to check. A copy nobody has checked reads **Not checked**, with the logo's X. Below the tiles come the **Minifigures**, **Part lots** and **Other** items (instructions, boxes and the like). A storage with only a few items shows no search or filter; a longer one does. **Not stored** in the same list shows everything without a place. The name of a set, minifigure, part or other item opens its page; a lot has no page of its own, so its name is plain text. In select mode, choosing a name selects the row instead.

Each copy shows its build state as a tag beside its number, for example **#1 Parted out**, **#2 Disassembled** or **Sealed**. A copy with no build state shows no tag. See [Part out a copy](part-out-a-copy.md) for what **Parted out** means and how to get lent parts back.

On the **Collection** lists you can also filter by **Storage** or group by it.

## Archive a storage

1. Select the storage and press **Edit**.
2. Open **Archive storage**. It shows how many copies, loose entries, pieces and lots it holds.
3. Move the items elsewhere first, or tick **Move everything to Not stored, including lots**.
4. Press the **Archive storage** button.

The storage disappears from lists and pickers. A line at the top of the page says what was archived and what moved to **Not stored**. Press **Undo** there, or later in **History**, to bring it back.

## History and Undo

Open **History** at the bottom of **Workbench → Storage**. It lists storages you added or changed, moves and archives made on that page, newest first, each with an **Undo** while it can still be undone.

Each row says what happened, for example *3 sets moved from Drawer 12 to Shelf A2*. The filter shows only **Moved**, **Added or changed**, **Archived** or **Undone** rows.

## Purchase locations

Where things came from lives next door. On **Workbench → Storage**, follow **Purchase locations**.

- The list shows each place with its **Kind** and the **Orders** whose store has the same name. It also shows the number of **Copies** bought there, when it was **Last used** and what you **Spent** (from the price paid, per currency).
- Choose a **Kind** (BrickLink store, Online shop, Shop, Market, Fair, Private or Other) and it saves at once.
- Press a place's name to see the sets bought there.
- **Add location** opens **Tools & Admin → Owners, tags and places** (the **Values** page) on the purchase places.

To record where a copy came from, open it, press **Edit** and choose its **Place**.

## What next

- [Pick parts](pick-parts.md) from your sorted loose stock.
- [Match stock to sets](match-stock-to-sets.md).
- [Receive a parts order](receive-an-order.md): allocation can file loose stock straight into a storage.
- [Undo a change](undo-a-change.md).
