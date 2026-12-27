---
description: "Name the items Brick Work could not place: merge a local part or figure into its catalogue item, check links, or undo a merge."
audience: user
verified: 1.0
---

# Resolve unresolved items and merge items

*Since 0.6.0.*

Do this when Brick Work holds an item it cannot yet name:

- a part or figure the migration could not place
- an item you added without a number
- a local item that is a catalogue item under another number

Open **Manage → Tools & Admin → Unresolved items**. The list holds only what needs a decision: the hub row says how many. The page title says how many items wait for a decision. Use the search box to find an item. Use **Filters** to show one reason (merge candidates, links to check, no candidate, kind differs, from the migration, unidentified, colour not known for this part). **Sort** orders the rows, and the chips remove a filter. The count above the rows follows.

The section **Lines of custom sets** sits above the other items. It lists the lines of your custom sets' parts lists that are still open, and the page title counts them too. Each answer there saves at once, unlike the other decisions on this page. See [Match the lines that are still open](add-a-custom-set.md#match-the-lines-that-are-still-open).

## What each row asks

- **May be this catalogue item** (a local item with candidates). Each candidate is a card with its picture, number and name. A candidate is a catalogue item the migration suggested, or one whose BrickLink number is the same as this item's. The card says which, and whether your copies already use it (*Your copies use this one · 2 part lines*). **Merge into this** moves everything that named the local item (copies, loose stock, wishes, prices, links, pictures) onto the catalogue item. The dashed card beside it has **See what moves**, which opens the merge page for that pair. You can also type a number in the box under the row and press **Merge into the item with this number**.
- **Guesses to check.** The question above the cards is *Which BrickLink figure is it?* (or set, or part). The row shows the item's own picture, large. Each guess is a card with its BrickLink picture, number, name and the reason it was guessed. **This one** makes that guess yours, so a catalogue refresh no longer replaces it. It also removes the item's other guesses for the same colour. That is one decision (one event in the history). **None of these** removes every guess of the item, also as one event. **Type a number** lets you give the item a BrickLink number yourself. A guess whose picture BrickLink does not have shows a *No image* tile and can still be chosen. A guess for a local item that names a Rebrickable number cannot be chosen: merge the item into that catalogue item instead.
- **Colours.** A part row shows the colours your collection holds the part in, each as a colour chip with its name. A guess for one colour only shows that colour on its card.
- **A status to check.** **Keep as unmatched** records that you looked and the item stays as it is. When BrickLink and the catalogue disagree on an item's kind, **Move to …** changes the kind.
- **No number at all** (an item added as unidentified). Type its BrickLink number and press **Link BrickLink number**, or merge it into the catalogue item that it is.
- **Colour not known for this part** (a loose part held in a colour the catalogue does not know for that part, or in [Unknown]). The row names the colour it is held in and the quantity. Each colour the catalogue knows the part in, most common first, is a button **Change to <colour>**. **Other colour** lets you pick any other colour (starting at "Pick a colour"; **Change colour** stays disabled until a colour is picked). A change moves the row to that colour once saved. If a loose row with the same part, colour, condition, lot and storage already exists, the row merges into it. The quantities are added, and the other row is archived. The row leaves the list once it is in a colour the catalogue knows. **Undo** after saving puts the row back in its colour (and the merged row back as it was).

