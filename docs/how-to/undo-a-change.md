---
audience: user
verified: 0.9
---

# Undo a change

*Since 0.5.0.*

Do this when you saved something by mistake: a wrong count, a copy archived too early, a batch added to the wrong lot. Brick Work records every change as an event, and most events can be undone.

## In the app

Undo appears where you made the change:

- **Right after a save.** The notice that confirms a save ends in **Undo** on item pages, in **Manage → Add**, in **Part Spotter** and in **Set Inspector**. On an item page the Undo stays offered while that browser tab is open, also after a reload. In Set Inspector, **Undo** shows once there is something to undo; right after **Start over** it brings your earlier answers back.
- **On the planning screens.** **Undo** appears next to the message at the top of the page after a pin or a change to the repair settings on Complete sets. It also appears after any change to the lists on the Wishlist.
- **In a history list.** **Part Runner** and **Matchmaker** list **Recent saves**. A storage location's page has **History**, and an order has **Allocated pieces** and **History**. Each row that can still be undone has an **Undo** button; rows already undone say **Undone**.
- **For tokens.** After you revoke an API token, the banner offers **Undo** for 10 minutes.
- **In Tools & Admin.** After **Save settings** the page offers **Undo**, and after you remove a source key the key's card does. **Unresolved items** offers it after a save: one **Undo** reverts every decision saved together, a merge included ([Resolve unresolved items and merge items](merge-items.md)). An answer to a line of a custom set has its own **Undo**.

Press **Undo**. The change is reversed and recorded as a new event. An Undo cannot be undone itself; make the change again instead.

### When Undo is refused

Undo puts back the state from before your save, so it first checks that nothing has changed since. If a later save touched the same rows, Brick Work refuses with a message such as **Item changed · undo the later save first**. Undo the later change first, then this one. Set Inspector says **This answer changed elsewhere. Reload before undoing.** You can undo the replacement of a custom set's parts list from the set's page, but not once the parts it moved to loose stock were used. See [Import a new version of its parts list](add-a-custom-set.md#import-a-new-version-of-its-parts-list).

### What Undo can't take back

- Import jobs, price lookups and pictures already stored. Picture refresh says so: **No Undo for picture refresh**. The copies a **Fetch from Rebrickable** made are the exception: Undo on the Add page takes them back like any other Add row.
- Requests already spent from a source's daily budget, such as Brickognize identifications.
- Changes sent to Rebrickable or Brickset with collection sync. Undo in Brick Work cannot reach the other site.
- A database check, a database export, and an Undo itself.

Archiving is not deleting. An archived copy, list, location or value stays in the database, and Undo restores it.

## Through the API

Every write through the API returns an `event_id` and, when the change can be undone, an `undo_url`:

```json
{"data": {"...": "..."}, "event_id": 4812, "undo_url": "/api/v1/events/4812/undo", "idempotent_replay": false}
```

To undo it, send `POST` to that `undo_url` with no body, a token with the `write` scope and an `Idempotency-Key` header:

```sh
curl -X POST http://127.0.0.1:3333/api/v1/events/4812/undo \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Idempotency-Key: $(uuidgen)"
```

One endpoint undoes every kind of change, including changes made in the app. Find their ids with `GET /api/v1/events`, which marks each event `undoable` and `undone`.

The answers:

- `200` with `already_undone: false`: the change is reversed.
- `200` with `already_undone: true`: it was undone before; nothing happens.
- `409 undo_blocked`: a later change touched the same rows. The message names what to undo first.
- `409 not_undoable`: this event is not a change that can be undone.

An API write that changed several things at once is one event, and its Undo reverses all of them. Undoing a token, source key or source change needs the `admin` scope, as making it did.

Assistants connected over MCP get the same with the `undo_event` tool.

## What next

- [Back up and restore](back-up-and-restore.md) before a change too large to undo row by row.
- [Connect an assistant](connect-an-assistant.md) to create a token.
- [Receive an order](receive-an-order.md) for allocation Undo in context.
- [Commands](../reference/cli.md): `brickwork wishlist undo` takes back a wishlist change from the command line.
