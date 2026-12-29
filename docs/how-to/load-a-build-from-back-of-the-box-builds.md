---
audience: user
verified: 1.0
---

# Load a build from Back of the Box Builds

*Since 1.4.0.*

Some sets have fan builds on Back of the Box Builds. You can see them on the set page and load a build with a Studio file into Brick Work in 3D.

## What you see

On the set page, open **Other models of this set**. Under any LDraw models and **Add a model from a file**, Brick Work shows the Back of the Box Builds logo and this line:

*Builds for this set on Back of the Box Builds, shown with the site's permission.*

The heading shows the counts, for example **2 models · 5 builds**. A count of zero is left out.

Two rows show first. If there are more builds, choose **+ 1 more build** or **+ N more builds** to open the rest. Loaded builds come first, then builds with a Studio file, then the rest.

Each row shows the build name and a state line. It also shows **Built by** and the name (or **builder not stated**) and the link **Its page on Back of the Box Builds**.

What the state line means:

- **Studio file for a 3D model**: the build has a Studio file you can load with **Load in 3D**.
- **Instructions on its page**: the site has a PDF for this build. Brick Work does not link directly to the PDF.
- **No instructions yet**: no file or PDF is listed yet. The row also shows **Submit instructions there**.
- **The Studio file is locked.**: the file has a password, so Brick Work cannot open it. If the page has instructions, the line adds **The instructions are on its page.**
- **The file is no longer on the site.**: the file was removed from the site.
- **The 3D model is being prepared.**: you loaded the build and Brick Work is converting it.

The band shows only when a list was fetched and has builds for this set.

## Fetch the list of builds

1. Open **Manage → Tools & Admin**.
2. In **Refresh**, find the **Fan builds** cell. It shows the number of builds and the date of the last fetch, or **No list yet**.
3. Choose **Fetch the list of builds**.

The list is published about once a month, so there is no need to fetch it often. Only this button asks GitHub for the file (or the API call `POST /site-builds/list` or the MCP tool `fetch_site_builds`).

What the answer means:

- **The list has N builds.**: a new list was saved.
- **The list is up to date.**: the published list has not changed since the last fetch.
- **There is no list yet.**: no list is published on GitHub yet.
- **GitHub did not answer. The stored list stays.**: GitHub could not be reached or returned an error. Without a stored list it says **GitHub did not answer. There is no list yet.**
- **The list could not be read. The stored list stays.**: the file was too large or invalid. Without a stored list it says **The list could not be read. There is no list yet.**

## Load a build in 3D

1. Open the set page and open **Other models of this set**.
2. On a row with **Studio file for a 3D model**, choose **Load in 3D**.
3. Read the sheet **Load this build in 3D?**. It shows the set, the logo, the build name, the builder, and the link to its page. It also states the credit rules and what the site sees.
4. Choose **Load in 3D** in the sheet to start. Or choose **Cancel** or **Close**.

While the file downloads and prepares, the button is busy and the sheet cannot be closed. Pressing the button again sends nothing.

Brick Work downloads the Studio file to your server and starts converting it in the background. The row then reads **The 3D model is being prepared.**

## Compare it with your copy

When the model is ready, it stays in the Back of the Box Builds band. It does not appear under the other LDraw models and is not tagged as your own file.

On a copy's page, the row shows the result for your copy and any notes. Examples are **Every part is there** or **4 parts missing**. Choose **Open in 3D** to open it in the full 3D view. On a set without a copy, the row shows no comparison result.

If converting was cancelled, the row says **Converting this 3D model was cancelled.** and shows **Convert again**. If converting failed, the row says **The 3D model could not be converted**. The row says the same when the finished 3D files cannot be read any more. Take the build off again and load it once more.

A loaded build never becomes the set's main 3D picture.

## What a locked file means

Many Studio files uploaded before 2024 are locked with a password, and the instructions are on the build's page. Next to **Load in 3D**, **may be locked** marks a file from before 2024. You can still try to load it. Brick Work never opens a file around its password.

