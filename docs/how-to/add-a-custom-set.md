---
audience: user
verified: 1.0
---

# Add a custom set

*Since 1.4.0.*

Use this to add a published MOC or your own design that is not in the catalog. You enter its details, optionally add a parts list, and optionally attach a PDF.

If you leave the page before the last step, Brick Work saves nothing. A read-only instance has no row to add a custom set.

## Fill in Details

<!-- vale Microsoft.FirstPerson = NO -->

1. Open **Manage → Add**.
2. Under **Search**, **Paste**, **File**, and **Photo**, choose **Not in the catalogue? Add a custom set**. This opens **Custom set** with three steps: **Details**, **Parts list**, and **Instructions**.
3. Under **Kind**, choose **Published** or **My own design**. **Published** is chosen at first.
4. Type a **Name**. It is required and can be up to 120 characters.
5. Enter a **Number** if needed. For a published MOC, use `MOC-` and the number on Rebrickable, for example `MOC-12345`; this is required for **Published**. For **My own design**, leave it empty to get the next `BW-` number, such as `BW-1`, or type your own.
6. Fill in the optional fields if you want: **Designer**, **Link to its page**, and **Licence or terms**. **Link to its page** takes an `http` or `https` address, and Brick Work never opens it.
7. Optionally choose **Choose photo** to add a photo up to 15 MB.
8. Choose **Next: parts list**.

<!-- vale Microsoft.FirstPerson = YES -->

Brick Work checks your entries when you choose **Next: parts list**. If it refuses a field, the reason appears right below that field, and what you typed stays.

## Add a parts list

1. Choose **Choose file** and pick a parts list up to 5 MB. Brick Work accepts BrickLink XML, Rebrickable CSV, LDraw (`.ldr`, `.mpd`), and BrickLink Studio (`.io`). The page says **Reading the file…** and then **Parts list read.** with the number of lines and parts. Nothing is saved yet.
2. Review the groups the page shows, each with its number of lines and parts.
3. For any line under **Check these**, choose **Confirm** or **Not this part**, or choose **Confirm all N lines** when two or more lines appear. Choosing the pressed button again takes your answer back.
4. Choose **Change** to pick a different file instead.
5. Choose **Next: instructions**.

LDraw and Studio files need the LDraw parts library. Run **Set up 3D models** in **Manage → Tools & Admin** to fetch it.

