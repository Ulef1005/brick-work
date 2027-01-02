---
audience: user
verified: 0.9
---

# Browse your sets

Do this when you want to see which sets are complete, where they sit, and what is still missing from each copy.

Open **Collection → Sets**. The heading answers the first question, for example *3 of 7 sets incomplete*. Under it, the line shows how many copies and how many missing parts are in view, and the basis of the prices.

## Read a set tile

Each set is a tile with its picture, its number, the used average price and its name. Under the name there is **one bar for each copy**, drawn to scale:

- violet is what you found;
- hatched is what is missing;
- dashed is what is still to check;
- dotted is what is lent to another set.

The text under a bar gives the numbers, for example *#1 365/375 · 10 missing* or *1,426/1,426 · complete*. A set with two copies shows two bars, *#1* and *#2*. A copy you never checked has a dashed bar, the **Not checked** mark and a count such as *0/1,123*. A sealed copy shows the **Sealed** tag and no bar. A copy a Rebrickable pull checked has a line under its bar, **Checked on Rebrickable**. Its Lost Parts are the missing parts, and a copy with none is complete. If you check the copy or mark a part yourself, the line goes. See [Lost Parts from Rebrickable](sync-collection.md#lost-parts-from-rebrickable). On a narrow screen a long line is cut at the edge of the tile; open the set to read it in full.

*Since 1.4.0.*

A lent part is counted as lent, not as to check, and a copy with a lent part reads incomplete until it comes back.

## Find the sets in a storage

Sets sit under the label of the storage they are in. The label shows the storage code, its name and how many sets it holds. A set whose copies are in two storages sits under the first storage that is set.

On a desktop, the **Storage index** on the left lists every storage that holds a copy, with the number of copies in it. Choose one to show only its sets. **Every storage** shows all of them, and **No storage** shows the copies without a place. On a phone the index is the **Storage** row above the sets.

When no copy has a storage, the label and the index do not appear and the sets sit in one grid.

## Filter, search and sort

