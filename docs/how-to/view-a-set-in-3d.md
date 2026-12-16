---
audience: user
verified: 1.2
---

# View a set in 3D

Do this when you want to see a set as a model: turn it, look inside, take it apart into its sections or find out what a part is.

A set can have a 3D model from the [LDraw Official Model Repository](https://library.ldraw.org/omr). Brick Work fetches it in the background, converts it on your server and shows it on the set page. What a copy is missing is in [See missing parts in 3D](see-missing-parts-in-3d.md), building step by step is in [Build a set step by step in 3D](build-step-by-step-in-3d.md).

## The model on the set page

*Since 1.3.0.*

The model takes the place of the set picture and turns by itself. Drag sideways to turn it; it stops while you touch it. The set picture, if there is one, shows while the model loads. If the model cannot load, the picture stays and the 3D preview goes. With a set picture or photos as well, a row of previews under the model switches between them ([Pictures of a set](browse-your-sets.md#pictures-of-a-set)).

The credit sits under the model: the author, the licence, a link to the model's page in the repository, the conversion date and LDraw.org for the parts.

A flag names what a model lacks or differs in: **Alternate build**, **Model has missing parts** or **Patterns or stickers missing**. With more than one model, a **Model** field lets you choose.

Choose **Open 3D view** to open the full view. A model too large to show in the page has **View in 3D** instead.

A set you do not own, such as one on your wishlist, gets the model too.

## Watch the set build itself

*Since 1.3.0.*

1. On the set page, choose **Play build**. The model builds itself step by step in about 15 seconds. **Stop** returns to the whole model.
2. When the build ends, an end card shows the set's name, the part count of the copy you are looking at and the credit.
3. Choose **Play again** to run it once more, or **Save wide picture** or **Save square picture** to download the model and its end card as a PNG.

**Play build** is also on the **Model** tab of the full view. The saving buttons are only on the set page.

## Use the full view

*Since 1.3.0.*

The full view has three tabs: **Model**, **Missing parts** and **Building instructions**. A picker chooses **Whole model** or one sub-model, and that choice stays when you change tabs.

Under the model are zoom, **Top**, **Angled**, **Reset**, **Spin**, **Pan**, **See through** and **Keys**:

- **Spin** turns the model by itself.
- **Pan** lets a drag move the model instead of turning it.
- **See through** makes the pieces that are not marked faint.
- On a computer, 1 and 2 choose **Top** and **Angled**, 0 resets, + and − zoom, S spins, P pans and T sees through. **Keys** lists them.
- Phones hide zoom and **Keys**. Full screen works where your device allows it, not on iPhone.

The **Model** tab has a panel beside the model with **Play build**, the number of pieces, steps and sub-models, and the sub-model picker.

## Find out what a part is

*Since 1.3.0.*

Tap a part in the full view. A panel shows what it is, its colour, where it is kept, its price and a link to its page. A printed part is marked.

## Show the sections of a set

*Since 1.3.0.*

The **Model** tab has a **Sections** list. It starts with **Whole model**, then one row for each section of the set. Choose a row to show that section alone; the copy and model you chose stay.

**Colour by section** tints each section by its state in the copy you are looking at:

- complete sections in purple,
- sections with missing parts in near black,
- sections with damaged parts in grey,
- parts that are not tied to the part list in pale grey.

It starts off. On the set page, the **In the 3D model** block has a **Sections** row when the model has sections. It names the sections of the copy that are not complete.

## Pull the model apart

*Since 1.3.0.*

**Apart**, a slider above the **Sections** list, pulls the sections away from each other, from **Together** to **Apart**. From half way, each section shows its name. A name that would cover another is left out.

The slider needs a model with sections, and **Whole model** chosen in the picker.

## See the other models of a set

*Since 1.3.0.*

Some sets have more than one official model, such as the alternate builds on the back of the box. The set page lists them under **Other models of this set**. Two show at first; **+ N more models** opens the rest.

Each entry says what that model needs from the copy you are looking at:

- **Every part is there**: the copy holds every part the model uses.
- **N parts missing**, sometimes with **N damaged**: what the copy lacks for that model.
- **No missing parts found**: no gap, but the copy is not checked yet or the model file lacks parts, so it is not proven complete.
- **Not certain**: no gap found, but some parts of the model could not be tied to the catalogue. A gap line can end in **, not certain** for the same reason.

Choose an entry to open that model in the full view. The list shows only when one of the set's models is an alternate build.

## Pictures from the model

*Since 1.3.0.*

When a set has no set picture of its own, Brick Work renders one from the 3D model the first time the set page shows the model. The picture is kept on your server and shows on the set's tile in **Collection → Sets** and on its set page.

## Get the 3D models

*Since 1.3.0.*

When you add a set, Brick Work asks the LDraw Official Model Repository for a model in the background. For the sets you already have, use **Find and download 3D models** in **Tools & Admin**, which looks them up and downloads what it finds ([Settings and maintenance](settings-and-maintenance.md#3d-models)).

The set page says what is going on:

- *This 3D model is still being converted.* The model is downloaded and is being made into a 3D file.
- **Set up 3D models**: the LDraw parts library or the catalogue's LDraw part numbers are not on your server yet. Choose the button to fetch what is missing. While the set-up runs the page says so; if it stops, it names the step and has **Try again**. On a read-only instance there is no button.
- *No 3D model of this set yet*: the repository has no model for the set. The page links to the **Model repository** and to **How to contribute** a model. A set that was never checked says nothing. For an official set from 2020 on, the page adds that the LEGO Builder app may have 3D instructions, with a link to LEGO's page about the app. Brick Work does not know which sets the app covers.

Anyone can contribute a model to the repository:

- [The posting rules on the LDraw forum](https://forums.ldraw.org/thread-29719.html)
- [A tool that makes a model file fit the rules](https://library.ldraw.org/omr/make-compliant)