To continue without a parts list, choose **Skip, add parts later**. The set then has no parts in Brick Work. You can [import a parts list later](#import-a-new-version-of-its-parts-list).

### What the three groups mean

After you choose a file, the page shows up to three groups:

- **Matched**: parts the catalog knows. They become the copy's parts.
- **Check these**: parts not found exactly, where a similar part was found. Each line shows the number in the file and the part that was found. A line without an answer does not stop you; it is kept with the parts that were not matched.
- **Not matched**: parts the catalog does not know. They are kept with the set and do not count in it. Brick Work does not guess.

The lines that are not matched stay open after you save. You find them in **Manage → Tools & Admin → Unresolved items**; see [Match the lines that are still open](#match-the-lines-that-are-still-open).

## Add instructions and save

1. Optionally select **Choose file** to attach a PDF instruction file up to 20 MB. Each set can have one PDF.
2. Check **What is added**. It names the set, its parts list, the lines not matched, and the copy (**1 owned**).
3. Choose **Add custom set**.

Brick Work saves everything in one step and shows **(name) was added.** Choose **Open** to go to the set's page.

The PDF stays on your own server. It is never part of an export, a sync, or the demo, so keep your own copy. Both the photo and the PDF live in the data folder that your backup must include; see [Back up and restore](back-up-and-restore.md). For what an export holds, see [Export and import](#export-and-import).

## Match the lines that are still open

1. Open **Manage → Tools & Admin → Unresolved items**.
2. Find the section **Lines of custom sets**. It lists the open lines by set, with the number, color, name, and quantity from your file.
3. For a line with a similar part, choose **Confirm** or **Not this part**. **Not this part** keeps the line open without a suggestion.
4. To pick the item yourself, choose **Match by hand** on any open line.
5. Choose **Part** or **Minifigure**, type into **Number or name**, and choose the result.
6. For a part, choose a **Colour**.
7. Choose **Match**.

Each answer saves at once and shows **Undo**. A read-only instance shows the lines without buttons.

A match changes your copies of the set:

- It adds the pieces to every copy you have, as not checked.
- A copy marked as checked as a whole loses that mark. The parts you checked keep theirs.
- Copies you add later get the pieces too. A removed copy gets them when you restore it.

One **Undo** takes the match back from all copies. Brick Work refuses it when a copy's parts were changed or checked since.

## Import a new version of its parts list

Use this when the designer changed the model, or when the set was saved without a parts list. A read-only instance does not show the button.

1. Open the set's page.
2. In the box **Part list**, choose **Import a new version**. Without a list, choose **Import a parts list**.
3. Choose **Choose file**. The same formats and the 5 MB limit apply as in [Add a parts list](#add-a-parts-list).
4. Review what would change: **New**, **Different quantity** (with the old and the new quantity), and **No longer in it**.
5. Answer the lines under **Check these** as when adding the set. Each answer updates the comparison.
6. Read **What happens to your copy**.
7. Choose **Replace parts list**. For the first list, choose **Import parts list**.

Nothing changes before you choose that button.

### What happens to your copies

The import applies to every copy you have:

- Unchanged lines keep their check marks.
- New lines and lines with another quantity need a check again.
- Pieces no longer needed go to loose stock, in the storage of the copy. Missing pieces do not.
- A copy marked as checked as a whole keeps the marks on its unchanged lines. These marks replace the whole-copy mark.
- Earlier matches hold for lines with the same number and color.

A removed copy keeps its older parts list. When you restore it, the set's page says so. Import the same file again to bring it up to date. The other copies stay as they are, and a copy checked as a whole keeps that mark.

### When the import is refused

- The file is identical to the current list, and every copy already has that list.
- Parts of a copy are lent, or a copy holds parts lent by a donor. Return them first.
- A copy is marked as sealed, and the new list would change its parts. Change its **Completeness** first.
- The list changed since the comparison. The page compares again.

### Undo the import

The set's page shows **The parts list of (name) was replaced.** with **Undo**. One **Undo** brings back the old list and the parts of every copy. Brick Work refuses it when the moved parts were used since, or a copy was changed.

## Build it from your loose parts

Once at least one line of the latest parts list is matched, the set takes part like a catalogue set. [Find sets to build from your loose stock](find-sets-to-build.md) shows how much of it you can build. [Pull a set out of a lot](pull-a-set-out-of-a-lot.md#custom-sets) collects its parts from a lot. Set detection [names it](find-the-sets-in-a-bulk-lot.md#custom-sets) when its parts are in a lot, and **Found in** on a part's page lists it.

## What it is worth

A custom set has no set price. Without a value of its own (**Your value**), a copy is worth the sum of the prices of the pieces it has:

- Missing pieces, lent pieces and spares are not in the sum. Damaged pieces are.
- A minifigure counts as one piece.
- Prices are the used sold averages, or the new ones for a new or sealed copy.
- An old price still counts and marks the worth as stale.
- A piece without a price is not in the sum.

There is no discount for an incomplete copy, because the missing pieces are not in the sum.

On the set's page, the **Value** box says **Sum of its parts** and, for example, **Prices for 94 % of its parts**. This is the share of pieces that have a price, rounded down, and at least 1. It says 100 only when all pieces have one. Without any priced piece, the box says **No worth yet**.

The **Prices** box says **A custom set has no set price.** and has no price update. The sum uses the parts' own prices. To get them, open a part's page. Part prices already fetched for other sets count too.

The [insurance report](insurance-report.md) and its CSV name the source **Sum of its parts** and give the share in the remarks.

## Export and import

The complete export holds your custom sets with every version of their parts lists. It does not hold the photo, the PDF or the 3D model files. After an import, add them again by hand. See [Import a file](import-a-file.md).

## What is refused

- A **Number** already used by another custom set, a set in the catalog, or a set you have. The reason appears under the field.
- A missing **Number** when **Kind** is **Published**.
- A missing **Name**, or a **Name** longer than 120 characters.
- A **Link to its page** that is not an `http` or `https` address.
- A photo larger than 15 MB, a parts list larger than 5 MB, or a PDF larger than 20 MB.
- A locked Studio file. Save it again in a current Studio or export it as LDraw.

## Undo

Right after saving, **(name) was added.** shows **Undo**. It takes back the set, its copy, parts list, photo, and PDF in one step. After Undo, the `BW-` number is not given again.

To undo later, use the change log as for any other change; see [Undo a change](undo-a-change.md). Undo is refused when the set or its copy was changed since.