- The tabs **All**, **Incomplete**, **Not checked**, **Complete** and **Sealed** filter by status. Each shows how many sets it holds.
- Search by set number or name. Choose **Sort** to order by number, name, year, missing parts, used price or date added. On a phone, search and **Sort** are at the top of the Filter sheet.
- **Filter** opens a sheet with the other filters, the grouping (storage by default) and **Select mode**. See [Edit many at once](edit-many-at-once.md) and [Give many things a place](storage.md#give-many-things-a-place) for what Select mode does.
- Under **Missing parts**, choose **More than 10**, **More than 50** or type a number of your own. It counts the missing parts of one copy, not figures. **All sets** turns it off.
- When a set has several copies, one copy must meet all the copy filters together, such as storage and status. So the page and **Export these** show the same sets.

## Save the filters as a view

Press **Save as a view** in the row of chips to keep the filters, the search and the sort under a name. The views sit in a row above the list; see [Save a view of your sets](save-a-view-of-sets.md).

## Find a part by its element number

*Since 1.4.0.*

The parts list of an instruction booklet has a number of 5 to 7 digits under each part. It is the element number: one part in one colour. Type it into **Jump to a set, copy, figure or part** (⌘K).

The result is the part in that colour, with **element** and the number in its first line. If you own it or want it, you see how many. If not, it reads **not in your collection**, and **Open part** shows its page. A set with the same number comes first. A number the catalogue does not know gives **No matches.**

## Drawers and Ledger

**Drawers** shows the sets as tiles under their labels. **Ledger** shows the same sets as one row each. Your choice stays while the tab is open. The other lists under **Collection** (Minifigures, Parts, Instructions, Boxes) have the same switch: **Drawers** for tiles, **Ledger** for rows.

## A copy's switches

On the page of a set copy, three switches sit under the copy tabs: **Set is checked**, **Box present** and **Instructions present**. Each one saves as soon as you tap it. A copy stays Incomplete while parts are missing; it is Complete when **Set is checked** is on and nothing is missing or damaged, minifigures included. On a computer the page has two columns. On the left are the copy, its switches, its status with **Check parts**, and **Consists of**. On the right are the 3D model, **In the 3D model**, **Other models of this set** and the other boxes. On a phone each switch sits above its name, three across.

## Build state

*Since 1.4.0.*

The build state says where a copy stands: **Built**, **In progress** or **Disassembled**. In the list, a copy in progress has the tag **Build in progress**. A sealed copy shows **Sealed** and has no build state. Open the box first: change completeness.

To set it for one copy, choose **Build state** on the copy's page. Choose **Not set**, **Built**, **In progress** or **Disassembled**, then **Save**. **Undo** puts the earlier state back. When a set has several copies, the copy buttons show the state of each one. A copy that is parted out shows its state and cannot be changed here yet.

To set it for several sets:

1. Turn on **Select mode** and tick the sets.
2. Choose **Edit** in the bar.
3. Switch on **Build state**, choose the value, and choose **Save changes**. A sealed copy stops the whole edit, and the sheet says why. One **Undo** puts every copy back.

To find sets by their state, open **Filter** and choose under **Build state**: **Backlog**, **Built**, **In progress**, **Disassembled**, **Parted out** or **Not set**. **Backlog** means sealed or disassembled, so not built.

## Folding the boxes

On the page of a set copy you own, the boxes fold from their header. They are the status, **Info**, **Part list**, **Links**, **Prices**, and **Value**. They are also **Sell this copy**, **In the 3D model**, **Consists of**, and **Other models of this set**. The status, **In the 3D model** and **Consists of** start open; the others start shut. A folded box keeps its title, and several show a key figure in the header. Examples are the asking price on **Sell this copy**, **step 30 of 43** on **In the 3D model**, and **631 parts · 4 missing** on **Consists of**. The browser remembers for each box whether you left it open, and uses that for every set copy on this device.

## Trivia about a set

*Since 1.5.0.*

Under **Trivia** at the end of a set's page stand up to four facts worked out from the catalogue. They are about minifigures, parts or part colours found in no other set, and about parts that were new in the set's year. One says that it is the largest set of its theme in its year. The comparison covers only the sets in your catalogue, which is why each line says **According to the catalogue**.

A set without such facts has no Trivia unless you add your own, and custom sets and wishes have none. An existing install shows them after the next catalogue load or **Rebuild**.

### Add your own researched facts

You can give Brick Work a file with facts that you researched. Write one fact on each line, as a JSON object:

```json
{"set": "1234-1", "text": "The made-up harbour bell of this set really rings.", "source": "https://example.org/bell", "date": "2026-11-30", "confidence": "high"}
```

Write the set number with its version, as in `1234-1`. You may leave out `confidence`. The [CLI reference](../reference/cli.md#trivia) lists the limits of each key.

A file must be inside the container, so put it in your `data` folder. Then take it in:

```sh
docker compose exec brickwork brickwork trivia import /app/data/facts.jsonl
```

To change your facts, edit your file and put it in the place of the old one. To remove them, use the last command.

```sh
docker compose exec brickwork brickwork trivia replace /app/data/facts.jsonl
docker compose exec brickwork brickwork trivia remove
```

The answer of the command names the set numbers that Brick Work does not know, and those that fit several sets. A fact whose number fits several sets is shown on none of them, so use the set's own number (the one on its page).

The set's page shows at most three of your facts, after those of the catalogue. Each one has a link to its source. Brick Work never opens the address itself. Your browser sends no referrer when you follow the link. Reload the page to see a change. You don't need to restart.

## Pictures of a set

When the set page has two or more pictures, a row of small previews sits under the large picture. The pictures are the 3D model, if the set has one that shows in the page, and the set picture, if it has one. The photos of the copy you are looking at come after them. The row holds one preview for each of them, the 3D model first. Choose a preview to show it large; the page does not reload. The chosen preview has a thick frame and a bar under it. A photo shows whole, with its caption, or *Photo 2 of 3* when it has none. Tap the large picture to open the full view.

The row is one stop for the Tab key. Use the left and right arrow keys to choose the next or previous picture; Home and End go to the first and the last. When there are more previews than fit, the row scrolls sideways, and on a computer an arrow button at each end moves it. A photo that cannot be loaded says so in its place, and its preview stays. Only the photos of the copy you chose are shown. A set with a ready 3D model that shows in the page gets the row too, with 3D first; it opens on the model. Choosing the set picture or a photo stops the model, and choosing 3D shows it again without loading the file a second time. A model too large to show in the page, which has **View in 3D** instead, gets the row when it has two or more pictures. Its **View in 3D** link stays whichever picture is chosen.

A set with no photo of your own and no catalogue picture can show a picture rendered from its 3D model. You see it in the lists, and on its page when the model cannot be loaded. Brick Work makes it when you open the set's page and the model is shown, not on a read-only instance. Point at the picture to see the model's credit.

## Custom sets

Every custom set carries the tag **MOC** in **Sets**, **Wishlist**, **Matchmaker**, **Part Runner**, **Build Scout**, and on its own page. Your own design carries it too.

The set's page shows:

- the number, the year when known, and the tag;
- **Designed by …**, the licence, and the link **Page of the design**, which opens in a new tab (only for an `http` or `https` address);
- the parts, the photo of the set beside the photos of your copy, and the PDF.

The box **Part list** names the file and its date. Below the parts, the page says how many lines are not matched and do not count, with a link to **Unresolved items**. Without a parts list, it says **This custom set has no parts list yet.**

The box **Part list** also has **Import a new version**, and it says when a copy still has an older parts list. A set without a list has the button **Import a parts list** instead. See [Import a new version of its parts list](add-a-custom-set.md#import-a-new-version-of-its-parts-list).

To add a custom set or match its open lines, see [Add a custom set](add-a-custom-set.md).

## 3D model

*Since 1.3.0.*

A set can have a 3D model from the LDraw Official Model Repository. The model takes the place of the set picture and turns by itself. Drag sideways to turn it; it stops while you touch it. The set picture, if there is one, shows while the model loads. If the model cannot load, the picture stays and the 3D preview goes. A set that is only on your wishlist shows its 3D model, `Can I build it?` against your loose stock and the link to the full 3D view, like a set you own. For a set you neither own nor wish for, see [Look at a set before you buy it](look-at-a-set-before-you-buy-it.md).

The set page shows the credit under the model: the author, the licence, the repository page, the conversion date and LDraw.org for the parts.

A set can also have alternate models, listed under **Other models of this set**; see [Alternate models](#alternate-models).

- With more than one model, a **Model** field lets you choose.
- The **Play build** button runs the model's build step by step in 15 seconds. **Stop** returns to the whole model. A model with only one step has no **Play build** button.
- When the build ends, an end card shows the set's name, the part count of the copy you are looking at and the credit. **Play again** runs the build once more; **Save wide picture** and **Save square picture** download the model and its end card as a PNG.
- A flag names what a model lacks or differs in: **Alternate model**, **Model has missing parts**, **Patterns or stickers missing**.
- While a model is converting, the page says *This 3D model is still being converted.*
- When a conversion was cancelled in Jobs, the page says *Converting this 3D model was cancelled.* and has **Convert again**, which queues it again. A read-only instance has no button.
- When the model waits for the 3D set-up, the set page says what is missing and has **Set up 3D models**. The catalogue has no LDraw part numbers or the LDraw parts library is not on the server yet. While the set-up runs it says so, and if it stops it names the step and has **Try again**. The 3D view says the same where missing parts cannot be shown because the catalogue has no LDraw part numbers. On a read-only instance the hint has no button.
- When a check found no model, the page says *No 3D model of this set yet*. A set that was never checked says nothing. For an official set from 2020 on, the page adds that the LEGO Builder app may have 3D instructions, with a link to LEGO's page about the app. Brick Work does not know which sets the app covers.

When a set has a 3D model, the set page shows it and you can drag to turn it. Choose **Open 3D view** (or **View in 3D** for a large model) to open the full view. The full view lets you orbit, zoom, reset and go full screen where your device allows it (not on iPhone). A picker chooses **Whole model** or one sub-model. That choice stays across the **Model**, **Missing parts** and **Building instructions** tabs.

`Can I build it?` appears on the set page of a set you have no copy of, when the set has a model. It sits below the model, its picture row, buttons and credit. Switch it on to see what your loose stock can build. The model then marks only the pieces you still need. The page gives the share you can build, with a bar and a line that counts the parts you have, the parts missing and their lines. A missing minifigure counts as missing too, so the page then never says that you can build all of it. The missing parts can go to a wanted list (not for an alternate model). The same switch is in the full view, where the **Missing parts** tab lists every line.

Under the model in the full view are zoom, **Top**, **Angled**, **Reset**, **Spin**, **Pan**, **See through** and **Keys**. **Spin** turns the model by itself, **Pan** lets a drag move it, and **See through** makes unmarked pieces faint. On a computer, 1 to 4 choose views, 0 resets, + and − zoom, S spins, P pans, T sees through; **Keys** lists them; phones hide zoom and **Keys**. The **Model** tab has a panel beside the model with **Play build**, the number of pieces, steps and sub-models, and the sub-model picker. The **Missing** switch is there when the copy you are looking at has missing pieces. While **Missing** is on, **Missing shown in** and **Rest of the model** appear below it. The build ends with the same end card as on the set page.

The **Model** tab also has a **Sections** list. It starts with **Whole model**, then one row for each section of the set. Choose a row to show that section alone; the copy and model you chose stay. **Colour by section** tints each section by its state: complete ones in purple, missing ones in black and pale stripes, and damaged ones in pale with dots. Sections that are not on the set's list stay plain pale grey. It starts off. On the set page, the **In the 3D model** block has a **Sections** row when the model has sections. It names the incomplete sections of the copy you look at.

**Apart**, a slider above the Sections list, pulls the model's sections away from each other, from **Together** to **Apart**. It needs a model with sections and the whole model, so it is not there for one section or a sub-model. From half way, each section shows its name, and a name that would cover another is left out.

Tap a part in the full 3D view to see what it is, where it is kept, its price and a link to its page. A printed part is marked.

The **Missing parts** tab highlights every instance of each missing part in colour against a pale model by default. Tap a line in the list to focus its pieces and show its missing count on the model. **Missing shown in** lets you choose the colour the missing pieces are shown in (**Part colour**, **Orange**, **Blue** or **Pink**). **Rest of the model** switches the other pieces between **Pale** and **In colour** (where **Part colour** is named **Pale**). Both choices are kept for each set in this browser; another set starts with **Part colour** and **Pale**. Lines not in the model are listed at the bottom. Damaged parts are listed in their own group, headed **Damaged**. A missing line you have a stand-in for says so, for example **2 of 16 missing, 1 of them a stand-in**. A stand-in you no longer need is listed under **Stand-ins no longer needed**. To add a stand-in, choose **Use a stand-in** on a missing line, then **Take 1** beside a part in loose stock. Choose **Preview** beside a part to see the places it would take in the model before you take it. **Give back 1** under **Stand-ins** returns it to the stock row it came from, with that row's condition and storage. A stand-in taken before this version goes to loose stock as used. When you find the missing parts (**Found 1** or **Found all**) or lower a missing count, the stand-ins above the new gap go back on their own. They go back in the same change, and Undo puts them back. When a copy has both missing and damaged parts, a **Missing**, **Damaged** and **Both** switch shows one group or both, and **Both** is the default. In the model, damaged parts are drawn white with ink dots, so they stand apart from missing parts by shape, not colour alone.

The **Building instructions** tab steps through the model one building step at a time. **Next** and **Back**, the arrow keys and Page Up and Page Down move between steps, and you can type a step number or choose a cell in the strip. The model shows what is built so far pale and the pieces of this step in their colour. The list names the parts of the step and how many you need. With a copy, each line says how many you have. A step with missing pieces is hatched in the strip. A box names the first step you cannot build and says how far you can build. On a set you do not own, with the build switch on, the step where your loose parts first run out is marked. For an alternate model, your loose parts are compared with the parts that model uses, not with the set's part list. **Build until stuck** takes you to the last step you can build with the parts you have. A row of the same name on the set page shows the same sentence. A model whose file has no step markers is cut into layers by height instead. Where the list would show where a part is kept, it does not yet.

The `part` query parameter of the 3D view, `part=<item_id>:<colour_id>` (or `part=<item_id>` for a figure), opens **Building instructions** at the step that needs the part. The view highlights the places of the part and offers **Show all**.

The model opens complete, even when a copy has missing parts. Which pieces are shown as missing is Brick Work's choice: the pieces you have go first.

- **Missing** turns the rest of the model pale by default and shows the missing pieces in their colour. Pieces behind others stay hidden.
- On the set page, **Missing shown in** and **Rest of the model** sit under the model's buttons while **Missing** is on.
- **Rest of the model** has two choices: **Pale** (the default: the pieces you have are pale) and **In colour** (the pieces you have keep their colour). With **In colour**, the missing pieces stay in the colour you chose, and with **Part colour** (named **Pale**) they are shown pale. The choice is kept per set in this browser with the colour. On the **Missing parts** tab both choices are there and there is no **Missing** switch.
- With **In colour**, each missing piece you can see has a dark line and a white line around it. Pieces hidden behind others get no line.
- **Play build** and the saved picture follow **Missing**. With **Missing** off, they show the whole model; with **Missing** on or a line shown, missing pieces stay pale.
- **Show in the model** on a missing line shows only that line's missing pieces, through whatever stands in front. Tap it again to go back.
- A line whose part is not in the model has no such link.

Anyone can contribute a model:

- [The posting rules on the LDraw forum](https://forums.ldraw.org/thread-29719.html)
- [A tool that makes a model file fit the rules](https://library.ldraw.org/omr/make-compliant)

To get the parts list of a model you built yourself, see [Your own model file](import-a-file.md#your-own-model-file).

## Share a picture of what is missing

*Since 1.3.0.*

**Share picture** makes an image of a set and what is missing, to send or save. It shows in two places:

- On the page of a set copy with missing parts, and in its full 3D view.
- On the page of a set you have no copy of, while `Can I build it?` is on. The picture then says how much of the set you can build from your loose parts. It counts the same stock as the page, with the parts in lots and storages. For an alternate model it answers for that model, with the same words as the page and that model's credit.

The window says *The picture shows the set and what is missing. No copy name, storage place, price or note is on it.* Choose **Share square** or **Share portrait**. Where the device cannot share files, the buttons read **Save square** and **Save portrait** and download the image.

## Alternate models

*Since 1.3.0.*

Some sets can be built into other models from the same parts. By itself, Brick Work lists official models from the LDraw Official Model Repository and fan builds from Back of the Box Builds. You can also [add a model from a file](#add-a-model-from-a-file). See [Load a build from Back of the Box Builds](load-a-build-from-back-of-the-box-builds.md) to load a fan build in 3D. The set page lists them under **Other models of this set**, after the 3D model or the copy's buttons. The list holds alternate models only, never the model you are looking at. On the page of a copy the list is folded, and its header says how many there are, such as **2 models**. When both are present, the header shows **2 models · 5 builds**, and leaves out any count that is zero. The first two models show, and a line such as **+ 1 more model** opens the rest. A set without alternate models or builds has no list.

Each entry names the model, gives its credit and gives the result for the copy you are looking at, such as **Every part is there** or **2 parts missing**. A copy's missing pieces are taken first from the pieces the model does not use, so an alternate model can be complete when the copy is not. **No missing parts found** means the copy is not checked to the end or the model file lacks parts. **Not certain** means some pieces could not be matched to the set's part list. A note under the entry says why. On a set you do not own, an entry has no result.

Choose an entry to open that model in the full 3D view, with the same copy. **Missing parts** shows the copy's missing pieces in that model, and **Building instructions** steps through that model's build. On the set page, the **Model** field lets you choose an alternate model too.

`Can I build it?` checks an alternate model by its own parts, as **Building instructions** does. Some pieces of the model may not match the set's part list, so Brick Work cannot check them. They count as not there: the page then says `I can build at least 99 % of this from my loose parts`, never that you can build all of it. The line under the bar counts them, for example `315 of 318 parts · 3 not matched`, and the bar ends in a dashed piece for them. The list **Not matched** names each one with its picture, colour, number and quantity, so you can look for them yourself. A part without a name in the catalogue shows its LDraw number. The **Missing parts** tab of the full view has the same list, after the parts you still need.

For an alternate model, **Send missing to a wanted list** gives a file with the parts that model is missing. It works for your loose stock and for a copy. Pieces that were not matched are not in the file. An alternate model whose file lacks parts, or with no piece that could be matched, has no `Can I build it?` switch and no share picture.

### Add a model from a file

You can add another model that can be built from a set. Brick Work shows it in 3D with its building steps and compares its parts with your copy. The file stays on your own server.

1. On the set page, choose **Add a model from a file**.
2. Choose **Choose file**. Brick Work takes LDraw files (`.ldr`, `.mpd`) and BrickLink Studio files (`.io`), up to 5 MB.
3. Check the numbers **Pieces**, **Building steps** and **Matched**. **Matched** says how many of the model's pieces Brick Work could match.
4. Check **Name**, and fill in **Builder**, **Licence** and **Link to where you found it** if you like. Builder and Licence are filled in when the file gives them.
5. Choose **Add model**.

A file is refused when it is locked, is not a model file, is larger than 5 MB, has no parts or is already on this set. The sheet says which. When the parts library is not set up yet, the sheet says so first.

The model is listed under **Other models of this set**. It says *The 3D model is being prepared.* until the conversion is done. A file without building steps is noted on its entry. Your model never becomes the set's main 3D view.

To change its name, builder, licence or link, choose **Edit** on its entry, then **Save**. To take it off the set, choose **Edit**, then **Remove model**. Nothing is asked first; the set page then offers **Undo**.

A read-only instance has no buttons to add or edit a model.

Add a MOC or a design that is not a model of a set you own as [a custom set](add-a-custom-set.md).
