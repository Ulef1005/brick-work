---
audience: user
verified: 1.0
---

# The data model: Two files and one id per item

*Since 0.6.0.*

Brick Work keeps what anyone could download apart from what only you have. That split explains why a catalogue update never touches your collection, why the catalogue needs no backup, and why every item has a number of Brick Work's own.

## Two files

**`catalogue.db`, the catalogue.** Rebrickable's catalogue: every set, part, minifigure and colour, the part lists of sets and figures, element ids and picture addresses. It also holds the mapping to BrickLink numbers and, if you load them, BrickLink's own item lists. It can be rebuilt at any time from Rebrickable's free download, and only the catalogue builder writes it.

**`brickwork.db`, your collection.** Copies, loose stock, lots, storage, wishes, orders, prices, your decisions about numbers, part lists that cost an API call, items that exist only in your collection, keys, tokens and settings. It cannot be rebuilt from anywhere else: this is the file you back up. Pictures, your own photos, instruction PDFs and 3D models are files in the media folder (`data/images`, `data/thumbs`, `data/instructions`, `data/identifications`, `data/models`) that the database points to; back them up with it ([Back up the media folder](../how-to/back-up-and-restore.md#back-up-the-media-folder)).

The two files are a pair. The collection file is bound to one catalogue. **Run integrity check** on the **Database** page (**Tools & Admin → Maintenance → Backup and database check**) confirms that they belong together ([Back up and restore](../how-to/back-up-and-restore.md#check-the-database)).

## A Brick Work id for every item and colour

Every set, part, minifigure, booklet, box and colour has a **Brick Work id**, a running number. Rebrickable and BrickLink numbers are not ids. They are links that point at an item.

- **Catalogue items** are numbered by the catalogue builder. A new download keeps every id it already knows, matched by Rebrickable's number, so an update never renumbers what your collection uses.
- **Items born in your collection** get numbers from 1,000,000,000 up:

    - an item you added by its BrickLink number only
    - a set newer than the catalogue fetched through Rebrickable's API
    - an item you added before it was identified

    The two ranges never meet.
- An id is **never reused**. When you merge a duplicate into a catalogue item, the old id points to the new one ([Resolve unresolved items and merge items](../how-to/merge-items.md)).

The item page's address uses this id (`/collection/item/<id>`), and so does API v2.

## Links to Rebrickable and BrickLink

An item reaches other catalogues through **links**. One item can have several numbers at one catalogue, and a link can hold for one colour only. A leg part, for example, is one BrickLink number in Black and another in every other colour. Each link has a status that says where it came from: *matched*, *inferred*, *manual* or *to check*. "This item has no BrickLink number" is stored as a fact about the item, so a price update knows to skip it rather than fail.

Brick Owl's id for a set is a link too. Brick Owl's lookup finds it the first time the set is sent there, and the next send does not ask again.

Prices, BrickLink exports and order matching follow these links. When there is a choice, you set the preferred number ([See an item's links and its preferred number](../how-to/links-and-preferred-numbers.md)).

## Part lists

A **part list** is what goes into a set or a figure. A copy names the list it was built from:

- a Rebrickable version from the catalogue (sets can have several versions), or
- a list stored in your collection file: BrickLink's list for that set, or Rebrickable's list of a set newer than your catalogue.

A copy's own lines (what is missing, what you checked, what you took from loose stock) belong to the copy, not to the catalogue. When you switch a copy to another list, its lines are updated in place. Lines that stay keep their marks, new lines are added and vanished lines are retired, so your check history always points at real lines. A new catalogue never switches a copy by itself. When it changes the list a copy was built from, the copy says so and offers **Switch to the current list**, and you decide ([Choose and switch a part list](../how-to/part-lists.md)).

## The collection on top

Copies, minifigures, loose stock, lots, storage, wishes and orders are described in [Sets, copies, lots and stock](collection-model.md). In this model they all name items and colours by Brick Work id. That is why they work the same for an item from the catalogue, from BrickLink only, or one you have not identified yet.

A copy, a loose-stock row and a wish also record **where they came from**. *Added via* says how the row arrived: by hand, through a site's sync, from a file, by an import, or through the API, the command line or an assistant. It never changes. *Last synced from* lists each site and list a sync matched the row to, newest first. A row made before this was recorded reads *Before this release*.

## Updating the catalogue

**Re-download** and **Rebuild** in **Tools & Admin → Maintenance → Catalogue** build a new `catalogue.db` beside the old one and swap it in when it is ready. Then they reconcile your collection with it ([Settings and maintenance](../how-to/settings-and-maintenance.md#catalogue)). A new file is checked before it is swapped in, and one that fails its checks never replaces the old one. **Rebuild** moves the current file aside rather than deleting it. From that file it takes over only what your collection needs of the entries Rebrickable no longer lists. Nothing you own is stored in the catalogue file, so a build never changes your collection.

Each build also works out up to five facts per set. A set can have a part, or a part in a colour, that no other set has. It can have a figure that no other set has, or a part that was new that year. And it can be the largest of its theme and year. A catalogue built before this has none until the next **Re-download** or **Rebuild**, and no page shows them yet.

## Every change is an event

A save writes one **event** that names what changed. That is what **Undo** reverses, and it is the history the API's audit log shows ([Undo a change](../how-to/undo-a-change.md)).

## From 0.5

A 0.5 collection (schema 3.3) is moved with `brickwork migrate4`. The command reads the old file without changing it and translates every BrickLink number and colour to a Brick Work item and colour. It then proves the result and writes a report of everything it could not carry ([CLI](../reference/cli.md#migrate4)).

Since 4.0 the schema has gained 3D set models (4.10), stand-in parts (4.11 and 4.12), and the build state of a copy (4.13). The 4.13 step also adds the table for the parts a copy lends; see [Schema steps after 4.0](../data-model-4.0/data-model-design.md#schema-steps-after-40). The full design, with the tables and the reasoning, is [Data model 4.0 design](../data-model-4.0/data-model-design.md), and the DDL and the estimate are in [`docs/data-model-4.0/`](https://github.com/Ulef1005/brick-work/tree/main/docs/data-model-4.0) on GitHub.

Schema 4.14 adds four columns to `set_model`, the table of a set's 3D models. `origin` says where a model comes from: `omr` for models from the repository, `own` for models from your own files. The other three are for own models only: `link` is the web address you typed, `file_name` is the name of your file, and `removed_at` is the time the model was removed. A removed row is kept so Undo can bring it back.

Schema 4.15 adds three tables for custom sets, the sets no catalogue knows. `custom_item` holds your own number, the designer, the link and the licence. `custom_item_version` holds each version of the parts list, and `custom_item_line` its lines as they were read. A copy names the version it was built from in `copy.custom_version_id`. A line is `matched`, `inferred` or `unmatched`. Only matched lines reach a copy. The photo of a custom set is a `photo` row without a copy, and its PDF is an `instruction_file` row.

Schema 4.16 adds the table `instruction_folder_file` for PDFs read from a mounted instruction folder. It holds each file's path inside the folder, its size and time, and the `instruction_file` row it is linked to. It also records whether you ignored the file or it went missing on the last complete scan. The PDF itself stays in the mounted folder, which Brick Work only reads and does not include in the backup. The database keeps only the link, and the file's preview lies in the data folder.

Schema 4.17 adds the table `saved_view` for saved searches and filters on the collection lists. It stores the view's name, query, filter JSON object, sort column and direction, and timestamps including `archived_at`. Filters keep storage, place, lot, flag and tag by id so renames keep working, a deleted target makes the view empty instead of widening it, and no count is stored.

Schema 4.18 adds `copy.kept_copies`, which records that you keep all copies of a duplicate set, one with two or more live copies. It holds the number of live copies at the time you chose, on every one of them. The choice ends by itself when you add or remove a copy. The API v2 and the MCP tools can list duplicate sets and store this choice. There is no screen for it yet.
