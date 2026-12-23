# Interaction concept

Platform patterns come first (#1623, rule 3). A pattern that a phone or a browser does not already have needs a one-line reason here before it is drawn. What each screen is for and its primary actions are in `screens/manifest.json`; how things look is in `BRAND.md`.

## The four rules

1. **Waits:** longer than 1 second says what is happening; longer than 10 seconds shows the steps or the progress and can be cancelled.
2. **Taps:** every tap shows a pressed or changed state within 0.1 seconds.
3. **Platform first:** links, buttons, tabs, fields, checkboxes, switches, folding boxes, bottom sheets and the browser's own Back work as people know them.
4. **Primary actions:** each screen names its own; options used rarely sit behind "More" or a folding box.

## Patterns of our own

| Pattern | Where | Reason |
|---|---|---|
| Label tape with a place's name | Storage, and lists grouped by place | It looks like the label on the real drawer, so the place is found by the same sign on the screen and on the shelf. |
| Bar with filled, hatched and dashed parts | Set, check and build screens | Found, missing and still to check are three states; a progress bar shows only two. |
| Tag shapes for status, and the X chip for "not checked" | Lists and detail pages | The status can be read without colour. |
| Count stepper (− number +) | Set Inspector, Part Runner, received orders | Counts are small and change by one while the other hand holds the parts. |
| Colour block in the part's own colour | Set Inspector, Part Runner | The part is compared with the screen, and a colour name alone is not enough for that. |
| Drawers and Ledger | Item lists | Pictures to recognise a thing, rows to compare numbers. |
| Page row that scrolls sideways under the tabs | Phone, all four groups | It keeps a group's pages one tap away without a second menu. |
| Number and letter keys while checking | Set Inspector, with a keyboard | A set has hundreds of parts; the keys only repeat what the buttons do. |
| Ranking by drag, with arrow keys as the second way | Part Runner, the order to pick in | The order itself is the choice, and several numbers would have to be kept in step by hand. |

A new pattern adds its row in the pull request that draws it. A pattern without a reason is replaced by the platform's own.
