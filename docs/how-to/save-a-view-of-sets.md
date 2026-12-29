---
description: "Save the filters, search and sort of the Sets page as a view, open it again with one tap, rename, change, delete or export it."
audience: user
verified: 1.4.0
---

# Save a view of your sets

*Since 1.4.0.* A view is a set of filters, a search and a sort on **Sets** that you keep under a name. Open it again any time and the list shows the sets it matches, now.

## Save a view

1. On **Sets**, set the filters you want (see [Browse your sets](browse-your-sets.md)), type a search or choose a sort.
2. Press **Save as a view** in the row of chips. A sheet opens with the name proposed and the filters written out: **Shows sets that match: … · Sorted by number**.
3. Type a name (60 characters at most) and press **Save**. The view shows up in the row above the list, with the number of sets it matches.

The view keeps the search, every filter on **Sets**, the sort and its direction. A lot and a flag are kept by their identity, so a renamed lot still works.

## Open a view

Press a view's name in the row above the list. **All sets** goes back to the whole list. On a phone the row folds into **View: <name> · <count>**; press it to choose from the list.

The number on a view is the number of sets the page lists for it. A view never widens: when no set matches, the list says **No set matches this view now. It fills by itself when one does.**

## When a filter value is gone

A storage, tag, lot, theme or year you saved may be gone later: you deleted it, or no set has it any more. The view does not drop that filter and does not show all sets. It keeps a chip such as **Storage: A2 (deleted)**, and the list stays empty for that part of the view until the value comes back.

## Change, rename or delete a view

When you change the filters of an open view, the row shows **Changed** with two actions:

- **Save changes** stores the new filters in this view.
- **Save as a new view** keeps the old view and makes a second one.

Open the **More** button, which only shows on an open view, to:

- **Rename**: the same sheet with the name filled in. A name you already use for another view is refused with **You already have a view with this name.**
- **Delete**: the view goes; **View deleted** shows with **Undo** next to it, which brings it back.
- **Download as CSV**: a file of the sets the view lists, with the number, name, theme, year, copies in the view, status, storage and missing parts. An empty view gives the header only.

## Read-only

On a read-only instance the views are listed and open, but no **More** button and no save buttons show.

## Where the views go

Your saved views are part of your own export, so a restore brings them back. The API and the MCP tools can list, create and change them too; see [the API v2 reference](../developer/api-v2-reference.md).
