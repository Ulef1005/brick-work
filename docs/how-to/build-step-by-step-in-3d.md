---
audience: user
verified: 1.2
---

# Build a set step by step in 3D

Do this when you want to build or rebuild a set from its 3D model: one step at a time, with the parts each step needs and where they go.

You need a set with a 3D model ([View a set in 3D](view-a-set-in-3d.md)). With a copy, the steps also tell you which parts you have.

## Step through the building instructions

*Since 1.3.0.*

1. On the set page, choose **Open 3D view**, then the **Building instructions** tab.
2. The model shows what is built so far pale and the pieces of this step in their colour. The legend names them: **Built**, **This step** and **Parts missing**.
3. The list beside the model names the parts of the step and how many you need. With a copy, each line also says how many you have.
4. Move on with **Next** and **Back**. On a computer the arrow keys and Page Up and Page Down do the same. To jump, type a number under **Step** and choose **Go**, or choose a cell in the strip of steps.

A step with missing pieces is hatched in the strip. A box names the first step you cannot build and says how far you can get.

A model whose file has no step markers is cut into layers by height instead. Where the list would show where a part is kept, it does not yet.

## Build until you run out of parts

*Since 1.3.0.*

Choose **Build until stuck** on the **Building instructions** tab. The view jumps to the last step you can build with the parts the copy has. The set page has a row of the same name with the same sentence, for example the step where the copy first lacks a part. When step 1 already lacks parts, it says *Step 1 already lacks parts.*

## Find where a part goes

*Since 1.3.0.*

When you hold a loose part and want to know where it goes in a set:

- On a part's page, under **Used in sets**, choose **Show in the set** beside a copy.
- In **Workbench → Matchmaker**, a gap line of a set with a model has the same link ([Match loose stock to your sets](match-stock-to-sets.md)).

The 3D view opens **Building instructions** at the first step that needs the part and highlights its places. **Show all** returns to the whole step. If the model does not use the part, the view says *This part is not in the model.*

These links use the `part` query parameter of the 3D view: `part=<item_id>:<colour_id>`, or `part=<item_id>` for a figure.

## Check whether you can build a set you do not own

*Since 1.3.0.*

A set with a model that you have no copy of, or only archived copies, has a `Can I build it?` switch on its set page. That can be a set on your wishlist. In Build Scout, **See in 3D** opens it with the switch on.

1. Switch on `Can I build it?`. The model marks only the pieces your loose stock does not cover.
2. The page says how much you can build, for example `I can build 85 % of this from my loose parts`.
3. Choose **Send missing to a wanted list** to put the rest on a wishlist, or **Open in Build Scout** to compare the set with others ([Find sets to build](find-sets-to-build.md)).

The same switch is in the full view, where the **Missing parts** tab lists every line you lack. On the **Building instructions** tab, the step where your loose parts first run out is marked.

The switch also has a **Share picture** button that shows the set and what you would still need ([See missing parts in 3D](see-missing-parts-in-3d.md#share-a-picture-of-what-is-missing)).
