---
audience: user
verified: 1.2
---

# Import a file

*Since 1.2.1.*

Do this to bring a collection or order file into Brick Work from **Workbench → Sync → Import** (`/workbench/sync/import`, linked from the Import card on the Sync hub). Brick Work reads these formats:

- **BrickLink XML**: a wanted list or an inventory. An `<INVENTORY>` file is a wanted list when an item carries `NOTIFY` or `WANTEDLISTID` (Brick Work's own BrickLink wishlist export writes `NOTIFY` on every item). Without those two, a file with `MINQTY` is a wanted list too, unless every item has `QTYFILLED` at or above `MINQTY`: that file is loose stock, as Brick Work's collection export writes it. So a fully filled BrickLink wanted list without `NOTIFY` or `WANTEDLISTID` imports as loose stock. A file with `QTY` alone is loose stock
- **Brick Work complete export (zip)**: the zip from Export · Complete export. Each section you tick comes in, and rows that differ from Brick Work are kept as they are. New in 1.4.0: parts that were lent out when the file was made come in as missing. The import result says so. Your own models are listed with their name, but their files are not in the zip. Add each file again on the set's page. A version older than 1.4.0 refuses a zip that names own models. Custom sets come in with every version of their parts lists, without the photo, the PDF or the 3D model files. A version older than 1.4.0 refuses a zip that holds custom sets. A custom set is found by its number, upper and lower case alike. A new one comes in first, then its copies and wishes. One with the same details and versions is already here. Any other is a difference: it is reported and the set does not change. Its copies and wishes still come in. A number that belongs to a set in the catalog cannot be placed, and the reason is shown. A line with a part or color that Brick Work does not know is kept as not matched and counted. Each copy takes the version it was built from. If the set was already here without that version, the copy cannot be placed: **The parts list this copy was built from is not in this app**. The same happens when another list has its number. An import of the wishes only makes no custom sets, so a wished one must be here already. Saved views come in with the Views section (a file without it still imports, and older versions refuse a zip that holds it). A view with the same name, upper and lower case alike, stays as it was and is listed as not imported with the reason. A storage, place, lot or tag that this collection does not have stays as a filter, so the view is empty rather than wider.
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

**Manage → Add → File** also takes a BrickLink XML, Rebrickable CSV or Brickset CSV file. Press **Choose a file**, check the file's name above the button (a long name is cut in the middle) and press **Review the file**.

## What an import makes

Every row an import creates says **Added via** and its source. The sources are **BrickLink file**, **Rebrickable file**, **Brickset file**, **BrickTracker import** and **Brick Work export**. An order import adds no **Added via**: it makes orders, not copies or loose stock.

A row for something you already have reads **already here** and is skipped. A wanted-list row is already here when the item is wished; any other row when it is owned. A file can list the same item and colour twice, for example a BrickLink wanted list with one part in two conditions. The second row then adds another copy or adds to the wished quantity. When the two rows ask for different conditions, the wish's condition becomes any.

## Your own model file

To add a model to a set, use **Add a model from a file** on the set's page ([how](browse-your-sets.md#add-a-model-from-a-file)). The API call below only reads a file. It reads an LDraw file (`.ldr` or `.mpd`) or an open BrickLink Studio file (`.io`) of at most 5 MB. It returns the parts list: one line per part and colour, matched to the catalogue. It also returns the number of pieces and building steps, and the name, builder and licence the file gives. Nothing is stored: no set is made and no 3D model is kept.

It needs the LDraw parts library on the server (**Set up 3D models** fetches it) and a token with the **write** scope ([Create a token](connect-an-assistant.md#create-a-token)). A read-only instance refuses the call.

```sh
curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: text/plain" \
  --data-binary @castle.ldr "http://127.0.0.1:3333/api/v2/models/parts-list?name=castle.ldr"
```

For a Studio file, send `Content-Type: application/octet-stream` and a `name` ending in `.io`. A locked Studio file is refused: save it again in a current Studio or export it as LDraw. An assistant connected with write tools can use `read_model_parts_list`, which takes LDraw text only. The fields of the answer are under [API v2](../brickwork/api-v2.md).

## Undo

**Undo this import** on the result takes back everything the import changed, in one step. Undo is offered for 30 days after an import.

Undo is refused, and takes back nothing, when something this import wrote has changed since; the page still offers Undo. The change can be a set, loose-stock pile or wish that was edited or moved. It can be something new on one of them since: marks, flags, a part check, a photo, a Take or Give, an order. It can also be a storage, place, flag, lot or wishlist that was edited. The page then says that something changed later and asks you to undo that change first. Undo that later change, then Undo this import again. Undo is also refused while the import is still running, when it is already undone, or when it has nothing to undo.

Undo also takes back the custom sets the import made, with everything else, in one step. It is refused as a whole when one of them was changed since, has another copy or wish, or got a new version.

Undo also takes back the saved views the import added, and is refused as a whole when one of them was changed since.

A Brick Work complete export that was already imported writes nothing more. Choose the file again to bring in other sections.
