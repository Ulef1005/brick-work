---
audience: user
verified: 1.0
---

# Add a custom set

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

1. Choose **Choose file** and pick a parts list up to 5 MB. Brick Work accepts BrickLink XML, Rebrickable CSV, LDraw (`.ldr`, `.mpd`), and BrickLink Studio (`.io`).
2. Review the groups the page shows, each with its number of lines and parts.
3. For any line under **Check these**, choose **Confirm** or **Not this part**, or choose **Confirm all N lines** when two or more lines appear. Choosing the pressed button again takes your answer back.
4. Choose **Change** to pick a different file instead.
5. Choose **Next: instructions**.

LDraw and Studio files need the LDraw parts library. Run **Set up 3D models** in **Manage → Tools & Admin** to fetch it.

To continue without a parts list, choose **Skip, add parts later**. The set then has no parts in Brick Work.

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

The PDF stays on your own server. It is never part of an export, a sync, or the demo, so keep your own copy. Both the photo and the PDF live in the data folder that your backup must include; see [Back up and restore](back-up-and-restore.md).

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
- Copies you add later get the pieces too. A removed copy that you restore later does not get them.

One **Undo** takes the match back from all copies. Brick Work refuses it when a copy's parts were changed or checked since.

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
