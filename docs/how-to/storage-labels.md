---
audience: user
verified: 1.0
---

# Print storage labels

Open **Workbench > Storage**, then choose **Print labels**. Tick the storages, or choose **Select all**. Choose **Print labels · N**.

Remove any unwanted storage chips. Choose an A4 layout or 62 mm label tape. Check the preview, then choose **Download PDF** or **Download N PNG**.

Choose at most 200 storages per download. If Select all ticks more, remove storages until Download is available. When labels span several sheets, use **Previous** and **Next** to inspect each sheet.

Print sheets at 100 %, without fitting to the page. Cut guides appear only in the preview. Tape downloads contain one PNG per label, zipped for multiple labels.

Each label shows a permanent short id and a QR code. Short ids are never reused, even after deletion. Find one through Jump search. Scan the code with your phone camera to open the storage contents. Login returns you there.

## What the QR code is

- **A plain web link to that storage's page:** `<label address>/workbench/storage/<storage id>`, the same page as **Workbench > Storage** and that storage. Your phone camera opens it in the browser, or in the installed app if your phone hands such links to it.
- **What it helps with later:** scan a bin to see its sets, minifigures and part lots without opening it. An item's page names its storage, and the short id on the label tells you which bin that is. The short id also works in Jump search.
- **It shows what Brick Work knows, not what is in the bin.** File items into the storage first. The label keeps working as the contents change, because it links to the storage, not to a list of items.
- **When a scan does nothing:** your phone must reach the label address, so at home on your network, or through a VPN or a public address when you are away. The address is printed into the code, so changing it means printing the labels again. The storage ids stay the same.
- **When you are signed out,** a scan asks you to sign in, then opens that storage.

Set **Address on printed labels** in **Tools & Admin > Settings > Labels** to an address your phone can open. An empty setting uses the request address on the web screen, which warns when that address is localhost or an IP. The API and MCP refuse to make labels in that case and answer **Set the label address in Settings first**.

Archived storages cannot be selected. An older printed label explains that the storage was archived and links back to Storage. This also works on a phone.

Restoring an older backup assigns short ids in creation order. Earlier storage edits can still be undone without changing those ids.

The label address must use HTTP or HTTPS, without a path, user information, query or fragment.
Even empty query, fragment and user information markers are rejected.
Missing selections show **Choose between 1 and 200 storages**. Invalid preview sheet numbers show **Choose a preview sheet**.
The download limit appears in the label selection bar; the item move bar shows only the selected count.
