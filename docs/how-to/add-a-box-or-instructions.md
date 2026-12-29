---
audience: user
verified: 1.0
---

# Add a box or instructions

*Since 1.1.0.*

Use this when you own the original box or the instruction booklet of a set and want them in your collection as items of their own. The catalogue holds sets, minifigures and parts but no boxes or instructions, so Brick Work offers them through their set.

## Find the box

1. Open **Manage → Add** and under **What** choose **Box** or **Instruction**.
2. Type the number or the name of the set, for example `6382-1` or `fire station`. The results are the matching sets, shown as boxes or instructions, each with the set's picture.
3. Select the ones you own and press **Review**.

A BrickLink box or instruction has the number of its set, which is why the search runs over the sets. A box you added before shows as the item itself and says how many you own.

## Add it

1. The review lists each box or instruction with its set's name. Choose the **Where**, the **Condition** and the quantity.
2. Press **Add**. The first time, Brick Work creates the item, named as the set. It links the item to BrickLink as `O` (box) or `I` (instructions) with the set's number. Your copy is added as loose stock.
3. The panel under **Importing** has an **Open** link to the item's page.

**With a BrickLink key**, Brick Work asks BrickLink once for each box or instruction you pick that is not in your collection yet, at the review. If BrickLink knows it, the item takes BrickLink's name. If BrickLink does not list a box or instruction for that set number, the review says so and the item's link is left to check; you can still add it. Without a key, or when BrickLink does not answer, nothing is checked and the item is named as the set. One lookup is one call of the shared daily BrickLink budget, and one review looks up at most 20 picks; the rest are not checked.

For instructions, Brick Work looks in the BrickLink item list first, once that list is loaded. A booklet the list names takes its name from there, and BrickLink is not asked.

## Paste several numbers

1. Open **Manage → Add**, choose **Paste**, and choose **Box** or **Instruction** under **What**. For booklets, **Add instruction booklets** on the Matchmaker page opens Add this way, with **Loose** chosen.
2. Enter one number per line. For more than one, add `x2` or a comma and a quantity from 1 to 99: `4819-1 x2` or `4819-1, 2`.
3. Press **Review**, check the lines and press **Add**.

A short number such as `4819` finds the booklet when only one fits. When several fit, the line stands under **Unresolved** with the full numbers. Paste the full number you mean.

A line with two numbers, such as `6081-1, 6082-1`, also stands under **Unresolved**. Put each number on its own line.

A number that neither a set nor the BrickLink item list has is offered as an unidentified item, as for any other type.

## Undo an add

**Undo** takes your copy back. The item it created stays, with none owned, and the next add of the same box uses it.

## Find the instructions for a set

**Tools & Admin → Instruction files → Find instructions** lists the sets in your collection that have no PDF. Each row has the set's number, name, theme and year, and three actions:

- **Official instructions** opens the set's instructions page on lego.com for the region you chose.
- **Rebrickable** opens the set's page on Rebrickable.
- **Upload a PDF** opens the upload form on **Instruction files** with the set's number filled in.

Brick Work downloads nothing itself. The links open in a new tab. Download the PDF there, then upload it here.

1. Open **Tools & Admin → Instruction files → Find instructions**.
2. Choose the **Region for official instructions**. It starts from your retail country in Settings.
3. To look up a set that is not in the list, type its number, for example `6081-1`, and press Enter. The page shows the same two links for that number.
4. Open a link, download the PDF, and choose **Upload a PDF**. Select the file and attach it.

A promotional set with a number such as `COMCON034-1` has no official instructions page, so it shows the Rebrickable link only.

The Instructions & Box tab of a set also links to **Find instructions** and **Upload a PDF** for that set.

## Read PDFs from a folder

*Since 1.4.0.*

If you already keep your instruction PDFs in a folder, for example on a NAS, Brick Work can read them there. You upload nothing, and no PDF is copied. Brick Work only reads the folder. It never changes, moves or deletes a file.

### Connect the folder

1. With Docker, add the folder to `compose.yaml` under `volumes`, read-only:

   ```yaml
       volumes:
         - ./data:/app/data/
         - /path/to/your/instructions:/app/instructions:ro
   ```

2. Make sure the user of the container (uid 1000, unless you changed it) may read the folder and its files.
3. Run `docker compose up -d`.

On Unraid, [add the folder to the container](install-unraid.md#your-own-instruction-pdfs). Without Docker, set [`BW_INSTRUCTION_FOLDER`](../reference/settings.md) to the folder.

### Scan it

1. Open **Tools & Admin → Instruction files** and press **Scan the folder**. Subfolders are read too. Brick Work needs the [catalogue](settings-and-maintenance.md) for this.
2. A PDF whose name points to one set that you own, or that is on your wishlist, is linked to that set at once.
3. Every other PDF stands under **To assign** with the reason. Press **Assign to** with the suggested number, choose another set, or press **Ignore**.
4. **Assign all suggested** links every PDF that has one clear suggestion, up to 500 at a time and fewer from a slow folder. Tap again for the rest.

After you assign or ignore a file, **Undo** takes it back. Brick Work does not watch the folder: scan again after you add files.

### Name the files so they are found

- The set number with its version is the surest: `6085-1.pdf` or `6085-1 Black Monarch's Castle.pdf`.
- The number alone, such as `6085.pdf`, is enough when the catalogue has one version of the set. If it has several, you choose.
- If the file name holds no number, the name of the folder it lies in counts: `6085-1/booklet 1.pdf`.
- A number from 1930 to 2039 may be a year, so Brick Work asks you.
- The seven-digit number LEGO prints on a booklet, such as `6249764.pdf`, does not name a set. Assign such a file by hand.

### On the set's page

A linked PDF stands with the other booklets of the set and says **From your folder**. It can be larger than 20 MB, but then it has no preview. **Remove from this set** takes it off the set and leaves the file in your folder. A later scan does not link it again.

If you move a file inside the folder, the next scan finds it again. If a file is gone, the set says so, and the PDF opens again when the file is back.

One scan reads up to 50,000 PDFs. Links in the folder (symbolic links) are not followed. A custom set keeps its own PDF and takes none from the folder.

## Preview several booklets

The Instructions & Box tab shows page one when a set has several PDFs. One PDF keeps its compact row.
Each card shows the booklet title, size and Open action. Rename changes the title; Archive hides the file under Show archived.
Open Show archived to see archived booklets. Restore puts one back among the cards; Undo reverses it. Restore appears only when changes are switched on.
A progress tile means the preview job is waiting or running. No image means the preview failed; the PDF still opens.
Previews accept PDFs up to 20 MB and stop after 10 seconds. Pending tiles update automatically for one minute. Reload later if a job is still waiting.
