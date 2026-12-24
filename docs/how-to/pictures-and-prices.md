---
audience: user
verified: 1.0
---

# Pictures, prices and where they come from

*Since 0.6.0.*

Do this to understand why an item has a picture or a price, to change where pictures come from, or to fetch a set Brick Work does not know yet. Pictures and prices are cached copies: nothing in them is your data, and every one can be fetched again.

## What happens when you add something

Each row you confirm in **Manage → Add** gets one background job with six steps. Three of them reach out to other sites:

| Step | What it fetches | Needs a key |
|---|---|---|
| Downloading images | The item's picture, once per colour for a part you hold in several colours. | Only the Rebrickable API source does. |
| Fetching set metadata | Brickset's theme, piece count and years of sale for a set, and the retail price in your retail country. | A Brickset key. |
| Fetching market price | BrickLink's price guide for new and used, in your region and currency. | The four BrickLink values. |

While you review a row on **Add**, a set, minifigure or other item without a picture gets one fetched and stored at once. It comes from the free sources (Rebrickable's file and BrickLink's image), so you see what you are adding. A part waits for its colour. This never spends the Rebrickable API's daily budget. The Add job still tries every source. That picture is kept even if you do not add the item (the page says so), as are the item's catalogue details it belongs to. Nothing of your collection changes before the last step.

When **Add** makes copies of a set, it also queues the parts and minifigures of those copies that have no picture yet. They go in as one bulk action under **Jobs › Bulk actions**. Your own work still goes first. When a copy switches to BrickLink's list by itself once it is fetched, its new parts are queued the same way. If you accept an offered list by hand, **Refresh pictures** fetches what is still missing.

A set or part without a picture shows a plain tile with its number. In a list row the tile is small, so it shows the number on one line and a smaller **No image** under it, both inside the tile. The larger tiles of cards and detail pages say the same with more room.

**Add** is not the only place. These also queue a **Downloading images** step for an item that has no picture yet (for every colour you hold), so the picture is there without pressing **Refresh pictures**:

- placing an order line into loose stock (**Workbench → Orders**, **Allocate**);
- **Part Spotter**;
- the import of another app's file (**Tools & Admin**);
- a **Collection sync** pull from Rebrickable or Brickset;
- **Found** in the Workbench, when you put the part into loose stock.

Nothing is queued for an item that has its pictures, for an unidentified item, or while a picture job for the item is already waiting. If you undo the change, the queued job stays and just fetches the picture.

An item with no number from any provider (an *unidentified* item) cannot be asked for anything. Its steps end **done** with the finding **unidentified**, nothing is called, and the job does not fail. Prices and the BrickLink export also skip an item BrickLink has no number for; add a link or merge it into a catalogue item to resolve it.

## Where pictures come from

Three sources, tried in this order:

