---
description: "Look at a set you do not own or wish for, check its 3D model and your stock, then add it."
audience: user
verified: 1.0
---

# Look at a set before you buy it

*Since 1.4.0.*

Open the page of a set you do not own and have not wished for. You can look at its 3D model and check `Can I build it?` against your loose stock. Then you can add it to your wishlist or your collection.

## Open the set

1. Open **Manage → Add**, choose the type **Set**, and search by number or name.
2. Tap the picture or the name of a set. Both form one link.

**Select** beside the set is another button. It only marks the set for **Review and add**.

The page shows **Not in your collection or on your wishlist**. A set on a wishlist opens as the wish. A set you own opens as your set.

The back link **Add** sits at the top of the page. It returns to your search with the same words, type and selected sets. It appears only when you open the set from **Add**.

## Find the 3D model

Opening the page stores nothing and sends no request. Brick Work searches for the 3D model only when you press **Find and download 3D model**.

The page then says that it is looking. Reload the page to see the result. Pressing the button keeps the set in Brick Work's own list of items. It does not put the set in your collection or on a wishlist.

The model comes from the LDraw Official Model Repository. When no model exists, the page says so. You can ask again after 28 days. After a failed or cancelled search, you can press the button again.

The button does not appear in these cases:

- The instance is read-only.
- The look-up of 3D models is off (`BW_OMR_FETCH=0`).
- The set has no set number.

Brick Work needs the LDraw parts library to show a downloaded model. See [3D models](settings-and-maintenance.md#3d-models).

## Check the model and your stock

When the model is ready, drag it to turn it. You can open the full 3D view and check `Can I build it?` against your loose stock. See [3D model](browse-your-sets.md#3d-model).

## Add the set

Press **Add to wishlist** or **Add to collection** to open **Review and add** with the set in it. Brick Work saves nothing before you confirm there.

If a review is already open in this browser tab, the set joins it once. Some open reviews do not take the set in:

- A review from a photo.
- A review from a file with its own source.
- A review older than an hour.
- A review that you already sent.

In those cases, the page says so. Finish or discard that review first.

## See also

- [Manage wishlists](manage-wishlists.md)
- [Find sets to build from your loose stock](find-sets-to-build.md)