The pictures of guesses come from BrickLink. The page shows the ones it already has and asks for the missing ones when a card comes into view, one at a time. It keeps what it fetches in the media folder, and a picture BrickLink does not have is not asked for again for a day. Choices are not saved one by one: see [Save your decisions together](#save-your-decisions-together). Each saved change is still its own event in the history ([Undo a change](undo-a-change.md)).

## Save your decisions together

Decisions on the Unresolved items page do not save one by one. You pick each decision in place, review the list, and save them all together.

1. **Choose a decision on a row.** It stays pending until you save: a merge candidate ("Merge into this"), a guess ("This one," "None of these"), a colour row ("Change to <colour>," or a colour picked in "Other colour"; the picker starts at "Pick a colour" and "Change colour" stays disabled until a colour is picked), "Keep as unmatched," "Move to <kind>," "Link BrickLink number," or "Merge into." Several decisions of one item save together. Each colour row, each status and each guess is its own decision. A merge replaces the earlier merge or guess of the same item. A guess replaces the earlier guess for the same colour, so guesses for different colours stay pending together.
2. **Review or clear pending rows.** Each pending row is marked "To save · <what>." Use its "Clear" button to drop that choice, or "Clear all" to drop every pending choice.
3. **Check the summary bar.** It stays at the foot of the page (on a phone, above the tab bar) and shows "<n> changes to save" with the kinds and one "Save changes" button.
4. **Save.** **Save changes** sends all pending choices in one request. While a save is in flight, the choices are locked. Each change is still its own event in the history.
   - A change the server refuses stays on the page, marked **Not saved** with the reason; the other changes are saved.
   - A request that fails with an error leaves every decision pending, and the earlier **Undo** notice stays. Try again.
   - If the response is lost, the page says it is not certain whether this was saved. Open the page in a new tab to see what was saved. Your choices stay visible but locked until you press **Reload page**, which discards them.
5. **Undo a save.** After **Save changes**, the page reloads and shows the notice "Saved <n> changes" (with "· <n> not saved" when some were refused) with **Undo**; one **Undo** reverts the whole save ([Undo a change](undo-a-change.md)).

Pending choices live in the open page only:

- Leaving the page with changes pending asks first, with three buttons: "Save changes and go," "Leave without saving," "Stay on this page." "Save changes and go" saves first and opens the page you chose; when you come back to Unresolved items, the notice with **Undo** is there. While a save is in flight, Escape and a press outside the dialog do not close the leave prompt.
- A reload or a closed tab gets the browser's own prompt.
- On a read-only instance the page cannot change anything.

## Merge from an item's page

Open the local item and press **Merge into…** in its Links card. The page suggests the likely items; search by number or name for another. Pick one to see **What moves** (copies, part lines, loose stock, wishes, prices, links, with the count of each). It also shows how many rows the other item already has, which keep as they are. Press **Merge into …** to confirm. The item you merged into opens with **Undo**.

If the merge is not allowed the page says why in plain words and offers no button. This happens when:

- the item is part of the catalogue
- the other item was merged already
- the kinds differ
- a copy holds a line for both items
- a job for one of them is queued, waiting or running: wait for it to finish, then try again. A fetch job cannot be cancelled. A bulk action that has not started can, in Jobs. A download that is not running can, from its own Cancel. Anything else finishes by itself

If Brick Work is busy (a sync or a job holds the database) the page says **Busy, try again**; nothing was changed. On a read-only instance the page is closed.

## Unmerge

The item you merged into lists **Merged into this item**, with **Unmerge** for each. Visiting a merged item's old address opens its survivor and says so. Unmerge puts every row back exactly. It is greyed out, with the reason, when a row it moved has changed since: undo the later change first, then unmerge.

## What a merge does

A merge is allowed only for a local item (or one the catalogue has retired), into an item of the same kind that is not merged itself. The local item stays in the database, marked as merged, and its page redirects to the item it went into.

- **Added up.** Loose stock of the same condition, lot and storage becomes one row with the quantities added; the other row is archived. Two wishes for the same list and colour become one with the quantities added.
- **The catalogue item's row stays.** Where both items hold the same price key, property, picture, link, set preference or status, the catalogue item's row stays and the local one is dropped. A migration guess that asked for this decision is dropped too.
- **3D models move over.** The models of a set (and a kept "no model" answer) come over after the survivor's own. Where both sets hold the same model file, the survivor's row stays; a model whose file is only on the local item keeps that file. A set that has a downloaded 3D model cannot change kind; models not yet downloaded are dropped by the move, and Undo brings them back.
- **The number is kept.** The local item's own number stays on the catalogue item as a link, so the number still finds it.
- **Refused.** A copy, a loose figure or a fetched part list that holds a line for both items in one colour. Correct that line by hand first; the message names the copy.

A set's models from your own files come over with the other models and are numbered on. When both sets hold the same file of your own, one row stays, and it stays live if either was live. An own model does not stop a set from being looked up for an OMR model. Undo brings both sides back as they were. A set with an own model, even a removed one, cannot change its kind, and the page says why.

**Undo** on a merge puts every row back exactly. It is refused with **… changed since the merge · undo the later change first** once any of those rows has been changed since.

## Moving an item to another kind

An item whose kind was guessed from its theme can be wrong (a set that is in fact a gear item). When BrickLink says so and the item is already held, **Move to …** changes its kind. It replaces the copies by loose stock of the new kind, or the other way round, and keeps the condition, storage, price, note, flags and photos. It is refused when it would lose something: a copy with part lines, a damaged piece becoming a copy, or a lot. Undo restores the copies or stock rows exactly.

## Two catalogue items for one thing

A merge is for a local item. When both items are catalogue items (an older and a reissued variant of a figure), move what you own from one to the other instead. Use **Change variant…** beside **Merge into…** on the item page: [Change an item's variant](change-variant.md).