- **For parts**, in this order:
    1. The Rebrickable catalogue (a plain image download for the colours the catalogue shows the part in).
    2. BrickLink (a plain image download by the part's BrickLink number and colour).
    3. The Rebrickable API.
- **For everything else:** BrickLink, then the Rebrickable catalogue. The catalogue carries pictures of parts only, so a set or figure is pictured by BrickLink unless you add the Rebrickable API to its order.

The first two need no key and make no API call. Add your keys under **Tools & Admin → Settings → Keys and sources** (the **Catalogues & keys** page). It shows each source with its budget for the day, the last success and the last error. It also has a card per key, where a key is entered write-only, tested once and stored encrypted. The Rebrickable API source needs your Rebrickable key and counts against the day's budget. A part in a colour the catalogue has no picture for falls through to BrickLink and then to the API. If no source can serve it, the step fails with the reason, and **Retry** on the job runs it again once something has changed.

Change the order under **Where pictures come from** in **Manage → Tools & Admin → Settings → Where data comes from**, with one list for parts and one for everything else. The **Pictures you have** row there shows what is covered. **Refresh pictures**, in the **Refresh** block at the top of **Tools & Admin**, queues the missing ones or all of them. The setting applies to jobs queued afterward. **Catalogues & keys** shows the same order on its **Pictures** card. Updating from 3.3 keeps your order: the default becomes the one above, and a changed order keeps its sequence with Rebrickable split into the catalogue and then the API.

### Your own photos

The **Photos** section of the edit sheet shows one row per photo of a set or a loose item. Each row has a small picture, a caption, the date you added it and a **×**.

- **Add.** Press **Add photo** and choose a file. The photo appears as a row with a dashed outline and the note **New · added on Save**. Type an optional caption. Its **×** drops the choice. A photo taken upright on a phone is stored upright.
- **Change a caption.** Type in the caption field of a saved photo.
- **Remove.** Press the **×** of a saved photo. The row dims and the photo goes when you press **Save**. Press the **×** again to keep it. Removing a photo does not delete the file.
- **Save.** The one **Save** at the bottom of the sheet stores your changes to the details, the captions and the removals, and adds the new photo. Nothing in the Photos section saves on its own.
- **A failed photo.** The file can be too big or not a picture. The details, captions and removals are saved anyway. A notice says the photo was not added and your choice stays. Press **Save** again: it saves the details again, with any change you made since, and sends the photo. If the reply is lost, the notice says the details are saved. Check in a new tab whether the photo was added.
- **Undo.** One **Undo** takes back the details, the captions, the removals and the new photo together.

### A part with no known picture

Before you confirm, the Add review warns **No picture known for this colour** on a part row when no source can serve it. That is when the catalogue has no picture for that colour, BrickLink has no number for the part, and no Rebrickable key is set. The part is still added; a key, or a link to a BrickLink number, lets the picture step find one later.

## Prices and budgets

Prices are fetched for every colour a part is held in, new and used, as BrickLink's sold average (or the listings when nothing sold). **Update price** on an item page and **Update** on the Prices screen queue the same step for that item. Each price remembers the BrickLink number and colour it was asked for.

Calls count against a daily budget per source (`BW_BRICKLINK_DAILY_BUDGET`, `BW_REBRICKABLE_DAILY_BUDGET` and `BW_BRICKSET_DAILY_BUDGET` set the limits; Brickset allows 100 calls a day). When a day's budget is used up, or a source asks you to slow down, the job waits and carries on by itself. A price that already arrived is not asked for again.

A collection moved from 3.3 may also hold Brickset's **New** and **Used** values for its sets. Brick Work 3.3 read them from Brickset's website; Brickset's API, which Brick Work uses now, has no such values, so they are never refreshed. The item page lists them under **Price records** marked *legacy · Brickset 3.3, not refreshed*, and an **Estimate** that comes from one says *legacy*. Current market prices are BrickLink's, above, and **Set estimate** on a copy sets your own.

## Value and gain of a copy

Brick Work works out, per copy, what you paid, what it is worth now and the gain, in your display currency (Settings), and in total over the collection.

- **Paid** is the copy's price paid. A copy with no price paid (empty or 0.00) has no paid figure and no gain. It is counted apart ("12 copies without a price paid") and never in the paid total.
- **Entering it.** In the edit sheet, **Price paid** and **Date** sit side by side, and **Date** is a date picker. The currency is a short code in front of the amount. Leave it empty and a new price takes your display currency from **Settings**, shown in the code box as a grey hint. A price that already has a currency keeps it. Type a code only when a price was paid in another one.
- **Estimate.** A set copy also has an **Estimate** field with its own currency code, which defaults to your BrickLink currency. It is your own value for the set. Leave it empty and Brick Work uses the price it works out itself.
- **Worth now** is the value you set on the copy: the **Estimate** of the edit sheet, shown as **Your value**. Otherwise, it is the current **used** or **new** sold average of its set from your prices. It takes new for a new or sealed copy and used for any other. A copy with a part check has its missing parts and figures taken off one by one. It uses the same per-line deductions and used prices as the Sell card below. The Sell card additionally raises its asking price to the value of its parts; Worth now honours your own estimate and applies no floor, so the two can differ. A part check is the status **Set is checked**, or a sealed copy. Any other copy with a missing or damaged part or a missing figure has the incomplete-set discount of Settings taken off instead. The completeness label does not count. The date of the quote and the number of sales stay with it. A quote older than its source's age limit is marked stale but still counts. The average is the one the Prices card shows, also when the latest refresh found no sales and an earlier average remains. Listings, a price with box and a price in a currency you have no rate for are not a sold average. So a copy with none of those has no worth and no gain.
- **Gain** is worth minus paid, with its percentage of the price paid as a whole number. A loss is a negative gain in the data and is written as a loss on screen.
- **Currencies.** A figure recorded in another currency is converted with the rates under Settings and carries the rate and its date. If the rate is missing the figure is left out and the copy is counted ("1 copy needs a rate"), never guessed. Two currencies never share a figure.
- **Totals** (total paid, total worth, gain, by theme and by purchase year) count only the copies that have both a price paid and a worth. That way the gain compares like with like.
- **Insurance report.** One row per copy, every copy, in set-number order. Its columns are set number, name, year, condition, completeness, purchase date, price paid, and current value with its source and date. It also gives the number of your own photos of the copy (never the set's cover). Its CSV is `GET /api/v2/export/insurance.csv`; the figures are `GET /api/v2/valuation` and the assistant tool `get_valuation`. The column set stays a proposal until it is clear what insurers ask for. On screen, a set's page shows a **Value** card for the selected copy, before the Sell card. The card holds Paid, Worth now, then Gain or Loss and where the worth comes from. **Tools & Admin → Statistics** has **Paid vs value**, and its **Insurance report** button opens the report page with Print and Download CSV. See [Make an insurance report](insurance-report.md).

## Sell this copy

The page of a set copy has a **Sell this copy** card for the selected copy. It stands after Info, Part list, Links, Prices and Value, on a computer in the right column. The card folds from its header and starts shut; the header shows the asking price. See [Folding the boxes](browse-your-sets.md#folding-the-boxes). It suggests an asking price and writes the listing text. It changes nothing in your collection.

- **Asking price.** The card starts from the used sold average of the set, or the new average for a new or sealed copy. It takes off the used price of each missing part and each missing figure, line by line. The sum row is the asking price.
- **Missing lines.** **Missing parts** and **Missing figures** open in place. Each line shows its colour, name, part number and price. At 1024 pixels and wider, Missing parts starts open.
- **Price missing.** A missing line with no fresh BrickLink used price is a dashed row marked **price missing**. It stays out of the sum. The line under the table says how many missing lines were priced and names the ones that were not.
- **Damaged parts** are not taken off. Only missing ones are. The status and listing name the damage, including damaged figure components; a copy with damage is marked **Complete, N damaged** when nothing is missing.
- **Lowest price.** The card shows the value of its parts that are present, the same figure as **Value of its parts** in Prices. It needs prices for 90 % of the lines. When the deductions would take the price under it, the value of its parts becomes the asking price and the card says so.
- **No part check yet.** Until you check the copy, the card shows the average as it is, marked not adjusted, with a link to **Check this copy**. A sealed copy needs no check.
- **No sales or missing rate.** The card needs a sold average, and a rate for every other currency in the calculation. Without them it shows no asking price and **Copy listing text** is off. **Preview** still names the known missing parts and figures, without a price, and lets you copy those facts. **Update price** fetches a quote; add missing rates in Settings. A copy without a part check keeps **Not checked** even without a price.
- **Your own estimate** is ignored. The card is the market price, not what you think the copy is worth.

**Preview** opens the listing text: a side panel at 1024 pixels and wider, a sheet on a phone. The text names the set, the condition and how complete it is. It lists the missing parts by category and the figures. It says whether the box and the instructions are there, and ends with the asking price. Edit it as you like; **Reset to generated** brings the first text back. **Copy listing text** copies what is in the box and says **Copied**. If the browser refuses, the text stays selected so you can copy it by hand. A set that has a part check keeps the text in step with the card, because both come from the same figures.

## Fetch from Rebrickable

A number that is in neither the catalogue nor your collection shows **Not in the catalogue** on its Add row. It offers two ways out, side by side: **Fetch from Rebrickable** (greyed with "needs a Rebrickable key" when no key is set) and **Add as unidentified**, plus **Skip**. Nothing is added until you choose one; the row never guesses. An unidentified item is a local item with the name you typed and works on every screen. Link it to a BrickLink number or merge it into a catalogue item later.

Add a set Brick Work does not know yet (newer than your catalogue), and the row offers **Fetch from Rebrickable** when a Rebrickable key is set. It queues one job: the set, its parts and its figures (three calls and one more for each figure the catalogue lacks).

When the job is done the copies you asked for are made, with the condition, completeness and note you chose, from the list it fetched. A wish row makes the wish. The job's progress line says **Fetched · 2 copies added**. **Undo** on the Add page takes them back. If the job fails, nothing is added and the line says **Fetch failed · nothing was added**; **Retry** queues it again and the copies follow when it succeeds.

### Value of its parts

The Prices card keeps **Value of its parts** below Used and New, above Retail. BrickLink calls it the part-out value.
A total needs prices for at least 90 % of the present lines.
A total carries the date of its oldest price.
Cached prices still count after their source age limit and carry **stale** in ink.
Without enough prices, **Fetch part prices** queues the missing prices.
The action is disabled without a BrickLink key and hidden for read-only viewers.
Prices in another currency show no comparison.
A total uses one currency throughout, preferring your configured currency when it has enough prices.
A copy without a part list has no Value of its parts row.
The card updates here when fetching finishes and reports prices found and parts without sales.
A budget wait stops polling and restores the action: **BrickLink budget reached · the worker continues later**.
Finished prices appear even when other jobs fail; the status counts failed or cancelled jobs.
Each request fetches up to 200 items.
If more remain, the status says **N parts remain to fetch** and keeps the action.
Only after all missing items were requested does the status say **N parts have no sales yet**.

## Part detail: Find sets and minifigures containing a part

1. Open **Collection → Parts** and select a part. Choose a colour if the page asks for one.
2. Find **Found in**, below **Used in sets**. The colour chip and “this colour only” identify the colour being searched.
3. Read the count of catalogue sets and minifigures. The list puts your owned set copies and loose figures first, with their labels, storage and an **Owned** marker. Catalogue results follow, newest first. Each row shows the quantity of this part below its identity. A loose figure row totals the pieces across all copies in that stock row.
4. Search by name, number or theme. Under **Filters**, choose **Sets** or **Minifigures**; remove the resulting chip to return to all types. **Sort** offers newest, oldest, number and name. Search and filter changes apply immediately. On phones, each control has its own row.
5. Use the page numbers or **Previous** and **Next** to browse 15 results at a time. Open a result to see its detail page. **Add to wishlist** adds a catalogue result even if it has never been added to your collection; **On wishlist** means it is already wanted.

The headline and result count describe the same filtered list. Both include separate owned copies, and an owned item replaces its catalogue row. For example, two owned copies of one set remain two rows. Required parts inside minifigures and subsets count; spare parts do not.

**Used in sets** continues to describe your collection. **Found in** also shows catalogue membership, so it can help with parts you do not own. On minifigure detail, a component’s **Found in N sets** link opens that part in its colour. A component without indexed set membership has no count link.

If the catalogue list is not loaded, owned holders still appear; follow **Catalogues & keys** to load the catalogue. **Colour not matched yet** means the available catalogue evidence cannot be assigned to this named colour. An empty list can mean there is no membership for the colour, or that the current filters found nothing. A missing picture does not hide the result.

The first page is available without JavaScript. Search, filters, paging and wishlist buttons use JavaScript. If a read fails, the last successful results remain visible: select **Retry**.
