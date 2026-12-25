---
description: "Use Matchmaker to see which incomplete set copies your loose parts, minifigures and booklets can fill, and move them across."
audience: user
verified: 1.0
---

# Find sets your loose stock can finish

*Since 0.5.0.*

Matchmaker (was Matcher) is the Workbench workflow described here.

See which incomplete [copies](../concepts/collection-model.md) your loose stock can fill, and move the parts across. Do this after you have checked some sets and added loose parts, minifigures, booklets or boxes to your stock.

Matchmaker works from the gaps recorded on your copies: missing and damaged parts, missing minifigures, and a missing box or instruction booklet. Loose minifigures with missing parts count as well.

## Move loose stock into a copy

The page opens with a heading that gives the answer, such as **3 copies can be advanced, 0 can become complete**. Copies sit under one tape labelled **Completable first, then coverage**. Each copy has a bar drawn to scale. Violet is what your loose stock covers and hatched is what is still missing. Text like **covers 7 of 12 missing** sits under it.

1. Open **Workbench → Matchmaker**. (The addresses `/workbench/matcher` and `/workbench/match` open the same page.)
2. The heading tells you how many copies can be advanced and how many can become complete. Copies that loose stock can finish come first, then the rest by how much of their gap your stock covers. If nothing matches, the line says "No exact matches in loose stock." with **Add parts** (not on a read-only instance) and **Check a set**.
3. Each copy shows **covers N of M missing**, the kinds of item that match (**Parts**, **Figures**, **Instruction**, **Box**), and **Completes checked copy** if the matches would finish it.
4. Open a copy to see its matches. **Open set** at the top leads to the set's page. Each line shows the item, **Needs N · have M** and any note on the loose stock.
5. Find the physical item and check it. Set **Transfer count** if you want to move fewer than suggested.
6. Select **Give N** or **Take N**. Both move the items: the loose stock goes down by that count and so does the copy's missing count. The page reloads with the new numbers.

A gap line whose set has a 3D model has a **Show in the set** link that opens the set's 3D view at the step where the part goes.

Every move appears under **Recent saves**, with an **Undo** on each line.

## Take a part from a donor copy

A donor copy is a parted-out copy whose parts can be lent. Loose stock comes first, and a donor covers only the rest. The part stays recorded in the donor and is marked as lent to your copy.

1. Open a copy. A line such as **needs 4 · 1 loose · 6 in donors** shows that a donor has the part.
2. Use the loose stock first with **Give N** or **Take N**.
3. Each donor has its own box with its name, **donor, N available** and its storage. The donor that covers the most comes first.
4. Find the part in the donor. Set the count with **−** and **+**.
5. Select **Lend N**. The page says which copy got the part and which donor it was taken from.

Select **Undo** in that message, or under **Recent saves**, to take the lending back.

If someone else took the part in the meantime, nothing is saved. The box says how many are left, and the count drops to that number.

To give the part back later, return it on the page of the donor copy.

## How matching works

- Parts match by exact part and colour, figures by catalogue identity, and booklets and boxes by the exact set number.
- Matches are candidates from current stock, not reservations. The same loose item can appear against several copies.
- Within one copy, coverage counts each loose stock item once, so a lot of 2 does not cover two gaps of 2.
- Damaged loose stock and loose minifigures with missing parts are not offered.
- A match is exact by the catalogue item, so an item that still says **To check** is matched like any other. The mark only tells you its BrickLink number is not settled. A loose item with no number, or a BrickLink-only item, never meets a catalogue part: merge it into the catalogue item first.
- A copy becomes Complete only when **Set is checked** is set on it and no required part or minifigure is missing. If you set its completeness by hand, Matchmaker leaves it as it is.

## Narrow the list

Use search to find a copy by set number, name or the parts it needs. The filter limits the list to **Parts**, **Minifigures**, **Instructions** or **Boxes**. Sort by **Completes first**, **Name**, **Number**, **Missing count** or **Colour**.

## Add instruction booklets

*Since 0.5.0.*

Booklets you own but have not recorded are added on the Add page. They go into your loose stock, where Matchmaker can match them to a copy that lacks its booklet.

1. Below **How matching works**, select **Add instruction booklets**. Add opens with **Paste**, **Instruction** and **Loose** chosen.
2. Enter one booklet number per line. For more than one of a booklet, add `x2` or a comma and a quantity: `4819-1 x2` or `4819-1, 2`.
3. Use the full number when a set has several booklets. A short number such as `4819` works only when one booklet fits.
4. Press **Review**, check the lines and press **Add**.

[Add a box or instructions](add-a-box-or-instructions.md) says how Brick Work finds a booklet by its number.

## What next

- [Find sets to build from your loose stock](find-sets-to-build.md) for sets you do not own yet.
- [Pick parts for several sets](pick-parts.md) for the gaps your loose stock does not cover.
- [Check a set's parts](check-set-parts.md) to record gaps on more copies, so Matchmaker has more to work with.
