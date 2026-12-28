---
audience: user
verified: 1.0
---

# Edit many at once

*Since 1.4.0.*

Use this when you want to change several sets or loose items at once in a list under **Collection**.

## Select

1. Open a list under **Collection** and turn on **Select mode**. On **Sets** it is in the **Filter** sheet. On the other lists it is under **Options**; on a phone it is in the **Filters** panel.
2. Tick the rows you want. Hold **Shift** and tick a second box to tick every row between the two.

The bar at the bottom counts copies, not tiles, because one tile can hold several copies. On the other lists it counts lots of loose stock.

- Choose **Select page** to tick the whole page.
- After that, choose **Select all 25 matching the filter** (with your own number) to add the rest of the filtered list.
- Choose **Clear** to start again. Choose **Cancel** to leave **Select mode**.

Your selection stays when you move to another page or change the filter. If the filter hides some selected items, the bar says so, for example `4 copies selected, 2 hidden by the filter`. Hidden items are changed too.

One edit changes at most 500 copies. If more would be ticked, only the first 500 are selected. Rows under **In sets** cannot be ticked. A viewer or a read-only page has no **Select mode**.

## Change

1. Choose **Edit** in the bar to open the sheet.
2. Switch on only the fields you want to change. Everything else stays as it is.
   - On **Sets**, you can change **Storage**, **Condition**, **Completeness**, **Build state**, **Tags**, **Statuses** and **Purchase location**.
   - On the other lists, for loose stock, you can change **Storage**, **Condition**, **Lot**, **Tags** and **Purchase location**.
3. Choose the new value for each field you switched on.
4. Read the line under each field. Before you save, it says what the edit would do, for example `Changes 3 copies. 1 is Used already.`
5. Choose **Save changes**.

## Tags and statuses

For **Tags** and **Statuses**, choose what to do with the items you pick:

- **Add** adds the chosen tags or statuses and keeps the rest.
- **Remove** takes off only the chosen tags or statuses.
- **Replace** sets only the chosen tags or statuses and takes off all others of that kind. With none chosen, **Replace** removes them all.

## Undo

**Save changes** updates every selected copy in one step. After the page reloads, a line above the list says what changed, with an **Undo** button.

Choose **Undo** to put every copy back. If a copy has changed since, nothing is undone and the page says how many copies changed.

## When nothing is changed

If even one selected copy cannot take the change, the whole edit stops and the sheet says why, starting with `No copy was changed.` For example:

- Setting a **Build state** on a sealed copy. Open the box first by changing **Completeness**.
- Archiving, sealing or changing the **Build state** of a copy that has lent parts.

For loose stock, a refused edit starts with `No loose stock was changed.`

## Archive or make a lot

- Choose **Archive** in the bar to take the selected items off the list. Confirm with **Archive** in the sheet that opens. **Undo** brings them back.
- On the lists for loose stock, choose **New lot** to put the selected items in a new lot.
- On a phone, **Archive** and **New lot** are under **More**.

To make many changes at once without the web page, see [Many changes at once, through the API or an assistant](storage.md#many-changes-at-once-through-the-api-or-an-assistant).
