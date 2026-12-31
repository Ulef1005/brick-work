---
audience: user
verified: 1.1
---

# Add your own design

*Since 1.4.0.*

You built a model of your own that is not in the catalog. In this tutorial you add it as a custom set with a generated number, a CSV parts list, a photo, and a PDF.

At the end, **Harbour Lighthouse** is in your collection as a custom set with one owned copy. You have done the first part check of that copy, and it has one missing part. It takes about 10 minutes. Every number and name here is an invented example, so the numbers on your screen can differ.

## Before you start

You need a Brick Work install that allows changes, not a read-only instance. Prepare three files on your computer:

- A parts list file named `lighthouse.csv`.
- A photo of your model as JPEG or PNG, up to 15 MB.
- A PDF instruction file, up to 20 MB.

To create `lighthouse.csv`, type these five lines in a text editor and save the file:

    Part,Color,Quantity
    3001,4,8
    3003,15,4
    3020,1,2
    x-flag-2,15,1

`Part` is the part number, `Color` is Rebrickable's color number, and `Quantity` is the count. `x-flag-2` is an invented part number, so that one line is not matched.

## 1. Open Custom set

1. Open **Manage → Add**.
2. Under **Search**, **Paste**, **File**, and **Photo**, choose **Not in the catalogue? Add a custom set**.

The **Custom set** page opens with three steps: **Details**, **Parts list**, and **Instructions**. Brick Work saves nothing before the last step, so leaving the page earlier saves nothing.

## 2. Fill in the details

<!-- vale Microsoft.FirstPerson = NO -->

1. Under **Kind**, choose **My own design**. **Published** is chosen at first.
2. Type `Harbour Lighthouse` in **Name**. **Name** is required and can be up to 120 characters.
3. Leave **Number** empty. Brick Work assigns the next `BW-` number, such as `BW-1`.
4. Leave the optional fields **Designer**, **Link to its page**, and **Licence or terms** empty, or fill them in. **Link to its page** takes an `http` or `https` address, and Brick Work never opens it.
5. Under **Photo**, select **Choose photo** and pick your JPEG or PNG photo, up to 15 MB.
6. Choose **Next: parts list**.

<!-- vale Microsoft.FirstPerson = YES -->

Brick Work checks your entries. If it refuses a field, the reason appears right below that field, and what you typed stays.

## 3. Read in the parts list

1. Select **Choose file** and pick `lighthouse.csv`.
2. Check the groups that appear on the page. With this file, **Matched** shows 3 lines and 14 parts, and **Not matched** shows 1 line and 1 part.
3. If a line appears under **Check these**, compare the number in the file with the part Brick Work found. Choose **Confirm** or **Not this part**, or choose **Confirm all N lines** when two or more lines appear. Choosing the pressed button again takes your answer back.
4. Choose **Next: instructions**.

Each group has a clear role:

- **Matched**: parts the catalog knows (`3001`, `3003`, and `3020`). They become the copy's parts.
- **Check these**: parts where Brick Work found a similar part instead of an exact match. A line without an answer does not stop you; Brick Work keeps it with the lines that were not matched.
- **Not matched**: parts the catalog does not know (`x-flag-2`). Brick Work keeps them with the set, does not count them, and guesses nothing.

## 4. Add the PDF and check

1. Select **Choose file** and pick your PDF instruction file, up to 20 MB. Each set can have one PDF.
2. Check **What is added** before you save.

With `BW-1` as the assigned number, **What is added** shows:

- **Harbour Lighthouse · BW-1**
- Parts list: **3 lines · 14 parts**
- Not matched: **1 line**
- Copies: **1 owned**

If your install already used `BW-1`, **What is added** shows the next `BW-` number instead.

The PDF stays on your own server. It is never part of an export, a sync, or the demo, so keep your own copy.

## 5. Add the set

1. Choose **Add custom set**. Brick Work saves the set, its copy, parts list, photo, and PDF in one step.
2. Read the message **Harbour Lighthouse was added.**
3. If you want to try **Undo** in the next section, choose **Undo** on this message before you choose **Open**.
4. Otherwise, choose **Open** to go to the set's page.

## 6. Try Undo (optional)

1. On the **Harbour Lighthouse was added.** message, choose **Undo** before you choose **Open**.

**Undo** takes back the set, its copy, parts list, photo, and PDF in one step. After Undo, Brick Work does not give `BW-1` again; your next own design gets the next `BW-` number instead.

If you already chose **Open** and want to undo later, use the change log as for any other change; see [Undo a change](../how-to/undo-a-change.md). Brick Work refuses Undo when the set or its copy changed since.

## 7. Check its parts

If you undid the set, add it again first (steps 1 to 5).

1. Open the set's page (choose **Open** on the message in step 5). Under its name stands **Parts not checked**. Choose **Check parts**.
2. The Set Inspector shows **Start a check**. Leave **Order** on **Inventory order** and choose **Start**.
3. On the first part, choose **−** once. The button then reads one piece fewer, for example **Found ×7** for a part the set needs eight times. Choose it.
4. On the other two parts, choose the **Found** button as it stands.
5. The end of the check lists the gap under **Missing so far**. Choose **Done · 1 still missing**.
6. Under **Finish**, tick **Set is checked** and choose **Done**. The page says **1 part missing**. Choose **Back to the set**.

The set's page now says **1 part missing** under its name. With loose stock of that part, it also says how many you have there. The part is listed under **Missing parts**. The line of `x-flag-2` is not part of the check, because it is not matched; the page says **1 more line is not matched and does not count.**

## What next

- [Add a custom set](../how-to/add-a-custom-set.md) for published MOCs, other file formats, and refused entries.
- [Undo a change](../how-to/undo-a-change.md) to undo this or another change from the change log later.
- [Back up and restore](../how-to/back-up-and-restore.md) to keep the data folder that holds your photo and PDF.
- [Check the parts of a set](../how-to/check-set-parts.md) for more on the part check.
- [Find the sets in a bulk lot](../how-to/find-the-sets-in-a-bulk-lot.md#custom-sets) to see how your design is found in a pile of loose parts.