A locked build has no **Load in 3D** button. If the site page has PDF instructions, open **Its page on Back of the Box Builds** to read them there. Brick Work remembers the lock and skips the file until the build changes on the site.

## What else can go wrong

If a load is refused, the sheet closes and the row shows the reason:

- **The file is no longer on the site.**: the download returned not found. Brick Work notes it until the build changes on the site.
- **This Studio file is too large for Brick Work. You can open it on its page.**: the file is larger than 5 MB.
- **Brick Work cannot read this Studio file. You can open it on its page.**: the downloaded file is damaged or not a Studio file.
- **Back of the Box Builds did not answer. Nothing was loaded.**: the site timed out or returned an error. The row shows **Try again**.
- **3D models are not set up yet. Set them up first, then load this build.**: the LDraw parts library is missing. Run **Set up 3D models** in **Manage → Tools & Admin** first.
- **This file is already on this set**: you added the same file to this set before. The message names it.

## Edit the name and licence

Choose **Edit** on a loaded build to change its **Name** and **Licence**. The builder and the link to its page stay and cannot be changed.

## Take it off again

1. On the loaded build, choose **Edit**.
2. Choose **Remove model**. Brick Work removes it without asking first.
3. Choose **Undo** in the message on the set page if you want it back right away.

After a removal, the row shows **Load in 3D** again if loading is allowed on your server.

## Where Load in 3D is missing

The band still shows on all of these pages, but **Load in 3D** is hidden:

- **A wished set**: **Load in 3D**, **Edit**, and **Remove model** are missing.
- **A read-only instance**: **Load in 3D**, **Edit**, and **Remove model** are missing. **Fetch the list of builds** is missing in the **Fan builds** cell of **Refresh**.
- **When fetching is switched off** (`BW_OMR_FETCH=0`): an already stored list still shows, but **Load in 3D** is missing. **Fetch the list of builds** is missing in the **Fan builds** cell of **Refresh**, and a line says that fetching is switched off.

If the background worker is off (`BW_EMBEDDED_WORKER=0`), **Load in 3D** still shows. Opening a page never asks for the list. A loaded build is saved, but its 3D model waits (**The 3D model is being prepared.**) until the import worker (`brickwork worker`) runs.

## What the site sees

When you fetch the list of builds, your server asks GitHub (`raw.githubusercontent.com`), not Back of the Box Builds. GitHub sees your server's address and that it asked for this file, nothing about your collection.

When you load a build, your server downloads the Studio file from `www.backoftheboxbuilds.com`. The site sees your server's address and which build you load.

When you follow a link such as **Its page on Back of the Box Builds** or **Submit instructions there**, your browser opens the site in a new tab. It does not tell the site which page you came from.

Brick Work never puts direct `.pdf` or `.io` file addresses from the site on the set page.

## Switch it off

Set `BW_OMR_FETCH=0` to turn this off. The **Fan builds** cell then has no **Fetch the list of builds** button and says that fetching is switched off. An already stored list still shows, but **Load in 3D** is gone.

## Where the list comes from

The project reads Back of the Box Builds once a month and publishes one file in its repository on GitHub (`raw.githubusercontent.com`). Your Brick Work reads only that file, and only when you press **Fetch the list of builds**. A list that is broken or much shorter than the last one is not published.

Opening a set page or running the background worker sends no request. If a fetch fails, Brick Work keeps the last good list.

A builder who does not want to be in the list can ask the project to be left out.

## Credit and no money made

Back of the Box Builds allows this with credit to the builder and the site, and as long as nobody makes money with it.

Under a loaded build, Brick Work shows the licence of the file when there is one. Otherwise it shows:

*Shown with the permission of Back of the Box Builds: credit, no money made.*

To see all alternate models of a set, read [Alternate models](browse-your-sets.md#alternate-models).
