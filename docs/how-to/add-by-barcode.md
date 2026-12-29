---
audience: user
verified: 1.0
---

# Add sets by barcode

*Since 1.4.0.*

Use this when you have the boxes in front of you. Scan one box after the other, check the list, then add all sets at once. Nothing is saved before you press **Add**.

## What you need

- **A Brickset key.** Brick Work asks Brickset which set a barcode belongs to. Without a key you can still type set numbers. Add the key in **Tools & Admin**.
- **A way to scan.** A USB or Bluetooth barcode scanner, or the camera of your phone or computer. You can also type the number printed under the barcode.

Each barcode is asked once. Brick Work remembers the set, so scanning the same box again asks nothing.

## Scan with a barcode scanner

1. Open **Manage → Add** and choose **Scan**.
2. Under **Where**, choose **Owned** or **Wishlist**. For owned sets, choose the **Condition** and the **Completeness** too. They count for every set you scan from then on.
3. Scan the barcodes. Each set appears at the top of the list.

You do not have to select the field first. A scan lands on the list wherever the cursor is.

A second scan of the same set counts it up. If you changed the condition or the completeness in between, the set gets its own row.

## Scan with the camera

1. In **Scan**, choose **Use the camera** and allow the camera when your browser asks.
2. Hold the barcode inside the frame. The set appears below the picture and on the list.
3. Move on to the next box. A box counts once while you hold it there. To count a second copy, take the box away and show it again.
4. Choose **Done** when you have scanned them all.

**Undo** takes the last scan off the list.

The picture stays on your device. Only the digits of the barcode go to your server.

The camera was tested in Chromium and WebKit, the engines of Chrome and Safari. It was not tried on a real Android phone yet.

**Without https:** browsers allow the live camera only on a secure address (`https`), or on the computer that runs Brick Work. On a plain `http` address, choose **Take a photo** and photograph the barcode. If no barcode is found, go closer and use more light.

## Check the list and add

1. Change the quantity, condition or completeness of a set where needed. On a phone, choose **Change** first.
2. Choose **Review**.
3. Check the sets as in any other way to add, then press **Add**.

The list stays when you reload the page. It is gone when you close the tab. One review takes 500 rows; the rest stays on the list for the next one.

## When a barcode gives no set

| The list says | What to do |
|---|---|
| **This is not a full barcode. Scan it again.** | A digit is missing or wrong. Scan again, or type the number. |
| **No set found for …** | Type the set number from the box, for example `10305-1`, and choose **Look up**. |
| **This barcode belongs to more than one set. Choose yours.** | Choose the one you have. |
| **Scanning needs a Brickset key.** | Add a key in **Tools & Admin**, or type the set number. |
| Brickset does not answer, or its daily limit is used up | The barcode stays on the list. Choose **Try again** later, or remove the row and type the set number. |

Old boxes often have no barcode, or one that Brickset does not know. The set number always works.
