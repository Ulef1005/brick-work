---
audience: user
verified: 1.0
---

# Settings and maintenance

*Since 0.6.0.*

Do this to change how Brick Work behaves (the retail country, where pictures come from, how old a price may be). Also do it to look after the catalogue and your keys, and to keep the collection healthy. Everything is under **Manage → Tools & Admin**.

## Tools & Admin

The page is for things you do. Choices you make once are under **Settings**. From the top:

- **Get started.** A card with how many set-up steps are done. It is there only while set-up is open. Skipping the optional keys counts as done. When set-up is over the card is gone and the steps stay under **About → Set-up steps**.
- **Refresh.** Four cells: prices, pictures, 3D models and fan builds. The first says how many prices are out of date and has **Refresh prices**, which opens **Bulk refresh prices**. It is the one main button on the page, and only while something is out of date. The second says how many pictures are missing and has **Refresh pictures**, which opens the picture refresh dialog. There you choose **Missing pictures only** or **Replace all** and the kinds of item to include, and you see how many items that is before you confirm. There is no Undo for a refresh, and existing files are kept. When there is nothing to do, the cells say **Prices are up to date** and **No pictures missing**. Items whose last picture try found no picture at any source are left out of **Missing pictures only**. The Pictures cell says how many, in a line that reads "N items left out: no picture at the source." That line is there only while the count is above 0. To try them again, choose **Replace all**, which asks every held item again; existing files are kept as before. Without a BrickLink key the first cell says **Prices need a BrickLink key** and offers **Add a key**. On an install where changes are switched off, the Prices and Pictures buttons are disabled and say so. The third cell, **3D models**, shows how many sets have no 3D model. It has **Find and download 3D models** (or **Set up 3D models** when something is missing). See [3D models](#3d-models). The fourth cell, **Fan builds**, shows how many builds are in the stored list and the date of the last fetch. If there is no list, it says **No list yet**. It has **Fetch the list of builds**. With `BW_OMR_FETCH=0`, a line says that fetching is switched off instead of the button. A read-only install has no such button either. See [Load a build from Back of the Box Builds](load-a-build-from-back-of-the-box-builds.md). Below the cells, **Jobs** shows how many jobs there are.
- **Your collection.** Statistics, Sync (a link to Workbench → Sync), Unresolved items (with how many are to decide), Instruction files (with how many files you have) and **Owners, tags and places**. The number to decide includes the open lines of custom sets.
- **Settings.** One row for each section of the Settings page, **Keys and sources** and **Appearance**. **Appearance** offers **Automatic** (follows the device), **Light** and **Dark**; the choice applies at once to every page and is kept on this device.
- **Maintenance.** Collapsed. **Show 10 tools** lists Catalogue, BrickLink item lists, Mappings and coverage, Backup and database check and [Sign-in and devices](secure-your-sign-in.md). It also lists API tokens, Import from BrickTracker, Migration report, Part Spotter history and Searches without a hit. **Import from BrickTracker** opens the **Import** page with that format chosen.
- **About.** About Brick Work and, once the card is gone, Set-up steps.

## 3D models

*Since 1.3.0.*

**Tools & Admin** has a **3D models** block beside Prices and Pictures. It shows how many sets have no 3D model, as "N sets without a 3D model" in the block.

The count covers the sets in your collection and the sets on your wishlists.

*Since 1.4.0.*

A second line says how many of them are only on your wishlist: "N of them are only on your wishlist." When that is every set in the count, it reads "All of them are only on your wishlist." For a single set it reads "It is only on your wishlist."

A third line says how many of the sets were looked up without finding a model: "N have no 3D model in the repository yet." It appears only when the number is above 0. Sets that were not looked up yet, or whose lookup failed, are not in it.

The button **Find and download 3D models** checks every set in the collection and on your wishlists that has no model and downloads the models it finds. The work runs as one batch on the **Jobs** page, one request at a time. A set answered "no model" within the last 28 days is not looked up again.

When the batch is done, the Jobs page shows how many models were downloaded for how many sets, or "No new models found." (not when a check of the batch was cancelled or failed). If a download fails, the page says how many models could not be downloaded and offers **Try again**.

If no 3D model source is set up, the button queues nothing and says so.

Models are kept on the server under the media folder, and the sets page shows the model when one is ready.

**Set up 3D models.** The 3D models need the LDraw parts library (about 140 MB to download, 550 to 630 MB unpacked). Tying the missing parts of a model to your set needs a catalogue with LDraw part numbers (the Rebrickable files, about 17 MB). When one of them is missing, the **3D models** block says which and shows **Set up 3D models**. The button fetches only what is missing and builds the catalogue. It then brings your collection up to date and queues the downloads and conversions of the models of your sets and of the sets on your wishlists. The **Catalogue** page shows its progress and you can leave it. While it runs the block says so and has no button. If it stops, the block names the step it stopped at and **Try again** is back. The same hint stands on the set page of a set whose model waits for the setup, and in the 3D view where missing parts cannot be tied. On a read-only instance the hint is text only, without the button. With model fetching switched off (`BW_OMR_FETCH=0`) Tools & Admin shows no hint (a read-only instance still shows its text), and the set page and 3D view show text only.

## Settings

**Tools & Admin → Settings** holds the preferences that are yours to choose, in four sections. Each row shows its title and its current value on one line, so most visits need no row opened. Select a row to open it in place and change it. Only one row is open at a time. A link such as `Settings#pictures` opens the row it names, and the four section rows on **Tools & Admin** open the page at their section.

Some rows have their own **Save** button and save at once. They are **Display currency and rates** (the currency, each rate and **Load ECB reference rates**), **Address on printed labels** and the BrickLink switch in **Part list for a new set**. The other rows save together: **Country for retail prices**, **Group parts by**, and **Lost Parts from Rebrickable**. So do the three expert rows: **Where pictures come from**, **Where set details and prices come from** and **When data counts as out of date**. Press **Save settings** in any of them and every change in those rows is saved. The page then opens the row you saved and says **Settings saved** with an **Undo** next to it. Undo puts back exactly what was there before. It is refused with **Item changed · undo the later save first** once you have saved again.

**Money and prices**

- **Display currency and rates.** The row reads like "EUR · 3 rates, ECB 14 Nov": the display currency, how many rates you have and where the newest one came from. Open it to set the currency amounts are shown in, and the exchange rates used to compare amounts in different currencies. A rate is per one euro. **Load ECB reference rates** fetches the European Central Bank's daily rates (no key); a rate you entered by hand is kept. Stored amounts never change currency.
<!-- vale Microsoft.We = NO -->
- **Country for retail prices.** DE, US, UK or CA: which retail price Brickset's figure uses.
<!-- vale Microsoft.We = YES -->

**Sets and parts**

- **Group parts by.** The row says how parts are grouped, and how many categories you moved. Open it for **Grouped categories**, **BrickLink categories** or **No grouping**, how groups collapse, and **Edit grouping**. See [Part lists](part-lists.md).
- **Part list for a new set.** The row says whether BrickLink's list is preferred. Open it for **Prefer BrickLink's part list for new copies**. When it is on, a new copy of a set starts on Rebrickable's list and switches to BrickLink's list as soon as it arrives. A set's own pinned choice still comes first. The switch needs a BrickLink key: without one it is off and says so, with a link to **Keys and sources**. It has its own **Save** button and saves at once, with no Undo; turn it off again the same way.
- **Keys and sync rules are on each site's page.** A row under the heading **Sync** that opens Workbench → Sync. The Lost Parts rule used to be a row in this section; it is now on step 2 of the Rebrickable page. The Brickset account is step 1 of the Brickset page. Both pages show the key and the account; the Brickset key can also be set under **Catalogues & keys**. See [Lost Parts from Rebrickable](sync-collection.md#lost-parts-from-rebrickable). From the command line: `brickwork settings set rebrickable_lost_parts_rule per_part`.

**Labels**

- **Address on printed labels.** The address, or "Uses the request address" when it is empty. See [Storage labels](storage-labels.md).

**Where data comes from** is for experts and starts collapsed. **Show 4 settings** opens it.

- **Pictures you have.** The row says how many of the things you hold have a picture and how many have none. Open it for the counts per kind of item and source and the items that cannot be identified. It also links to the import jobs and to **Refresh pictures** on **Tools & Admin**. When a picture isn't found at the source, adding the item again or finding one of its parts doesn't ask for it again for 30 days; **Replace all** still does.
- **Where pictures come from.** The row lists the sources for parts in order. Open it to see where Brick Work looks for a picture, first to last: for **Parts**, and for **Everything else**. Each list names the three sources in plain words (the Rebrickable catalogue, BrickLink, the Rebrickable API). Use the switch to leave a source out and the arrows to move it, then press **Save settings**. The first source that has a picture wins. The setting applies to jobs queued afterward. See [Pictures, prices and where they come from](pictures-and-prices.md).
- **Where set details and prices come from.** The row says **Default order**, or how many kinds of item differ from it. For the other steps that call a source (set details, prices) and each kind of item, the sources to try, first to last, separated by commas. A blank kind uses the default list.
- **When data counts as out of date.** The row gives the days for prices, set details and pictures. Days before a source's data counts as stale, per source and kind of data. Empty means it never goes stale. A fresh install starts with prices 30 days, set details 365 days and pictures never. **Bulk refresh prices** lists what is stale by these rules.

Settings stays one column, because a row opens below itself.

The BrickLink region and currency and the repair settings of Complete sets are set where they are used (the [command line](../reference/cli.md#settings) and the planning screens).

## Catalogues & keys

**Tools & Admin → Settings → Keys and sources** opens **Catalogues & keys**. It shows each source with its daily budget, its last success and its last error, and a switch to turn a source off. A card per key lets you enter a key: it is write-only, tested once and stored encrypted, and it is never shown again. **Replace** and **Remove** are there afterward, and **Undo** right after a removal.

### Getting keys

Keys are optional, and each service's own terms apply. Brickognize needs no key.

- **BrickLink** gives API access to registered sellers. Each access token is tied to one registered static IP address, so register the address your server calls from.
- **Rebrickable** asks for about one request per second. Brick Work's own daily cap for it is `BW_REBRICKABLE_DAILY_BUDGET`.
- **Brickset** keys allow 100 calls a day, and every call counts. If Brickset raises the limit for you, set `BW_BRICKSET_DAILY_BUDGET` to it.

The **Catalogue** card says what the catalogue file beside your collection holds, when it was built and last reconciled, and whether the optional BrickLink item lists are loaded. The pages below do the rest from the browser.

## Catalogue

**First run.** An empty install shows **Nothing here yet** on **Sets**. **Download the catalogue** there needs no key and no login. As a background job with a progress bar, it fetches Rebrickable's twelve files (about 17 MB) and builds the catalogue. It also fetches the two files with LDraw numbers, when Rebrickable has them. It also creates your collection file if it is missing and switches the catalogue on. It takes about a minute: 51 s on a Raspberry Pi 5, most of it building the catalogue. Rebrickable asks for at most one download a day, so if today's files are on disk already the button reads **Build from today's files** and fetches nothing. When it is done, **Add a set** opens: add a set by its number and open **Set Inspector**. Keys are optional; they bring prices and part lists for sets newer than the catalogue. A catalogue file that is beside the collection but not switched on yet shows **Activate the catalogue**.

The first run is one flow of four steps:

1. **Load the catalogue**
2. **Set up your keys** (optional)
3. **Bring your collection in** (see [Bring your collection in from another app](migrate.md))
4. **See how the inventory works**: five short cards on sets and copies, completeness, loose stock and lots, the workflows at the table and an assistant. Each card links to its screen.

**Got it** at its end marks it read. Each step shows whether it is done, where the flow picks up, or what it waits for: bringing your collection in waits for the catalogue. **Skip for now** sets a step aside, and **Back into the flow** takes it back. Once your collection holds something, the flow lives on **Tools & Admin › Get started**, with how many steps are done, and it resumes at the first open step. When set-up is over, it is under **About › Set-up steps**. A step counts as done only when it happened. That means a catalogue is switched on, a key is stored, the collection holds a copy or loose stock, or the guide was read. Skipped steps are remembered in `onboarding.json` beside the collection file. **What the catalogue is**, under the first step, says what the catalogue holds and how Brick Work ids relate to the BrickLink, Rebrickable and Brickset numbers. It also says what comes later: pictures, prices and newer sets. Once the catalogue is active, the step shows how many items and colours it holds and the date of Rebrickable's files it came from. A download keeps running when you leave the page; coming back shows its progress, and a failed one shows the error and the button to try again. On **Get started**, the keys step has a card per source, as on **Catalogues & keys**. Each card has what the key gives you, a link to the site's page where you make it, the fields and **Test and save**. For a saved key it has **Test key**, **Replace** and **Remove**. A rejected key shows the site's reason on its card. Every key action comes back to the flow. Until a key is stored the step says what is missing without one: prices, and part lists for sets newer than the catalogue.

**Tools & Admin → Maintenance → Catalogue** shows the current catalogue under **Current build**. It shows when it was built, the date of the Rebrickable download it came from and how many items and colours it holds. It also shows how many retired items it keeps (items that left Rebrickable's files keep their ids), and when your collection was last reconciled with it.

- **Re-download** fetches Rebrickable's twelve files again (about 17 MB, no login) and builds the catalogue from them, then reconciles your collection. It also fetches the two files with LDraw part and colour numbers. **Current build** shows an **LDraw ids** line with the number of parts and colours and when it was built, or says that this catalogue has none. Rebrickable asks for at most one download a day. If today's files are on disk already, they are used instead. A download from before LDraw numbers existed gets them with the next day's download.
- **Rebuild** builds the catalogue again from the files already downloaded, with no network. The current file is moved aside as `catalogue.db.damaged-DATE`, never deleted. Sets, minifigures and parts in your collection that Rebrickable no longer lists keep their part list, theme and picture: they are copied from the current file. If that file is missing or damaged, they cannot be kept, and the log says so. A link you saved to an item still opens the same item after a Rebuild; if the item is gone from the catalogue, the page says "Page not found." If the current file is missing or cannot be used, saved links to items that are not in your collection can stop working. A link to a catalogue item you also entered yourself can stop working too. If the rebuild fails, the current file goes back in place. It is disabled until a download is on disk.
- **Download LDraw parts library** fetches the LDraw parts library from library.ldraw.org. It holds a drawing of every LEGO part, for the 3D models of your sets. It is about 140 MB to download and several times that unpacked, and it stays on the server: Brick Work sends it nowhere. It needs no catalogue, no collection and no key. **Current build** has an **LDraw parts library** line with the release and when it was downloaded, or **not downloaded**; the line is there before the first catalogue too. **Re-download** (and the first run) fetches the library as well, as its last step, when a newer release is out. If that step fails, the catalogue is still built and the job is done: its result says **The LDraw parts library was not downloaded** and why. Press **Download LDraw parts library** to try again.

All three run in the background. The page shows a progress bar and the step it is on, and you can leave it: the result is there when you come back. Only one job runs at a time; the buttons come back when it finishes. Building the catalogue, loading the BrickLink item lists and reconciling run in their own process, so you can go on using the pages. This also holds for **Reconcile now**. During the reconcile your collection is being written. A change you make then may answer "Brick Work is busy with something else, such as a sync or a job. Try again in a moment." Then nothing of that change is saved. A change that was already under way when the reconcile began may wait up to five seconds first. During a **Rebuild** the old file is moved aside, so until the new one is ready pages show less, for example no catalogue search.

If a job fails, the page says why in plain words. Folder names are cut to the file name, and an unexpected error says only that the details are in the server log. A job can also be stopped, for example because memory runs out. A build is stopped after six hours. Loading the BrickLink item lists and a reconcile are stopped after two hours each. These limits only stop a job that no longer gets anywhere. The app goes on. The catalogue that was in place before stays or is put back, unless the new one was already finished. If Brick Work itself was stopped in the middle, this happens at the next start. Sometimes the new catalogue is in place but the job did not finish. The page then says so. Press **Reconcile now**. It is safe to repeat.

When a job is done the page lists what changed (items, colours, retired items kept, names refreshed, links upgraded). It also lists the **copies whose part list changed** against the new catalogue, each as "Set 2 · 1 list changed" with a link to that copy. Nothing switches on its own: open the copy to see the change and switch it.

**Reconcile** brings your collection up to date with the catalogue (names, links, kinds, part lists to check). It writes only your collection, so a change you make while it runs may get the busy answer above. If the new catalogue is in place but the collection has not been reconciled yet, the page says **Not reconciled yet**. Brick Work reconciles at the next start by itself, as a job you can see under **Jobs**. This job runs in its own process too, so the pages stay usable. **Reconcile now** does it straight away. It is safe to repeat.

**3D set models.** This works for sets from the **Add** page, Sync and imports. Brick Work looks in the background for an official 3D model and keeps the file on the server. It looks in the list of models from library.ldraw.org, which it reads at most once a day. A set without a model is looked up again after 28 days. If you cancel that check in **Jobs**, the next start does not repeat it; **Find and download 3D models** asks again. Set `BW_OMR_FETCH=0` to switch this off (the released image has it on). This also takes away the button that fetches the list of builds.

This also covers a set you put on a wishlist: it is looked up at once when 3D models are set up.

*Since 1.4.0.*

A set that was on a wishlist before is not looked up by itself. The first lookup comes only from **Find and download 3D models** or **Set up 3D models**. After the answer "no model" it is checked again like a set you own. See [3D models of wished sets](manage-wishlists.md#3d-models-of-wished-sets).

**Converting 3D models.** After a 3D model is downloaded, Brick Work converts it to a 3D file in the background. This needs the LDraw parts library, so until the library is downloaded the model stays pending and **Jobs** shows **Waiting for the LDraw parts library**. When the library or the converter is updated, Brick Work converts every model again in the background when the app starts. A model that failed is tried again only after such an update; one whose download was not found has no file to convert and is not tried again this way. A conversion cancelled in **Jobs** is not queued again when the app starts. To start it again, choose **Convert again** on the set page.

**3D shapes of common parts.** With the LDraw parts library present, Brick Work prepares the 3D shapes of about 600 common parts in the background, so they open at once. Other parts are made when you open them. It starts again after a new library.

## BrickLink item lists

**Tools & Admin → Maintenance → BrickLink item lists** is optional. BrickLink's own catalogue lists confirm BrickLink numbers for sets, offer same-number candidates and correct the kind of zero-part sets. Loading them adds no item by itself. They also help **Orders**. An order e-mail's item names are matched against BrickLink's names. A line naming an item only BrickLink has (an instruction booklet, some sticker and printed parts) becomes an item of Brick Work's own when the order is read (#154). See [Receive a parts order](receive-an-order.md). Put BrickLink's catalogue XML files (all eight item types) in a folder under `bricklink-lists/` beside your collection, choose the folder and press **Load lists**.

The page keeps the last load: how many items were listed and how many links were upgraded. It also shows how many **candidates to check** there are (open **Unresolved items** to decide them) and how many kinds were corrected. A candidate is never confirmed on its own.

## Mappings and coverage

**Tools & Admin → Maintenance → Mappings and coverage** shows where BrickLink numbers come from. Your own links come first, then the BrickLink lists, then the local mapping files in `mappings/` beside your collection. Then come the files that ship with the app and the rules. It lists the shipped and local files with their rows and version, and the two Rebrickable files that give LDraw numbers with their rows and build date.

Two figures say how well that covers your collection: how many of your items have a BrickLink number, and how many part and colour pairs have a known picture. Each is a count and a bar. The items figure appears after the first reconcile.

For the commands that do the same work on the server, see [Commands](../reference/cli.md#catalogue).

## Migration report

After a move from 3.3, **Tools & Admin → Maintenance → Migration report** reads the report the migration wrote:

- The summary.
- Whether the proof passed (each part of the proof with what it checked).
- The identity matches you decided by hand.
- Every report file with its row count and a **Download** link.

It shows whether the report's digest matches the one recorded in your collection. The report is read from `migration-report/` beside your collection, or from the folder in `BW_MIGRATION_REPORT` ([Settings reference](../reference/settings.md)). With no report there, the page says so.

## Values

**Tools & Admin → Owners, tags and places** (the **Values** page) edits the lists the forms offer: owners, statuses, tags, storage locations and purchase places. Rename a value in place; **Archive** hides it from the forms and keeps what refers to it. A value Brick Work uses itself (such as the status that marks a set as checked) is listed but cannot be renamed or archived. A storage location can only be archived when it holds nothing; its own page, **Open location · moves and Undo**, moves things out and undoes the archive.

## Statistics

**Tools & Admin → Statistics** counts your live copies four ways: by completeness, by theme, by storage and by purchase place. The headline says how many copies are incomplete ("9 of 25 copies are incomplete"). Each chart's title states its point ("Only 5 copies are complete" or "Harbour is the biggest theme, 3 copies"). When rows tie for the lead the title says so ("Icons and Police lead, 2 copies each" or "3 places share the lead, 5 copies each"). Every bar is one line, label, bar and value, and all four charts share one scale, copies starting at zero, so bars compare across charts. Completeness is in status order (Complete, Incomplete, Not checked, Sealed); the others run from most to fewest copies. After six rows the rest folds into one outlined row, for example **14 more themes**, with their summed copies. Below the charts, a card compares what you paid with LEGO's retail price. Under it, **Paid vs value** compares what you paid with what the copies are worth now. It starts with a title that states the point ("Worth €4,312.00 against €3,177.32 paid"). Next are the totals, the gain and the number of copies without a price paid. Then come two bar lists, **By theme** and **By purchase year**. Each shows the paid amount as an outline bar and the worth as a solid bar on one scale from zero. The gain is written at the end of the row. With fewer than three copies that have both a price paid and a worth it says **Charts need more data**. With no price paid on any copy it shows the worth alone. With no sold prices it offers **Update prices**. Amounts are in your display currency, and a note gives the date of the rates when something was converted. **Insurance report** opens the page described in [Make an insurance report](insurance-report.md).

## Jobs and Bulk refresh prices

**Jobs** lists the newest jobs with their steps. A failed step has **Retry**; a job that was running when the app stopped has **Resume**. While a job or bulk action is queued, running or waiting, the page keeps itself current every few seconds. States, step counts, progress bars and new jobs appear without a reload, and your search and filters stay. When nothing changes for a while (a job waiting for a daily budget, an interrupted job) it looks less often, up to once a minute. Once everything has settled it still looks once a minute for jobs started elsewhere. It does not look while the tab is in the background. **Refresh prices** in the **Refresh** block of **Tools & Admin** opens **Bulk refresh prices**. It queues a price job for every held or wanted item whose price is stale, and needs the BrickLink key.

A bulk action (**Bulk refresh prices**, **Refresh pictures**, fetching missing booklets) is one row under **Bulk actions** at the top of **Jobs**. The row shows how many of its items are done, failed, cancelled and still to go, and a progress bar. When it waits for a source's daily budget, it shows until when. **… failed · why** lists the items that failed with the reason (the first 50). **Cancel** stops the items not started yet; the one running finishes, and a cancelled item is not retried. While a bulk action runs, your own work goes first. An Add's import, its part list and a single **Update price** run before the next item of the batch. So a new set gets its picture and price in seconds, not after the whole refresh. The daily budgets of each source hold for the batch's items as for any job. A step that only lacks a key (no BrickLink key for a price, no Brickset key for set data) is not a failure. It shows **Waiting for a key · runs once it is stored**. Storing the key, or starting Brick Work with the key in its environment, runs it. A key the site refuses fails the step, with the site's reason.

**Times of day** on every page use the time zone of the device you read them on. Without JavaScript they show UTC, and say so. A date without a year is from this year. Daily budgets reset at 00:00 UTC.

## Instruction files

A PDF is attached to a **set**; a booklet shows the files of the set with its number. **Upload a PDF** takes a set number (or a booklet's number, which names the same set) and a label. **Find instructions** lists the sets that have no PDF. Each row links to the set's official instructions page and to its Rebrickable page. Download the PDF there, then attach it with **Upload a PDF**. See [Find the instructions for a set](add-a-box-or-instructions.md#find-the-instructions-for-a-set).

## Database

**Tools & Admin → Maintenance → Backup and database check** opens the **Database** page. **Run integrity check** checks the collection file and the catalogue file and keeps the result, with its time, on the page. **Export database** downloads a consistent copy of the collection (never your keys). See [Back up and restore](back-up-and-restore.md).

### Export page: Database file and Insurance report

The Export page (`/workbench/sync/export`) opens on a list of what to make. Two kinds sit beside the wishlist. A **Database file** is a copy of the whole database as one SQLite file, for a backup. It keeps your sync settings but never keys, passwords or API tokens; after a restore you re-enter your keys on each site page and make your API tokens again. See [Back up and restore](back-up-and-restore.md).

An **Insurance report** is a list of what you own and what it is worth. Print or save it as a PDF from the report page, or download it as a CSV. **Purchase price where known** is ticked; untick it to leave out what you paid. The PDF leaves it out too. The values are used averages from BrickLink, not what you paid. See [Insurance report](insurance-report.md).

**Missing parts** makes a file of what is still missing across every set or for one set. When **Use loose stock** is on in the Repair settings, loose stock is taken off first. The file then only asks for what you still need to buy, and the tick shows the setting. BrickLink XML is a wanted list you upload on BrickLink, while CSV opens in a spreadsheet.

**Part Runner and order files** makes a file for one saved order or for the sets you pick. For an order, CSV lists its lines and BrickLink XML lists what is still short on it as a wanted list. For a Part Runner list, CSV is the picking list for the chosen sets. There is no PDF yet.

**Brick Work CSV** writes one table in Brick Work’s own columns. Choose loose stock, sets and copies, or minifigures; the file opens in a spreadsheet. Wishes are made from Wishlist instead.

**Collection in another format** writes a Rebrickable CSV or a BrickLink XML for the table you choose. Notes, storage and checks are left out, and rows the format cannot write are listed on Preview. BrickLink opens its XML as a wanted list; Rebrickable and Brick Work read it as your items. Brickset CSV and several kinds in one file are not built yet.

**Complete export** writes one zip with a manifest and one JSON Lines file per table: sets, loose stock and minifigures, storage and places, tags and flags, and wishes. It also lists the names of your own models, without their files. It holds your custom sets with every version of their parts lists, without the photo, the PDF or the 3D model files. It holds your saved views in its Views section when you have at least one; leave Views out when you export for an older version. Untick what you leave out. Catalogue data is fetched again on import, and keys and passwords never leave Brick Work. Orders, prices and history, and settings are not built yet.

To export only part of a table, open Sets, Minifigures or Parts, search or filter the list, and choose **Export these**. The export starts with that table and only the rows the list shows; the first step names the list and its filters, and **Use the whole table** drops them. The link is hidden while a list shows parts or minifigures in sets.

### Re-import a complete export

Open **Sync → Import** and choose **Brick Work complete export (zip)**, the zip made by **Export → Complete export**. **Brick Work CSV** is listed too, though not yet available.

The import runs in five steps:

1. Choose the file.
2. Choose what to bring in by ticking **Places**, **Tags and flags**, **Collection** and **Wishes**.
3. Preview the changes.
4. Run the import.
5. Read the result.

Rows that are not in this Brick Work are added. Rows that differ from Brick Work are kept as they are (nothing is replaced), and rows that are the same are skipped.

Keys are not in the file, so re-enter your keys on each site page afterward. Catalogue data is fetched for the sets and parts the import adds.

The result page has **Undo this import**, which takes back everything the import changed in one step. Undo is refused, and takes back nothing, when something the import wrote has changed since. That is a set, loose-stock pile or wish that was edited, moved or given something new (marks, flags, a part check, a photo, a Take or Give, an order). It is also a storage, place, flag, lot or wishlist that was edited. Undo that later change first, then Undo this import again ([Import a file](import-a-file.md#undo)).

## API tokens

**Tools & Admin → Maintenance → API tokens** creates and revokes the tokens scripts and assistants use. A new token's secret is shown once. After a revoke the banner offers **Undo** for 10 minutes. See [Connect an assistant](connect-an-assistant.md).

## What next

- [Undo a change](undo-a-change.md) for what can be taken back.
- [Pictures, prices and where they come from](pictures-and-prices.md) for the sources behind the settings.
- [Commands](../reference/cli.md) for `brickwork settings`, `brickwork catalogue` and `brickwork check`.
